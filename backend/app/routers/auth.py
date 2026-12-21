import re
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, Query, status
from google.cloud import firestore
from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError

from app.auth.deps import (
    get_current_user,
    require_active_student,
)
from app.auth.user_status import UserStatus, ensure_user_status_with_migration
from app.core.errors import AppError
from app.core.logging import get_logger
from app.db.firestore import get_firestore_client
from app.repositories.courses import get_course_by_id
from app.repositories.referrals import (
    get_referral_source,
    set_user_referral_attribution,
)
from app.schemas.payments import SelectedLesson
from app.schemas.referrals import ReferralAttributionRequest
from app.schemas.youtube_onboarding import (
    YoutubeOnboarding,
    finalize_youtube_onboarding,
    sanitize_youtube_onboarding,
)
from app.services.payment_pricing import REDIRECT_URL as PAYMENT_REDIRECT_URL
from app.services.telegram import send_admin_message
from app.services.telegram_events import (
    fmt_expert_request,
    fmt_lesson_completed,
    fmt_questionnaire_completed,
)

router = APIRouter(prefix="/api", tags=["Auth"])
logger = get_logger("app.db")


ExperienceLevel = Literal["beginner", "intermediate", "advanced"]
PreferredCurrency = Literal["USD", "EUR", "PLN", "RUB"]
GoalIntakeAnswerType = Literal["text", "multi_select", "single_select"]
TELEGRAM_HANDLE_RE = re.compile(r"^@[A-Za-z0-9_]{1,32}$")
PHONE_LIKE_RE = re.compile(r"^[0-9+\-\s()]+$")
QUESTIONNAIRE_COMPLETED_WEBHOOK_URL = (
    "https://lab18.app.n8n.cloud/webhook/ea0ac1ca-8aca-4267-8111-4ce2f86f3024"
)


async def _call_questionnaire_completed_webhook(uid: str) -> None:
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
            response = await client.get(
                QUESTIONNAIRE_COMPLETED_WEBHOOK_URL,
                params={"id": uid},
            )
        response.raise_for_status()
    except Exception:
        logger.warning(
            "questionnaire_completed_webhook_failed",
            extra={
                "event": "questionnaire_completed_webhook_failed",
                "uid": uid,
            },
            exc_info=True,
        )


class ProfileFormModel(BaseModel):
    firstName: str | None = None
    lastName: str | None = None
    aboutMe: str | None = None
    submitted: bool | None = None
    telegram: str | None = None
    socialLinks: list[str] = Field(default_factory=list)
    socialUrl: str | None = None
    experienceLevel: ExperienceLevel | None = None
    notes: str | None = None

    model_config = {"extra": "forbid"}

    @field_validator("firstName", "lastName", mode="before")
    @classmethod
    def _trim_name_part(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("firstName")
    @classmethod
    def _validate_first_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if len(value) > 60:
            raise PydanticCustomError(
                "first_name_max_length", "firstName must be 60 characters or fewer"
            )
        return value

    @field_validator("lastName")
    @classmethod
    def _validate_last_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if len(value) > 60:
            raise PydanticCustomError(
                "last_name_max_length", "lastName must be 60 characters or fewer"
            )
        return value

    @field_validator("aboutMe", mode="before")
    @classmethod
    def _trim_about_me(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("aboutMe")
    @classmethod
    def _validate_about_me(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if len(value) > 4000:
            raise PydanticCustomError(
                "about_me_max_length", "aboutMe must be 4000 characters or fewer"
            )
        return value

    @field_validator("telegram", mode="before")
    @classmethod
    def _trim_telegram(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("telegram")
    @classmethod
    def _validate_telegram(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if len(value) > 64:
            raise PydanticCustomError(
                "telegram_max_length", "telegram must be 64 characters or fewer"
            )
        if PHONE_LIKE_RE.match(value):
            raise PydanticCustomError(
                "telegram_invalid", "telegram must be a handle, not a phone number"
            )
        if TELEGRAM_HANDLE_RE.match(value):
            return value
        if value.startswith("@") and not TELEGRAM_HANDLE_RE.match(value):
            raise PydanticCustomError(
                "telegram_invalid", "telegram must be a valid @handle"
            )
        if not value.startswith("@") and not value.startswith("http"):
            candidate = f"@{value.lstrip('@')}"
            if TELEGRAM_HANDLE_RE.match(candidate):
                return candidate
        parsed = urlparse(value)
        host = (parsed.netloc or "").lower()
        path = (parsed.path or "").strip("/")
        if (
            parsed.scheme in {"http", "https"}
            and host in {"t.me", "www.t.me", "telegram.me", "www.telegram.me"}
            and path
        ):
            return value
        raise PydanticCustomError(
            "telegram_invalid", "telegram must be @handle or t.me link"
        )

    @field_validator("socialLinks", mode="before")
    @classmethod
    def _normalize_social_links(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        normalized: list[str] = []
        for item in value:
            if not isinstance(item, str):
                continue
            trimmed = item.strip()
            if trimmed:
                normalized.append(trimmed)
        return normalized

    @field_validator("socialLinks")
    @classmethod
    def _validate_social_links(cls, value: list[str]) -> list[str]:
        if len(value) > 10:
            raise PydanticCustomError(
                "social_links_max_items", "socialLinks must contain at most 10 items"
            )
        unique: list[str] = []
        seen: set[str] = set()
        for item in value:
            if len(item) > 200:
                raise PydanticCustomError(
                    "social_link_max_length",
                    "each social link must be 200 characters or fewer",
                )
            parsed = urlparse(item)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise PydanticCustomError(
                    "social_link_invalid", "each social link must be a valid URL"
                )
            if item not in seen:
                seen.add(item)
                unique.append(item)
        return unique

    @field_validator("socialUrl", mode="before")
    @classmethod
    def _trim_social_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("socialUrl")
    @classmethod
    def _validate_social_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if len(value) > 200:
            raise PydanticCustomError(
                "social_url_max_length", "socialUrl must be 200 characters or fewer"
            )
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise PydanticCustomError(
                "social_url_invalid", "socialUrl must be a valid URL"
            )
        return value

    @field_validator("notes", mode="before")
    @classmethod
    def _trim_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("notes")
    @classmethod
    def _validate_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if len(value) > 1000:
            raise PydanticCustomError(
                "notes_max_length", "notes must be 1000 characters or fewer"
            )
        return value


class GoalIntakeAnswer(BaseModel):
    questionId: str
    type: GoalIntakeAnswerType
    value: str | list[str]

    model_config = {"extra": "forbid"}

    @field_validator("questionId", mode="before")
    @classmethod
    def _trim_question_id(cls, value: str) -> str:
        if not isinstance(value, str):
            raise PydanticCustomError("question_id_required", "questionId is required")
        trimmed = value.strip()
        if not trimmed:
            raise PydanticCustomError("question_id_required", "questionId is required")
        if len(trimmed) > 120:
            raise PydanticCustomError(
                "question_id_max_length", "questionId must be 120 characters or fewer"
            )
        return trimmed

    @field_validator("value", mode="before")
    @classmethod
    def _normalize_value(cls, value: object) -> str | list[str]:
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, list):
            normalized: list[str] = []
            seen: set[str] = set()
            for item in value:
                if not isinstance(item, str):
                    continue
                trimmed = item.strip()
                if not trimmed or trimmed in seen:
                    continue
                seen.add(trimmed)
                normalized.append(trimmed)
            return normalized
        return ""


class GoalIntakeAnswers(BaseModel):
    goalId: str
    answers: list[GoalIntakeAnswer] = Field(default_factory=list)

    model_config = {"extra": "forbid"}

    @field_validator("goalId", mode="before")
    @classmethod
    def _trim_goal_id(cls, value: str) -> str:
        if not isinstance(value, str):
            raise PydanticCustomError("goal_id_required", "goalId is required")
        trimmed = value.strip()
        if not trimmed:
            raise PydanticCustomError("goal_id_required", "goalId is required")
        if len(trimmed) > 64:
            raise PydanticCustomError(
                "goal_id_max_length", "goalId must be 64 characters or fewer"
            )
        return trimmed

    @field_validator("answers")
    @classmethod
    def _validate_answers(cls, value: list[GoalIntakeAnswer]) -> list[GoalIntakeAnswer]:
        if len(value) > 30:
            raise PydanticCustomError(
                "answers_max_items", "answers must contain at most 30 items"
            )
        ids = [answer.questionId for answer in value]
        if len(set(ids)) != len(ids):
            raise PydanticCustomError("answers_unique", "questionIds must be unique")
        return value


class MeResponse(BaseModel):
    uid: str
    email: str
    displayName: str
    role: str
    status: UserStatus
    roleRaw: str | None = None
    level: int = 1
    selectedGoalId: str | None = None
    selectedGoalTitle: str | None = None
    goalIntakeAnswers: GoalIntakeAnswers | None = None
    youtubeOnboarding: YoutubeOnboarding | None = None
    profileForm: ProfileFormModel = Field(default_factory=ProfileFormModel)
    selectedCourses: list[str] = Field(default_factory=list)
    selectedLessons: list[SelectedLesson] = Field(default_factory=list)
    ownedLessons: list[SelectedLesson] = Field(default_factory=list)
    preferredCurrency: PreferredCurrency = "USD"
    isFirstHundred: bool = False
    subscriptionSelected: bool | None = None


@router.get("/me", response_model=MeResponse)
async def get_me(user: dict = Depends(get_current_user)) -> MeResponse:
    return user


@router.get("/me/payments")
async def list_my_payments(
    user: dict = Depends(get_current_user),
    limit: int = Query(10, ge=1, le=50),
):
    """Invoices of the current student, newest first.

    Covers invoices issued by staff after an expert consultation: without this
    the student would never see the amount and the activation code.
    """
    db = get_firestore_client()
    query = (
        db.collection("payments")
        .where("userUid", "==", user["uid"])
        .order_by("createdAt", direction=firestore.Query.DESCENDING)
        .limit(limit)
    )
    items = []
    for snap in query.stream():
        data = snap.to_dict() or {}
        items.append(
            {
                "id": snap.id,
                "amount": data.get("amount"),
                "currency": data.get("currency"),
                "activationCode": data.get("activationCode"),
                "status": data.get("status"),
                "selectedLessons": data.get("selectedLessons") or [],
                "selectedCourses": data.get("selectedCourses") or [],
                "note": data.get("note"),
                "createdAt": data.get("createdAt"),
            }
        )
    return {"items": items, "redirectUrl": PAYMENT_REDIRECT_URL}


class PatchMeRequest(BaseModel):
    displayName: str | None = None
    selectedGoalId: str | None = None
    goalIntakeAnswers: GoalIntakeAnswers | None = None
    youtubeOnboarding: YoutubeOnboarding | None = None
    profileForm: ProfileFormModel | None = None
    selectedCourses: list[str] | None = None
    selectedLessons: list[SelectedLesson] | None = None
    preferredCurrency: PreferredCurrency | None = None
    subscriptionSelected: bool | None = None

    model_config = {"extra": "forbid"}

    @field_validator("displayName", mode="before")
    @classmethod
    def _trim_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("displayName")
    @classmethod
    def _validate_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if len(value) > 60:
            raise PydanticCustomError(
                "display_name_max_length",
                "displayName must be 60 characters or fewer",
            )
        return value

    @field_validator("selectedGoalId", mode="before")
    @classmethod
    def _trim_selected_goal_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("selectedGoalId")
    @classmethod
    def _validate_selected_goal_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if len(value) > 64:
            raise PydanticCustomError(
                "selected_goal_id_max_length",
                "selectedGoalId must be 64 characters or fewer",
            )
        return value

    @field_validator("selectedCourses", mode="before")
    @classmethod
    def _normalize_selected_courses(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        normalized: list[str] = []
        for item in value:
            if not isinstance(item, str):
                continue
            trimmed = item.strip()
            if trimmed:
                normalized.append(trimmed)
        return normalized

    @field_validator("selectedCourses")
    @classmethod
    def _validate_selected_courses(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if len(value) > 20:
            raise PydanticCustomError(
                "selected_courses_max_items",
                "selectedCourses must contain at most 20 items",
            )
        if len(set(value)) != len(value):
            raise PydanticCustomError(
                "selected_courses_unique", "selectedCourses must be unique"
            )
        return value

    @field_validator("selectedLessons")
    @classmethod
    def _validate_selected_lessons(
        cls, value: list[SelectedLesson] | None
    ) -> list[SelectedLesson] | None:
        if value is None:
            return None
        if len(value) > 100:
            raise PydanticCustomError(
                "selected_lessons_max_items",
                "selectedLessons must contain at most 100 items",
            )
        pairs = {(item.courseId, item.lessonId) for item in value}
        if len(pairs) != len(value):
            raise PydanticCustomError(
                "selected_lessons_unique", "selectedLessons must be unique"
            )
        return value


def _sanitize_optional_text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    trimmed = value.strip()
    return trimmed or None


def _sanitize_profile_form(
    existing: dict[str, Any] | None,
    incoming: ProfileFormModel,
) -> dict[str, Any]:
    merged = dict(existing or {})
    payload = incoming.model_dump(exclude_unset=True)
    for key, value in payload.items():
        if key in {
            "firstName",
            "lastName",
            "aboutMe",
            "telegram",
            "socialUrl",
            "notes",
        }:
            merged[key] = _sanitize_optional_text(value)
        else:
            merged[key] = value
    social_links = merged.get("socialLinks")
    if not social_links and _sanitize_optional_text(merged.get("socialUrl")):
        social_links = [_sanitize_optional_text(merged.get("socialUrl"))]
    normalized = {
        "firstName": _sanitize_optional_text(merged.get("firstName")),
        "lastName": _sanitize_optional_text(merged.get("lastName")),
        "aboutMe": _sanitize_optional_text(merged.get("aboutMe"))
        or _sanitize_optional_text(merged.get("notes")),
        "submitted": merged.get("submitted")
        if isinstance(merged.get("submitted"), bool)
        else None,
        "telegram": _sanitize_optional_text(merged.get("telegram")),
        "socialLinks": social_links if isinstance(social_links, list) else [],
        "socialUrl": _sanitize_optional_text(merged.get("socialUrl")),
        "experienceLevel": merged.get("experienceLevel"),
        "notes": _sanitize_optional_text(merged.get("notes")),
    }
    # Keep read path backward-compatible with legacy/invalid stored values.
    try:
        validated = ProfileFormModel.model_validate(normalized).model_dump()
        if not validated.get("socialUrl") and validated.get("socialLinks"):
            validated["socialUrl"] = validated["socialLinks"][0]
        if not validated.get("notes") and validated.get("aboutMe"):
            validated["notes"] = validated["aboutMe"]
        return validated
    except Exception:
        return {
            "firstName": None,
            "lastName": None,
            "aboutMe": None,
            "submitted": None,
            "telegram": None,
            "socialLinks": [],
            "socialUrl": None,
            "experienceLevel": None,
            "notes": None,
        }


def _sanitize_goal_intake_answers(value: object) -> dict[str, Any] | None:
    if value is None:
        return None
    try:
        return GoalIntakeAnswers.model_validate(value).model_dump()
    except Exception:
        return None


def _sanitize_selected_courses(value: list[str]) -> list[str]:
    normalized = [item.strip() for item in value if item.strip()]
    unique: list[str] = []
    seen: set[str] = set()
    for item in normalized:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def _sanitize_lesson_pairs(value: object) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    normalized: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in value:
        if not isinstance(item, dict):
            continue
        course_id = _sanitize_optional_text(item.get("courseId"))
        lesson_id = _sanitize_optional_text(item.get("lessonId"))
        if not course_id or not lesson_id:
            continue
        pair = (course_id, lesson_id)
        if pair in seen:
            continue
        seen.add(pair)
        normalized.append({"courseId": course_id, "lessonId": lesson_id})
    return normalized


def _course_id_from_step(data: dict[str, Any]) -> str | None:
    course_id = _sanitize_optional_text(data.get("courseId"))
    if course_id:
        return course_id
    return _sanitize_optional_text(data.get("sourceCourseId"))


def _student_course_payload(
    db: firestore.Client, course_id: str
) -> dict[str, Any] | None:
    course = get_course_by_id(db, course_id)
    if not course:
        return None
    return {
        "id": course.id,
        "title": course.title,
        "shortDescription": course.description,
        "trialLessonUrl": course.trialLessonUrl,
        "isActive": course.isActive,
    }


def _requires_telegram(data: dict[str, Any]) -> bool:
    """The expert consultation happens in Telegram, so only the expert track
    (students who already had a channel) must leave a handle."""
    onboarding = data.get("youtubeOnboarding")
    return isinstance(onboarding, dict) and onboarding.get("track") == "expert"


def _is_profile_complete(data: dict[str, Any]) -> bool:
    profile_form = data.get("profileForm")
    if not isinstance(profile_form, dict):
        return False
    if _requires_telegram(data) and not _sanitize_optional_text(
        profile_form.get("telegram")
    ):
        return False
    if isinstance(profile_form.get("submitted"), bool) and profile_form.get(
        "submitted"
    ):
        return True
    return bool(
        _sanitize_optional_text(profile_form.get("aboutMe"))
        or _sanitize_optional_text(profile_form.get("notes"))
    )


def _validate_submitted_profile_or_400(
    profile_form: dict[str, Any], *, require_telegram: bool
) -> None:
    if not profile_form.get("submitted") or not require_telegram:
        return
    if _sanitize_optional_text(profile_form.get("telegram")):
        return
    raise AppError(
        code="validation_error",
        message="telegram is required when submitting the profile",
        status_code=400,
    )


def _onboarding_step(data: dict[str, Any]) -> str:
    if not _sanitize_optional_text(data.get("selectedGoalId")):
        return "goal_selection"
    if not _is_profile_complete(data):
        return "questionnaire"
    selected_courses = data.get("selectedCourses")
    has_courses = isinstance(selected_courses, list) and (
        len(_sanitize_selected_courses(selected_courses)) > 0
    )
    has_lessons = len(_sanitize_lesson_pairs(data.get("selectedLessons"))) > 0
    if not has_courses and not has_lessons:
        return "course_selection"
    return "checkout"


@router.patch("/me", response_model=MeResponse)
async def patch_me(
    payload: PatchMeRequest,
    user: dict = Depends(get_current_user),
) -> MeResponse:
    updates: dict[str, Any] = {}
    payload_data = payload.model_dump(exclude_unset=True)

    if not payload_data:
        raise AppError(
            code="validation_error",
            message="At least one allowed field is required",
            status_code=400,
        )

    if "displayName" in payload_data:
        display_name = payload.displayName
        if not display_name:
            raise AppError(
                code="validation_error",
                message="displayName is required",
                status_code=400,
            )
        updates["displayName"] = display_name

    db = get_firestore_client()

    if "selectedGoalId" in payload_data:
        selected_goal_id_update = _sanitize_optional_text(payload.selectedGoalId)
        updates["selectedGoalId"] = selected_goal_id_update
        updates["selectedGoalTitle"] = None
        if selected_goal_id_update:
            goal_snap = db.collection("goals").document(selected_goal_id_update).get()
            if goal_snap.exists:
                goal_data = goal_snap.to_dict() or {}
                updates["selectedGoalTitle"] = _sanitize_optional_text(
                    goal_data.get("title")
                )

    if "goalIntakeAnswers" in payload_data:
        updates["goalIntakeAnswers"] = (
            payload.goalIntakeAnswers.model_dump()
            if payload.goalIntakeAnswers
            else None
        )

    if "youtubeOnboarding" in payload_data:
        updates["youtubeOnboarding"] = (
            finalize_youtube_onboarding(payload.youtubeOnboarding)
            if payload.youtubeOnboarding
            else None
        )

    if "selectedCourses" in payload_data:
        updates["selectedCourses"] = _sanitize_selected_courses(
            payload.selectedCourses or []
        )

    if "selectedLessons" in payload_data:
        updates["selectedLessons"] = _sanitize_lesson_pairs(
            [item.model_dump() for item in payload.selectedLessons or []]
        )

    if "preferredCurrency" in payload_data:
        updates["preferredCurrency"] = payload.preferredCurrency

    if "subscriptionSelected" in payload_data:
        updates["subscriptionSelected"] = payload.subscriptionSelected

    doc_ref = db.collection("users").document(user["uid"])
    snap = doc_ref.get()
    if not snap.exists:
        raise AppError(code="not_found", message="User not found", status_code=404)
    current = snap.to_dict() or {}
    current_status = ensure_user_status_with_migration(doc_ref, current)

    if "profileForm" in payload_data:
        updates["profileForm"] = _sanitize_profile_form(
            current.get("profileForm")
            if isinstance(current.get("profileForm"), dict)
            else None,
            payload.profileForm or ProfileFormModel(),
        )
        _validate_submitted_profile_or_400(
            updates["profileForm"],
            require_telegram=_requires_telegram({**current, **updates}),
        )
        first_name = _sanitize_optional_text(updates["profileForm"].get("firstName"))
        last_name = _sanitize_optional_text(updates["profileForm"].get("lastName"))
        updates["displayName"] = " ".join(
            part for part in [first_name, last_name] if part
        )

    before_step = _onboarding_step(current)
    next_state = {**current, **updates}
    after_step = _onboarding_step(next_state)
    telegram_events = (
        current.get("telegramEvents")
        if isinstance(current.get("telegramEvents"), dict)
        else {}
    )
    already_notified = bool(telegram_events.get("questionnaireCompletedAt"))
    should_send_questionnaire_completed = (
        before_step != "course_selection"
        and after_step == "course_selection"
        and not already_notified
    )
    if should_send_questionnaire_completed:
        updates["telegramEvents"] = {
            **telegram_events,
            "questionnaireCompletedAt": firestore.SERVER_TIMESTAMP,
        }

    # Students with an existing channel are handed over to a human expert, so
    # the admin is pinged once, right after the funnel answers are saved.
    saved_onboarding = updates.get("youtubeOnboarding")
    should_send_expert_request = (
        isinstance(saved_onboarding, dict)
        and saved_onboarding.get("track") == "expert"
        and not telegram_events.get("expertRequestedAt")
    )
    if should_send_expert_request:
        updates["telegramEvents"] = {
            **(updates.get("telegramEvents") or telegram_events),
            "expertRequestedAt": firestore.SERVER_TIMESTAMP,
        }

    updates["updatedAt"] = firestore.SERVER_TIMESTAMP
    doc_ref.update(updates)

    response_data = {**current, **updates}
    role_raw = current.get("role") or user.get("roleRaw") or "student"
    role = "staff" if role_raw in {"admin", "expert"} else "student"
    me_response = {
        "uid": user["uid"],
        "email": user.get("email") or current.get("email") or "",
        "displayName": (
            response_data["displayName"]
            if "displayName" in response_data
            else user.get("displayName") or ""
        ),
        "role": role,
        "status": current_status,
        "roleRaw": role_raw,
        "level": (
            response_data.get("level")
            if isinstance(response_data.get("level"), int)
            and response_data.get("level") > 0
            else 1
        ),
        "selectedGoalId": _sanitize_optional_text(response_data.get("selectedGoalId")),
        "selectedGoalTitle": _sanitize_optional_text(
            response_data.get("selectedGoalTitle")
        ),
        "goalIntakeAnswers": _sanitize_goal_intake_answers(
            response_data.get("goalIntakeAnswers")
        ),
        "youtubeOnboarding": sanitize_youtube_onboarding(
            response_data.get("youtubeOnboarding")
        ),
        "profileForm": _sanitize_profile_form(
            response_data.get("profileForm")
            if isinstance(response_data.get("profileForm"), dict)
            else None,
            ProfileFormModel(),
        ),
        "selectedCourses": _sanitize_selected_courses(
            response_data.get("selectedCourses")
            if isinstance(response_data.get("selectedCourses"), list)
            else []
        ),
        "selectedLessons": _sanitize_lesson_pairs(response_data.get("selectedLessons")),
        "ownedLessons": _sanitize_lesson_pairs(response_data.get("ownedLessons")),
        "preferredCurrency": response_data.get("preferredCurrency")
        if response_data.get("preferredCurrency") in {"USD", "EUR", "PLN", "RUB"}
        else "USD",
        "isFirstHundred": (
            response_data.get("isFirstHundred")
            if isinstance(response_data.get("isFirstHundred"), bool)
            else False
        ),
        "subscriptionSelected": (
            response_data.get("subscriptionSelected")
            if isinstance(response_data.get("subscriptionSelected"), bool)
            else None
        ),
    }
    if should_send_questionnaire_completed:
        try:
            await send_admin_message(fmt_questionnaire_completed(me_response))
        except Exception:
            logger.warning(
                "questionnaire_completed_telegram_notify_failed",
                extra={
                    "event": "questionnaire_completed_telegram_notify_failed",
                    "uid": me_response.get("uid"),
                    "email": me_response.get("email"),
                },
                exc_info=True,
            )
        await _call_questionnaire_completed_webhook(user["uid"])
    if should_send_expert_request:
        try:
            await send_admin_message(fmt_expert_request(me_response))
        except Exception:
            logger.warning(
                "expert_request_telegram_notify_failed",
                extra={
                    "event": "expert_request_telegram_notify_failed",
                    "uid": me_response.get("uid"),
                    "email": me_response.get("email"),
                },
                exc_info=True,
            )
    return me_response


class ReferralAttributionResponse(BaseModel):
    applied: bool
    code: str | None = None


@router.post("/me/referral-attribution", response_model=ReferralAttributionResponse)
async def set_referral_attribution(
    payload: ReferralAttributionRequest,
    user: dict = Depends(get_current_user),
):
    db = get_firestore_client()
    source = get_referral_source(db, payload.code)
    if not source or source.status != "active":
        raise AppError(
            code="invalid_referral_code",
            message="Unknown or inactive referral code",
            status_code=400,
        )
    attribution = set_user_referral_attribution(db, user["uid"], payload)
    if attribution is None:
        return {"applied": False, "code": None}
    return {"applied": True, "code": attribution["code"]}


def _doc_or_404(
    doc_ref: firestore.DocumentReference, code: str, message: str
) -> dict[str, Any]:
    snap = doc_ref.get()
    if not snap.exists:
        raise AppError(code=code, message=message, status_code=404)
    data = snap.to_dict() or {}
    data["id"] = snap.id
    return data


def _progress_percent(done: int, total: int) -> int:
    if total <= 0:
        return 0
    return round((done / total) * 100)


def _sync_user_progress(
    db: firestore.Client,
    uid: str,
    *,
    done_delta: int = 0,
    total_delta: int = 0,
) -> None:
    user_ref = db.collection("users").document(uid)
    snap = user_ref.get()
    if not snap.exists:
        return
    data = snap.to_dict() or {}
    prev_done = int(data.get("stepsDone") or 0)
    prev_total = int(data.get("stepsTotal") or 0)
    next_done = max(0, prev_done + done_delta)
    next_total = max(0, prev_total + total_delta)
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


@router.get("/me/plan")
async def get_my_plan(user: dict = Depends(require_active_student)):
    db = get_firestore_client()
    plan_ref = db.collection("student_plans").document(user["uid"])
    plan = _doc_or_404(plan_ref, "not_found", "Plan not found")
    return {
        "planId": user["uid"],
        "studentUid": user["uid"],
        "goalId": plan.get("goalId"),
        "createdAt": plan.get("createdAt"),
        "updatedAt": plan.get("updatedAt"),
    }


@router.get("/me/plan/steps")
async def get_my_plan_steps(user: dict = Depends(require_active_student)):
    db = get_firestore_client()
    plan_ref = db.collection("student_plans").document(user["uid"])
    _doc_or_404(plan_ref, "not_found", "Plan not found")
    steps_ref = plan_ref.collection("steps")
    query = steps_ref.order_by("order", direction=firestore.Query.ASCENDING)
    items = []
    for snap in query.stream():
        data = snap.to_dict() or {}
        data["stepId"] = snap.id
        items.append(data)
    return {"items": items}


@router.get("/me/dashboard")
async def get_my_dashboard(user: dict = Depends(require_active_student)):
    db = get_firestore_client()
    plan_ref = db.collection("student_plans").document(user["uid"])
    plan = _doc_or_404(plan_ref, "not_found", "Plan not found")

    goal = None
    goal_id = _sanitize_optional_text(plan.get("goalId"))
    if goal_id:
        goal_snap = db.collection("goals").document(goal_id).get()
        if goal_snap.exists:
            goal_data = goal_snap.to_dict() or {}
            goal = {
                "id": goal_snap.id,
                "title": goal_data.get("title"),
                "description": goal_data.get("description"),
            }

    steps_ref = plan_ref.collection("steps")
    query = steps_ref.order_by("order", direction=firestore.Query.ASCENDING)
    steps = []
    step_course_ids: list[str] = []
    seen_step_course_ids: set[str] = set()
    for snap in query.stream():
        data = snap.to_dict() or {}
        data["stepId"] = snap.id
        course_id = _course_id_from_step(data)
        if course_id:
            data["courseId"] = course_id
            if course_id not in seen_step_course_ids:
                seen_step_course_ids.add(course_id)
                step_course_ids.append(course_id)
        steps.append(data)

    selected_course_ids = _sanitize_selected_courses(
        user.get("selectedCourses")
        if isinstance(user.get("selectedCourses"), list)
        else []
    )
    course_ids = selected_course_ids + [
        course_id
        for course_id in step_course_ids
        if course_id not in set(selected_course_ids)
    ]
    courses = [
        payload
        for course_id in course_ids
        if (payload := _student_course_payload(db, course_id)) is not None
    ]

    return {
        "plan": {
            "planId": user["uid"],
            "studentUid": user["uid"],
            "goalId": plan.get("goalId"),
            "createdAt": plan.get("createdAt"),
            "updatedAt": plan.get("updatedAt"),
        },
        "goal": goal,
        "courses": {"items": courses},
        "steps": {"items": steps},
    }


class UpdateStepProgressRequest(BaseModel):
    isDone: bool


class CompleteStepRequest(BaseModel):
    comment: str | None = None
    link: str | None = None

    model_config = {"extra": "forbid"}


def _sanitize_link(value: str | None) -> str | None:
    link = _sanitize_optional_text(value)
    if link is None:
        return None
    parsed = urlparse(link)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise AppError(
            code="validation_error",
            message="link must be a valid URL",
            status_code=400,
        )
    return link


@router.patch("/me/plan/steps/{step_id}")
async def update_my_step_progress(
    step_id: str,
    payload: UpdateStepProgressRequest,
    user: dict = Depends(require_active_student),
):
    db = get_firestore_client()
    plan_ref = db.collection("student_plans").document(user["uid"])
    _doc_or_404(plan_ref, "not_found", "Plan not found")
    step_ref = plan_ref.collection("steps").document(step_id)
    prev = _doc_or_404(step_ref, "not_found", "Step not found")
    prev_done = bool(prev.get("isDone"))
    next_done = payload.isDone
    update = {
        "isDone": next_done,
        "doneAt": firestore.SERVER_TIMESTAMP if next_done else None,
        "updatedAt": firestore.SERVER_TIMESTAMP,
    }
    step_ref.update(update)
    if prev_done != next_done:
        _sync_user_progress(
            db,
            user["uid"],
            done_delta=1 if next_done else -1,
        )
    data = _doc_or_404(step_ref, "not_found", "Step not found")
    data["stepId"] = data.pop("id")
    return data


@router.post("/student/steps/{step_id}/complete", status_code=status.HTTP_201_CREATED)
async def complete_my_step(
    step_id: str,
    payload: CompleteStepRequest | None = None,
    user: dict = Depends(get_current_user),
):
    if user.get("status") != "active":
        raise AppError(
            code="status_blocked",
            message="Account disabled",
            status_code=403,
        )

    db = get_firestore_client()
    plan_ref = db.collection("student_plans").document(user["uid"])
    plan = _doc_or_404(plan_ref, "not_found", "Plan not found")

    step_ref = plan_ref.collection("steps").document(step_id)
    step = _doc_or_404(step_ref, "not_found", "Step not found")
    was_done = bool(step.get("isDone"))

    goal_id = plan.get("goalId")
    goal_title = None
    if goal_id:
        goal_snap = db.collection("goals").document(goal_id).get()
        if goal_snap.exists:
            goal_title = (goal_snap.to_dict() or {}).get("title")

    comment = _sanitize_optional_text(payload.comment if payload else None)
    link = _sanitize_link(payload.link if payload else None)
    now = firestore.SERVER_TIMESTAMP

    completion_ref = db.collection("step_completions").document()
    batch = db.batch()
    batch.update(
        step_ref,
        {
            "isDone": True,
            "doneAt": now,
            "doneComment": comment,
            "doneLink": link,
            "updatedAt": now,
        },
    )
    batch.set(
        completion_ref,
        {
            "studentUid": user["uid"],
            "studentDisplayName": user.get("displayName"),
            "goalId": goal_id,
            "goalTitle": goal_title,
            "stepId": step_id,
            "stepTitle": step.get("title"),
            "completedAt": now,
            "comment": comment,
            "link": link,
            "status": "completed",
            "revokedAt": None,
            "revokedBy": None,
            "updatedAt": now,
        },
    )
    batch.commit()
    if not was_done:
        _sync_user_progress(db, user["uid"], done_delta=1)
    try:
        await send_admin_message(
            fmt_lesson_completed(
                user,
                stepTitle=(step.get("title") or "").strip() or "-",
                goalTitle=(goal_title or "").strip() or "-",
                lessonTitle=(step.get("lessonTitle") or "").strip() or "-",
                comment=comment,
            )
        )
    except Exception:
        logger.warning(
            "lesson_completed_telegram_notify_failed",
            extra={
                "event": "lesson_completed_telegram_notify_failed",
                "uid": user.get("uid"),
                "stepId": step_id,
            },
            exc_info=True,
        )

    return {"status": "ok", "completionId": completion_ref.id}
