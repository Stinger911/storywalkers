import base64
import json
import time
from datetime import date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from google.cloud import firestore
from pydantic import BaseModel, field_validator
from pydantic_core import PydanticCustomError

from app.auth.deps import get_current_user, require_staff
from app.auth.firebase import get_or_create_user
from app.auth.user_status import (
    DEFAULT_NEW_USER_STATUS,
    UserStatus,
    ensure_user_status_with_migration,
    is_access_blocked,
    validate_user_status_or_400,
)
from app.core.errors import AppError, forbidden_error
from app.core.logging import get_logger
from app.core.urls import validate_optional_http_url
from app.db.firestore import get_firestore_client, should_mark_first_hundred_student
from app.routers.auth import ProfileFormModel
from app.services.course_plan_sync import append_courses_to_student_plan
from app.services.goal_template_steps import list_steps
from app.services.telegram import send_admin_message
from app.services.telegram_events import fmt_registration, fmt_status_changed

router = APIRouter(prefix="/api/admin", tags=["Admin - Students"])
logger = get_logger("app.db")
ALLOWED_USER_ROLES = {"student", "admin", "expert"}
ALLOWED_STUDENT_SORT_BY = {"createdAt", "progress"}
ALLOWED_SORT_DIR = {"asc", "desc"}
STUDENT_CURSOR_VERSION = 1


class CreateStudentRequest(BaseModel):
    email: str
    displayName: str
    role: str | None = None


class PatchStudentRequest(BaseModel):
    displayName: str | None = None
    status: UserStatus | None = None
    activeTo: date | None = None
    role: str | None = None
    boostyUserId: str | None = None
    telegram: str | None = None
    isFirstHundred: bool | None = None
    accessBlocked: bool | None = None

    model_config = {"extra": "forbid"}

    @field_validator("boostyUserId", mode="before")
    @classmethod
    def _trim_boosty_user_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = str(value).strip()
        return trimmed or None

    @field_validator("boostyUserId")
    @classmethod
    def _validate_boosty_user_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.isdigit():
            raise PydanticCustomError(
                "boosty_user_id_digits",
                "boostyUserId must contain digits only",
            )
        if len(value) > 32:
            raise PydanticCustomError(
                "boosty_user_id_too_long",
                "boostyUserId must be 32 characters or fewer",
            )
        return value

    @field_validator("telegram", mode="before")
    @classmethod
    def _trim_telegram(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = str(value).strip()
        return trimmed or None

    @field_validator("telegram")
    @classmethod
    def _validate_telegram(cls, value: str | None) -> str | None:
        if value is None:
            return None
        validated = ProfileFormModel.model_validate({"telegram": value})
        return validated.telegram


class AssignPlanRequest(BaseModel):
    goalId: str
    resetStepsFromGoalTemplate: bool = False
    confirm: str | None = None


class PreviewResetFromGoalRequest(BaseModel):
    goalId: str


class AppendCoursesRequest(BaseModel):
    courseIds: list[str]

    model_config = {"extra": "forbid"}

    @field_validator("courseIds", mode="before")
    @classmethod
    def _trim_course_ids(cls, value: list[str]) -> list[str]:
        normalized: list[str] = []
        for item in value:
            if not isinstance(item, str):
                continue
            trimmed = item.strip()
            if trimmed:
                normalized.append(trimmed)
        return normalized

    @field_validator("courseIds")
    @classmethod
    def _validate_course_ids(cls, value: list[str]) -> list[str]:
        if not value:
            raise PydanticCustomError(
                "course_ids_required",
                "courseIds must not be empty",
            )
        if len(set(value)) != len(value):
            raise PydanticCustomError(
                "course_ids_unique",
                "courseIds must be unique",
            )
        return value


class BulkStepItem(BaseModel):
    templateId: str | None = None
    title: str | None = None
    description: str | None = None
    materialUrl: str | None = None

    @field_validator("materialUrl")
    @classmethod
    def _validate_material_url(cls, value: str | None) -> str | None:
        return validate_optional_http_url(value, error_code="invalid_material_url")


class BulkAddStepsRequest(BaseModel):
    append: bool = True
    items: list[BulkStepItem]


class ReorderStepItem(BaseModel):
    stepId: str
    order: int


class ReorderStepsRequest(BaseModel):
    items: list[ReorderStepItem]


def _doc_or_404(doc_ref: firestore.DocumentReference) -> dict[str, Any]:
    snap = doc_ref.get()
    if not snap.exists:
        raise AppError(code="not_found", message="Resource not found", status_code=404)
    data = snap.to_dict() or {}
    data["id"] = snap.id
    return data


def _ensure_user_exists(db: firestore.Client, uid: str) -> None:
    doc_ref = db.collection("users").document(uid)
    data = _doc_or_404(doc_ref)
    ensure_user_status_with_migration(doc_ref, data)


def _progress_percent(done: int, total: int) -> int:
    if total <= 0:
        return 0
    return round((done / total) * 100)


def _validate_student_sort_or_400(sort_by: str, sort_dir: str) -> None:
    if sort_by not in ALLOWED_STUDENT_SORT_BY:
        raise AppError(
            code="validation_error",
            message="sortBy must be one of: createdAt, progress",
            status_code=400,
        )
    if sort_dir not in ALLOWED_SORT_DIR:
        raise AppError(
            code="validation_error",
            message="sortDir must be one of: asc, desc",
            status_code=400,
        )


def _sort_student_items(
    items: list[dict[str, Any]],
    *,
    sort_by: str,
    sort_dir: str,
) -> list[dict[str, Any]]:
    sorted_items = items[:]
    sorted_items.sort(key=lambda item: str(item.get("uid") or ""))
    if sort_by == "progress":
        sorted_items.sort(
            key=lambda item: int(item.get("progressPercent") or 0),
            reverse=sort_dir == "desc",
        )
        return sorted_items
    sorted_items.sort(
        key=lambda item: item.get("createdAt") or "",
        reverse=sort_dir == "desc",
    )
    return sorted_items


def _student_sort_field(sort_by: str) -> str:
    return "progressPercent" if sort_by == "progress" else "createdAt"


def _student_sort_direction(sort_dir: str) -> str:
    return (
        firestore.Query.ASCENDING if sort_dir == "asc" else firestore.Query.DESCENDING
    )


def _cursor_value(value: Any) -> Any:
    if hasattr(value, "isoformat"):
        return {"type": "datetime", "value": value.isoformat()}
    return value


def _decode_cursor_value(value: Any) -> Any:
    if (
        isinstance(value, dict)
        and value.get("type") == "datetime"
        and isinstance(value.get("value"), str)
    ):
        raw = value["value"]
        if raw.endswith("Z"):
            raw = f"{raw[:-1]}+00:00"
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            return value["value"]
    return value


def _encode_student_cursor(
    item: dict[str, Any],
    *,
    sort_by: str,
    sort_dir: str,
) -> str:
    sort_field = _student_sort_field(sort_by)
    payload = {
        "v": STUDENT_CURSOR_VERSION,
        "sortBy": sort_by,
        "sortDir": sort_dir,
        "value": _cursor_value(item.get(sort_field)),
        "uid": item["uid"],
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("utf-8")


def _decode_student_cursor(
    cursor: str, *, sort_by: str, sort_dir: str
) -> tuple[Any, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("utf-8")).decode("utf-8")
        payload = json.loads(raw)
    except Exception as exc:
        raise AppError(
            code="validation_error",
            message="Invalid cursor",
            status_code=400,
            details={"reason": str(exc)},
        ) from exc
    if (
        payload.get("v") != STUDENT_CURSOR_VERSION
        or payload.get("sortBy") != sort_by
        or payload.get("sortDir") != sort_dir
        or not isinstance(payload.get("uid"), str)
        or not payload.get("uid")
    ):
        raise AppError(
            code="validation_error",
            message="Invalid cursor",
            status_code=400,
        )
    return _decode_cursor_value(payload.get("value")), payload["uid"]


def _apply_student_progress_defaults(
    db: firestore.Client,
    item: dict[str, Any],
) -> None:
    if item.get("role") != "student":
        item["progressPercent"] = 0
        item["stepsDone"] = 0
        item["stepsTotal"] = 0
        return
    has_cached_progress = (
        item.get("stepsDone") is not None and item.get("stepsTotal") is not None
    )
    if not has_cached_progress:
        done, total, percent = _recalculate_progress_from_steps(db, item["uid"])
        item["stepsDone"] = done
        item["stepsTotal"] = total
        item["progressPercent"] = percent
        return
    done = int(item.get("stepsDone") or 0)
    total = int(item.get("stepsTotal") or 0)
    item["stepsDone"] = done
    item["stepsTotal"] = total
    item["progressPercent"] = int(
        item.get("progressPercent")
        if item.get("progressPercent") is not None
        else _progress_percent(done, total)
    )


def _sync_user_progress(
    db: firestore.Client,
    uid: str,
    *,
    done_delta: int = 0,
    total_delta: int = 0,
    absolute_done: int | None = None,
    absolute_total: int | None = None,
) -> None:
    user_ref = db.collection("users").document(uid)
    snap = user_ref.get()
    if not snap.exists:
        return
    data = snap.to_dict() or {}
    prev_done = int(data.get("stepsDone") or 0)
    prev_total = int(data.get("stepsTotal") or 0)
    next_done = absolute_done if absolute_done is not None else prev_done + done_delta
    next_total = (
        absolute_total if absolute_total is not None else prev_total + total_delta
    )
    next_done = max(0, int(next_done))
    next_total = max(0, int(next_total))
    if next_done > next_total:
        next_done = next_total
    user_ref.update(
        {
            "stepsDone": next_done,
            "stepsTotal": next_total,
            "progressPercent": _progress_percent(next_done, next_total),
            "updatedAt": firestore.SERVER_TIMESTAMP,
        }
    )


def _recalculate_progress_from_steps(
    db: firestore.Client, uid: str
) -> tuple[int, int, int]:
    plan_ref = db.collection("student_plans").document(uid)
    if not plan_ref.get().exists:
        _sync_user_progress(db, uid, absolute_done=0, absolute_total=0)
        return 0, 0, 0
    total = 0
    done = 0
    for step_snap in plan_ref.collection("steps").stream():
        total += 1
        if (step_snap.to_dict() or {}).get("isDone"):
            done += 1
    percent = _progress_percent(done, total)
    _sync_user_progress(db, uid, absolute_done=done, absolute_total=total)
    return done, total, percent


def _commit_deletes_in_batches(
    db: firestore.Client,
    refs: list[firestore.DocumentReference],
    *,
    batch_limit: int = 450,
) -> None:
    if not refs:
        return
    for i in range(0, len(refs), batch_limit):
        batch = db.batch()
        for ref in refs[i : i + batch_limit]:
            batch.delete(ref)
        batch.commit()


def _emit_status_changed_event(
    *,
    actor_uid: str,
    target_uid: str,
    old_status: UserStatus,
    new_status: UserStatus,
) -> None:
    # Placeholder hook for future Telegram integration.
    logger.info(
        "status_changed_hook",
        extra={
            "event": "status_changed",
            "actorUid": actor_uid,
            "targetUid": target_uid,
            "oldStatus": old_status,
            "newStatus": new_status,
        },
    )


def _student_track(data: dict[str, Any]) -> str | None:
    """Onboarding track from the nested youtubeOnboarding map, if any."""
    onboarding = data.get("youtubeOnboarding")
    if not isinstance(onboarding, dict):
        return None
    track = onboarding.get("track")
    return track if isinstance(track, str) else None


@router.get("/students")
async def list_students(
    user: dict = Depends(require_staff),
    status_filter: str | None = Query(None, alias="status"),
    role: str | None = Query("student"),
    track: str | None = Query(None),
    q: str | None = Query(None),
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = Query(None),
    sort_by: str = Query("createdAt", alias="sortBy"),
    sort_dir: str = Query("desc", alias="sortDir"),
):
    started = time.perf_counter()
    if status_filter:
        validate_user_status_or_400(status_filter)
    if track and track not in {"self_serve", "expert"}:
        raise AppError(
            code="validation_error",
            message="track must be self_serve or expert",
            status_code=400,
        )
    _validate_student_sort_or_400(sort_by, sort_dir)
    db = get_firestore_client()
    query = db.collection("users")
    if role:
        if role == "staff":
            query = query.where("role", "in", ["admin", "expert"])
        else:
            query = query.where("role", "==", role)
    if status_filter:
        query = query.where("status", "==", status_filter)

    # The onboarding track lives in a nested map, so it is filtered in memory
    # together with the other non-indexable cases below.
    if q or track or sort_by == "progress":
        # Substring search is not indexable in Firestore with the current schema.
        # Progress sorting also needs a one-time backfill before it can safely use
        # order_by("progressPercent") without omitting legacy docs missing the field.
        query = query.order_by("createdAt")
        items = []
        scanned = 0
        for snap in query.stream():
            scanned += 1
            data = snap.to_dict() or {}
            ensure_user_status_with_migration(snap.reference, data)
            data["uid"] = snap.id
            _apply_student_progress_defaults(db, data)
            items.append(data)

        if q:
            q_lower = q.lower()
            items = [
                item
                for item in items
                if q_lower in (item.get("email") or "").lower()
                or q_lower in (item.get("displayName") or "").lower()
            ]
        if track:
            items = [item for item in items if _student_track(item) == track]
        items = _sort_student_items(items, sort_by=sort_by, sort_dir=sort_dir)
        total = len(items)

        if cursor:
            cursor_index = next(
                (
                    index
                    for index, item in enumerate(items)
                    if item.get("uid") == cursor
                ),
                None,
            )
            if cursor_index is None:
                raise AppError(
                    code="not_found",
                    message="Cursor not found",
                    status_code=404,
                )
            items = items[cursor_index + 1 :]

        has_more = len(items) > limit
        page_items = items[:limit]
        next_cursor = page_items[-1]["uid"] if has_more and page_items else None
        logger.info(
            "students_list_db_timing",
            extra={
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                "returned": len(page_items),
                "limit": limit,
                "db_reads_estimate": scanned,
                "db_writes_estimate": 0,
                "searchMode": "legacy_scan",
            },
        )
        return {"items": page_items, "nextCursor": next_cursor, "total": total}

    sort_field = _student_sort_field(sort_by)
    query = query.order_by(
        sort_field,
        direction=_student_sort_direction(sort_dir),
    ).order_by("__name__", direction=firestore.Query.ASCENDING)
    if cursor:
        cursor_value, cursor_uid = _decode_student_cursor(
            cursor,
            sort_by=sort_by,
            sort_dir=sort_dir,
        )
        query = query.start_after([cursor_value, cursor_uid])

    snaps = list(query.limit(limit + 1).stream())
    items = []
    for snap in snaps:
        data = snap.to_dict() or {}
        ensure_user_status_with_migration(snap.reference, data)
        data["uid"] = snap.id
        _apply_student_progress_defaults(db, data)
        items.append(data)

    has_more = len(items) > limit
    page_items = items[:limit]
    next_cursor = (
        _encode_student_cursor(page_items[-1], sort_by=sort_by, sort_dir=sort_dir)
        if has_more and page_items
        else None
    )

    logger.info(
        "students_list_db_timing",
        extra={
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "returned": len(page_items),
            "limit": limit,
            "db_reads_estimate": len(snaps),
            "db_writes_estimate": 0,
            "searchMode": "indexed_page",
        },
    )
    return {"items": page_items, "nextCursor": next_cursor, "total": None}


@router.post("/students", status_code=status.HTTP_201_CREATED)
async def create_student(
    payload: CreateStudentRequest,
    user: dict = Depends(require_staff),
):
    db = get_firestore_client()
    try:
        auth_user = get_or_create_user(payload.email, payload.displayName)
    except Exception as exc:  # pragma: no cover - depends on firebase
        raise AppError(
            code="firebase_error",
            message=f"Failed to create auth user: {exc}",
            status_code=500,
        )

    now = firestore.SERVER_TIMESTAMP
    role = (payload.role or "student").strip()
    if role not in ALLOWED_USER_ROLES:
        raise AppError(
            code="validation_error",
            message="Invalid role. Allowed: student, admin, expert",
            status_code=400,
        )
    if role != "student" and user.get("roleRaw") != "admin":
        raise forbidden_error("Only admins can assign staff roles")
    doc_ref = db.collection("users").document(auth_user.uid)
    existing = doc_ref.get()
    is_new_user = not existing.exists
    created_at = (
        (existing.to_dict() or {}).get("createdAt", now) if existing.exists else now
    )
    data = {
        "email": payload.email,
        "displayName": payload.displayName,
        "role": role,
        "status": DEFAULT_NEW_USER_STATUS,
        "isFirstHundred": should_mark_first_hundred_student(db, role=role),
        "stepsDone": 0,
        "stepsTotal": 0,
        "progressPercent": 0,
        "createdAt": created_at,
        "updatedAt": now,
    }
    # Re-creating an account must not lift an earlier block.
    if existing.exists and is_access_blocked(existing.to_dict()):
        data["accessBlocked"] = True
    doc_ref.set(data)
    created = _doc_or_404(doc_ref)
    created["uid"] = created.pop("id")
    if is_new_user:
        try:
            await send_admin_message(fmt_registration(created))
        except Exception:
            logger.warning(
                "registration_telegram_notify_failed",
                extra={
                    "event": "registration_telegram_notify_failed",
                    "uid": created.get("uid"),
                    "email": created.get("email"),
                },
                exc_info=True,
            )
    return created


@router.patch("/students/{uid}")
async def update_student(
    uid: str,
    payload: PatchStudentRequest,
    request: Request,
    user: dict = Depends(get_current_user),
):
    if user.get("role") != "staff":
        if user.get("role") == "student" and user.get("uid") == uid:
            raise forbidden_error()
        raise forbidden_error()

    db = get_firestore_client()
    doc_ref = db.collection("users").document(uid)
    current = _doc_or_404(doc_ref)
    current_status = ensure_user_status_with_migration(doc_ref, current)
    updates = payload.model_dump(exclude_unset=True)
    active_to_provided = "activeTo" in updates

    if not updates:
        raise AppError(
            code="validation_error",
            message="At least one field is required",
            status_code=400,
        )

    if "displayName" in updates:
        display_name = (updates.get("displayName") or "").strip()
        if not display_name:
            raise AppError(
                code="validation_error",
                message="displayName is required",
                status_code=400,
            )
        if len(display_name) > 60:
            raise AppError(
                code="validation_error",
                message="displayName must be 60 characters or fewer",
                status_code=400,
            )
        updates["displayName"] = display_name
    role = updates.get("role")
    if role is not None:
        if user.get("roleRaw") != "admin":
            raise forbidden_error("Only admins can change user roles")
        role_normalized = (role or "").strip()
        if role_normalized not in ALLOWED_USER_ROLES:
            raise AppError(
                code="validation_error",
                message="Invalid role. Allowed: student, admin, expert",
                status_code=400,
            )
        updates["role"] = role_normalized
    if "telegram" in updates:
        existing_profile_form = current.get("profileForm")
        profile_form = (
            dict(existing_profile_form)
            if isinstance(existing_profile_form, dict)
            else {}
        )
        profile_form["telegram"] = updates.pop("telegram")
        updates["profileForm"] = profile_form
    status = updates.get("status")
    new_status: UserStatus | None = None
    if active_to_provided:
        active_to = updates.get("activeTo")
        updates["activeTo"] = active_to.isoformat() if active_to is not None else None
    if status is not None:
        new_status = validate_user_status_or_400(status)
        updates["status"] = new_status
    actor_uid = getattr(request.state, "uid", None) or user.get("uid") or ""
    status_changed = new_status is not None and new_status != current_status
    if status_changed:
        updates["statusChangedAt"] = firestore.SERVER_TIMESTAMP
        updates["statusChangedBy"] = actor_uid
        if new_status == "active" and not active_to_provided:
            updates["activeTo"] = (date.today() + timedelta(days=30)).isoformat()
    # An explicit accessBlocked wins; otherwise it follows the status change.
    # Re-sending the current status (the profile form always does) changes nothing.
    if updates.get("accessBlocked") is None:
        updates.pop("accessBlocked", None)
        if status_changed and new_status in {"disabled", "active"}:
            updates["accessBlocked"] = new_status == "disabled"
    elif updates["accessBlocked"] and (new_status or current_status) == "active":
        raise AppError(
            code="validation_error",
            message="An active account cannot be blocked: set status to disabled",
            status_code=400,
        )
    updates["updatedAt"] = firestore.SERVER_TIMESTAMP
    doc_ref.update(updates)
    data = _doc_or_404(doc_ref)
    ensure_user_status_with_migration(doc_ref, data)
    data["uid"] = uid

    if status_changed and new_status is not None:
        logger.info(
            "status_changed",
            extra={
                "event": "status_changed",
                "actorUid": actor_uid,
                "targetUid": uid,
                "oldStatus": current_status,
                "newStatus": new_status,
            },
        )
        _emit_status_changed_event(
            actor_uid=actor_uid,
            target_uid=uid,
            old_status=current_status,
            new_status=new_status,
        )
        try:
            await send_admin_message(
                fmt_status_changed(
                    data,
                    old=current_status,
                    new=new_status,
                    actor_uid=actor_uid,
                )
            )
        except Exception:
            logger.warning(
                "status_changed_telegram_notify_failed",
                extra={
                    "event": "status_changed_telegram_notify_failed",
                    "actorUid": actor_uid,
                    "targetUid": uid,
                    "oldStatus": current_status,
                    "newStatus": new_status,
                },
                exc_info=True,
            )
    return data


@router.delete("/students/{uid}")
async def delete_student(
    uid: str,
    user: dict = Depends(require_staff),
):
    db = get_firestore_client()
    user_ref = db.collection("users").document(uid)
    user_data = _doc_or_404(user_ref)
    ensure_user_status_with_migration(user_ref, user_data)

    if user_data.get("role") != "student":
        raise AppError(
            code="validation_error",
            message="Only student accounts can be deleted",
            status_code=400,
        )

    deleted_steps = 0
    plan_ref = db.collection("student_plans").document(uid)
    plan_snap = plan_ref.get()
    step_refs: list[firestore.DocumentReference] = []
    if plan_snap.exists:
        for step_snap in plan_ref.collection("steps").stream():
            step_refs.append(step_snap.reference)
            deleted_steps += 1
        _commit_deletes_in_batches(db, step_refs)
        plan_ref.delete()

    deleted_completions = 0
    completions_query = db.collection("step_completions").where("studentUid", "==", uid)
    completion_refs: list[firestore.DocumentReference] = []
    for completion_snap in completions_query.stream():
        completion_refs.append(completion_snap.reference)
        deleted_completions += 1
    _commit_deletes_in_batches(db, completion_refs)

    user_ref.delete()
    return {
        "deleted": uid,
        "deletedSteps": deleted_steps,
        "deletedCompletions": deleted_completions,
    }


@router.post("/students/{uid}/plan")
async def assign_plan(
    uid: str,
    payload: AssignPlanRequest,
    user: dict = Depends(require_staff),
):
    db = get_firestore_client()
    _ensure_user_exists(db, uid)

    user_ref = db.collection("users").document(uid)
    plan_ref = db.collection("student_plans").document(uid)
    snap = plan_ref.get()
    now = firestore.SERVER_TIMESTAMP
    reset = bool(payload.resetStepsFromGoalTemplate)

    if reset:
        if payload.confirm != "RESET_STEPS":
            raise AppError(
                code="validation_error",
                message="confirm must be RESET_STEPS",
                status_code=400,
            )
        goal_ref = db.collection("goals").document(payload.goalId)
        goal_snap = goal_ref.get()
        if not goal_snap.exists:
            raise AppError(code="not_found", message="Goal not found", status_code=404)
        goal_data = goal_snap.to_dict() or {}

        template_steps = list_steps(db, payload.goalId)
        steps_ref = plan_ref.collection("steps")
        existing_steps = list(steps_ref.stream())

        total_ops = len(existing_steps) + len(template_steps) + 1
        if total_ops > 500:
            raise AppError(
                code="validation_error",
                message="Too many steps to reset in a single request",
                status_code=400,
            )

        created_at = (
            (snap.to_dict() or {}).get("createdAt", now) if snap.exists else now
        )
        source_version = goal_data.get("updatedAt") or now

        plan_data = {
            "studentUid": uid,
            "goalId": payload.goalId,
            "createdAt": created_at,
            "updatedAt": now,
            "lastResetAt": now,
            "lastResetBy": user.get("uid"),
            "sourceGoalTemplateVersion": source_version,
        }

        batch = db.batch()
        batch.set(plan_ref, plan_data)
        batch.set(
            user_ref,
            {
                "selectedGoalId": payload.goalId,
                "updatedAt": now,
            },
            merge=True,
        )
        for snap in existing_steps:
            batch.delete(snap.reference)
        for order, step in enumerate(template_steps):
            step_doc = steps_ref.document()
            data = {
                "templateId": None,
                "title": step.get("title"),
                "description": step.get("description"),
                "materialUrl": step.get("materialUrl"),
                "order": order,
                "isDone": False,
                "doneAt": None,
                "createdAt": now,
                "updatedAt": now,
            }
            batch.set(step_doc, data)
        batch.commit()
        _sync_user_progress(
            db,
            uid,
            absolute_done=0,
            absolute_total=len(template_steps),
        )

        plan = _doc_or_404(plan_ref)
    else:
        if snap.exists:
            existing = snap.to_dict() or {}
            created_at = existing.get("createdAt", now)
            plan_ref.set(
                {
                    "studentUid": uid,
                    "goalId": payload.goalId,
                    "createdAt": created_at,
                    "updatedAt": now,
                }
            )
        else:
            plan_ref.set(
                {
                    "studentUid": uid,
                    "goalId": payload.goalId,
                    "createdAt": now,
                    "updatedAt": now,
                }
            )
            _sync_user_progress(db, uid, absolute_done=0, absolute_total=0)
        user_ref.set(
            {
                "selectedGoalId": payload.goalId,
                "updatedAt": now,
            },
            merge=True,
        )

        plan = _doc_or_404(plan_ref)

    return {
        "planId": uid,
        "studentUid": uid,
        "goalId": plan.get("goalId"),
        "createdAt": plan.get("createdAt"),
        "updatedAt": plan.get("updatedAt"),
    }


@router.post("/students/{uid}/plan/preview-reset-from-goal")
async def preview_reset_from_goal(
    uid: str,
    payload: PreviewResetFromGoalRequest,
    user: dict = Depends(require_staff),
):
    db = get_firestore_client()
    _ensure_user_exists(db, uid)

    template_steps = list_steps(db, payload.goalId)
    plan_ref = db.collection("student_plans").document(uid)
    plan_snap = plan_ref.get()

    existing_total = 0
    done_total = 0
    if plan_snap.exists:
        steps_ref = plan_ref.collection("steps")
        for snap in steps_ref.stream():
            existing_total += 1
            if (snap.to_dict() or {}).get("isDone"):
                done_total += 1

    sample_titles = [
        step.get("title", "") for step in template_steps[:5] if step.get("title")
    ]

    return {
        "existingSteps": existing_total,
        "willCreateSteps": len(template_steps),
        "willLoseProgressStepsDone": done_total,
        "sampleTitles": sample_titles,
    }


@router.post("/students/{uid}/plan/courses", status_code=status.HTTP_201_CREATED)
async def append_courses_to_plan(
    uid: str,
    payload: AppendCoursesRequest,
    user: dict = Depends(require_staff),
):
    _ = user
    db = get_firestore_client()
    _ensure_user_exists(db, uid)
    result = append_courses_to_student_plan(db, uid, payload.courseIds)
    return {
        "status": "ok",
        "addedCourseIds": result["addedCourseIds"],
        "createdSteps": result["createdSteps"],
    }


@router.get("/students/{uid}")
async def get_student(
    uid: str,
    user: dict = Depends(require_staff),
):
    db = get_firestore_client()
    doc_ref = db.collection("users").document(uid)
    data = _doc_or_404(doc_ref)
    ensure_user_status_with_migration(doc_ref, data)
    data["uid"] = uid
    return data


@router.get("/students/{uid}/plan")
async def get_plan(
    uid: str,
    user: dict = Depends(require_staff),
):
    db = get_firestore_client()
    plan_ref = db.collection("student_plans").document(uid)
    plan = _doc_or_404(plan_ref)
    return {
        "planId": uid,
        "studentUid": uid,
        "goalId": plan.get("goalId"),
        "createdAt": plan.get("createdAt"),
        "updatedAt": plan.get("updatedAt"),
    }


@router.get("/students/{uid}/plan/steps")
async def get_plan_steps(
    uid: str,
    user: dict = Depends(require_staff),
):
    db = get_firestore_client()
    plan_ref = db.collection("student_plans").document(uid)
    _doc_or_404(plan_ref)
    steps_ref = plan_ref.collection("steps")
    query = steps_ref.order_by("order", direction=firestore.Query.ASCENDING)
    items = []
    for snap in query.stream():
        data = snap.to_dict() or {}
        data["stepId"] = snap.id
        items.append(data)
    return {"items": items}


@router.delete("/students/{uid}/plan/steps/{step_id}")
async def delete_plan_step(
    uid: str,
    step_id: str,
    user: dict = Depends(require_staff),
):
    db = get_firestore_client()
    plan_ref = db.collection("student_plans").document(uid)
    _doc_or_404(plan_ref)
    step_ref = plan_ref.collection("steps").document(step_id)
    step = _doc_or_404(step_ref)
    step_ref.delete()
    _sync_user_progress(
        db,
        uid,
        done_delta=-1 if step.get("isDone") else 0,
        total_delta=-1,
    )
    return {"deleted": step_id}


@router.post("/students/{uid}/plan/steps", status_code=status.HTTP_201_CREATED)
async def bulk_add_steps(
    uid: str,
    payload: BulkAddStepsRequest,
    user: dict = Depends(require_staff),
):
    db = get_firestore_client()
    plan_ref = db.collection("student_plans").document(uid)
    _doc_or_404(plan_ref)

    steps_ref = plan_ref.collection("steps")
    existing_steps = list(
        steps_ref.order_by("order", direction=firestore.Query.DESCENDING)
        .limit(1)
        .stream()
    )
    start_order = (
        existing_steps[0].to_dict().get("order", -1) + 1 if existing_steps else 0
    )

    created = []
    batch = db.batch()
    order = start_order
    for item in payload.items:
        step_data: dict[str, Any]
        template_id = item.templateId
        if template_id:
            tmpl_ref = db.collection("step_templates").document(template_id)
            tmpl = _doc_or_404(tmpl_ref)
            step_data = {
                "templateId": template_id,
                "title": tmpl.get("title"),
                "description": tmpl.get("description"),
                "materialUrl": tmpl.get("materialUrl"),
            }
        else:
            if not item.title or not item.description or not item.materialUrl:
                raise AppError(
                    code="validation_error",
                    message="Invalid step item",
                    status_code=400,
                )
            step_data = {
                "templateId": None,
                "title": item.title,
                "description": item.description,
                "materialUrl": item.materialUrl,
            }

        now = firestore.SERVER_TIMESTAMP
        step_doc = steps_ref.document()
        data = {
            **step_data,
            "order": order,
            "isDone": False,
            "doneAt": None,
            "createdAt": now,
            "updatedAt": now,
        }
        batch.set(step_doc, data)
        created.append(
            {
                "stepId": step_doc.id,
                "order": order,
                "templateId": data["templateId"],
                "title": data["title"],
                "description": data["description"],
                "materialUrl": data["materialUrl"],
                "isDone": False,
                "doneAt": None,
            }
        )
        order += 1

    batch.commit()
    _sync_user_progress(db, uid, total_delta=len(created))
    return {"created": created}


@router.patch("/students/{uid}/plan/steps/reorder")
async def reorder_steps(
    uid: str,
    payload: ReorderStepsRequest,
    user: dict = Depends(require_staff),
):
    db = get_firestore_client()
    plan_ref = db.collection("student_plans").document(uid)
    _doc_or_404(plan_ref)

    steps_ref = plan_ref.collection("steps")
    batch = db.batch()
    for item in payload.items:
        doc_ref = steps_ref.document(item.stepId)
        batch.update(
            doc_ref,
            {
                "order": item.order,
                "updatedAt": firestore.SERVER_TIMESTAMP,
            },
        )
    batch.commit()
    return {"updated": len(payload.items)}
