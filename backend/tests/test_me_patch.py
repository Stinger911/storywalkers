import anyio
from fastapi.testclient import TestClient
from google.cloud import firestore

import app.main as app_main
from app.auth import deps as auth_deps
from app.main import app
from app.routers import auth


class FakeSnap:
    def __init__(self, doc_id, data):
        self.id = doc_id
        self._data = data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return self._data


class FakeDoc:
    def __init__(self, store, doc_id):
        self._store = store
        self.id = doc_id

    def get(self):
        return FakeSnap(self.id, self._store.get(self.id))

    def update(self, data):
        if self.id not in self._store:
            raise KeyError("missing doc")
        self._store[self.id].update(_normalize(data))


class FakeCollection:
    def __init__(self, store):
        self._store = store

    def document(self, doc_id=None):
        if doc_id is None:
            raise ValueError("doc_id required for tests")
        return FakeDoc(self._store, doc_id)


class FakeFirestore:
    def __init__(self, users, goals=None):
        self._users = users
        self._goals = goals or {}

    def collection(self, name):
        if name == "users":
            return FakeCollection(self._users)
        if name == "goals":
            return FakeCollection(self._goals)
        raise ValueError("only users and goals collections supported in tests")


def _normalize(data):
    normalized = {}
    for key, value in data.items():
        if value is firestore.SERVER_TIMESTAMP:
            normalized[key] = "SERVER_TIMESTAMP"
        else:
            normalized[key] = value
    return normalized


def _override_user():
    return {
        "uid": "u1",
        "email": "u1@example.com",
        "displayName": "User One",
        "role": "student",
        "status": "active",
        "roleRaw": "student",
    }


def _override_user_disabled():
    return {
        "uid": "u1",
        "email": "u1@example.com",
        "displayName": "User One",
        "role": "student",
        "status": "disabled",
        "roleRaw": "student",
    }


def test_patch_me_requires_auth():
    client = TestClient(app)
    response = client.patch("/api/me", json={"displayName": "New"})
    assert response.status_code == 401


def test_patch_me_rejects_extra_fields(monkeypatch):
    users = {"u1": {"displayName": "User One", "email": "u1@example.com"}}
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    response = client.patch("/api/me", json={"displayName": "New", "role": "admin"})
    assert response.status_code == 400

    app.dependency_overrides.clear()


def test_patch_me_logs_validation_errors_without_request_body(monkeypatch):
    users = {"u1": {"displayName": "User One", "email": "u1@example.com"}}
    fake_db = FakeFirestore(users)
    log_calls: list[tuple[str, dict]] = []

    def _fake_warning(message, *, extra):
        log_calls.append((message, extra))

    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    monkeypatch.setattr(app_main.logger, "warning", _fake_warning)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    response = client.patch("/api/me", json={"profileForm": {"unknown": "x"}})

    assert response.status_code == 400
    assert response.json()["error"]["message"] == "Request validation failed"
    assert len(log_calls) == 1
    message, extra = log_calls[0]
    assert message == "request_validation_failed"
    assert extra["path"] == "/api/me"
    assert extra["method"] == "PATCH"
    assert "request_body" not in extra
    assert extra["errors"]

    app.dependency_overrides.clear()


def test_patch_me_rejects_forbidden_fields(monkeypatch):
    users = {"u1": {"displayName": "User One", "email": "u1@example.com"}}
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    for field, value in [("role", "admin"), ("status", "disabled"), ("email", "x@y.z")]:
        response = client.patch("/api/me", json={field: value})
        assert response.status_code == 400

    app.dependency_overrides.clear()


def test_patch_me_validates_display_name(monkeypatch):
    users = {"u1": {"displayName": "User One", "email": "u1@example.com"}}
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    response = client.patch("/api/me", json={"displayName": "   "})
    assert response.status_code == 400

    response = client.patch("/api/me", json={"displayName": "x" * 61})
    assert response.status_code == 400
    response = client.patch("/api/me", json={})
    assert response.status_code == 400

    app.dependency_overrides.clear()


def test_patch_me_trims_and_updates_self(monkeypatch):
    users = {
        "u1": {"displayName": "User One", "email": "u1@example.com"},
        "u2": {"displayName": "User Two", "email": "u2@example.com"},
    }
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    response = client.patch("/api/me", json={"displayName": "  New Name  "})
    assert response.status_code == 200
    payload = response.json()
    assert payload["displayName"] == "New Name"
    assert users["u1"]["displayName"] == "New Name"
    assert users["u1"]["updatedAt"] == "SERVER_TIMESTAMP"
    assert users["u2"]["displayName"] == "User Two"

    app.dependency_overrides.clear()


def test_patch_me_updates_onboarding_fields(monkeypatch):
    users = {
        "u1": {
            "displayName": "User One",
            "email": "u1@example.com",
            "profileForm": {
                "firstName": "Existing",
                "lastName": "Name",
                "submitted": None,
                "telegram": "@old",
                "socialUrl": None,
                "experienceLevel": "beginner",
                "notes": None,
            },
        }
    }
    fake_db = FakeFirestore(users, goals={"goal-1": {"title": "Goal One"}})
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    response = client.patch(
        "/api/me",
        json={
            "selectedGoalId": "  goal-1  ",
            "selectedCourses": [" course-a ", "", "course-b"],
            "preferredCurrency": "EUR",
            "subscriptionSelected": True,
            "profileForm": {
                "firstName": "  Alice  ",
                "lastName": "  Rivera  ",
                "submitted": True,
                "telegram": "  @new  ",
                "experienceLevel": "advanced",
            },
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["level"] == 1
    assert payload["selectedGoalId"] == "goal-1"
    assert payload["selectedGoalTitle"] == "Goal One"
    assert payload["selectedCourses"] == ["course-a", "course-b"]
    assert payload["preferredCurrency"] == "EUR"
    assert payload["subscriptionSelected"] is True
    assert payload["displayName"] == "Alice Rivera"
    assert payload["profileForm"]["firstName"] == "Alice"
    assert payload["profileForm"]["lastName"] == "Rivera"
    assert payload["profileForm"]["submitted"] is True
    assert payload["profileForm"]["telegram"] == "@new"
    assert payload["profileForm"]["experienceLevel"] == "advanced"
    assert payload["profileForm"]["socialUrl"] is None
    assert users["u1"]["displayName"] == "Alice Rivera"
    assert users["u1"]["selectedGoalId"] == "goal-1"
    assert users["u1"]["selectedCourses"] == ["course-a", "course-b"]
    assert users["u1"]["preferredCurrency"] == "EUR"
    assert users["u1"]["subscriptionSelected"] is True
    assert users["u1"]["profileForm"]["firstName"] == "Alice"
    assert users["u1"]["profileForm"]["lastName"] == "Rivera"
    assert users["u1"]["profileForm"]["submitted"] is True
    assert users["u1"]["profileForm"]["telegram"] == "@new"
    assert users["u1"]["profileForm"]["experienceLevel"] == "advanced"
    assert users["u1"]["updatedAt"] == "SERVER_TIMESTAMP"

    app.dependency_overrides.clear()


def test_patch_me_rejects_submitted_profile_without_telegram(monkeypatch):
    # The expert track promises a consultation, and it happens in Telegram.
    users = {
        "u1": {
            "displayName": "User One",
            "email": "u1@example.com",
            "profileForm": {},
            "youtubeOnboarding": {"hasChannel": True, "track": "expert"},
        }
    }
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    response = client.patch(
        "/api/me",
        json={
            "profileForm": {
                "aboutMe": "About me",
                "submitted": True,
                "telegram": None,
            }
        },
    )

    assert response.status_code == 400
    assert response.json()["error"]["message"] == (
        "telegram is required when submitting the profile"
    )

    app.dependency_overrides.clear()


def test_patch_me_accepts_submitted_profile_without_telegram_off_expert_track(
    monkeypatch,
):
    users = {
        "u1": {
            "displayName": "User One",
            "email": "u1@example.com",
            "profileForm": {},
            "youtubeOnboarding": {"hasChannel": False, "track": "self_serve"},
        }
    }
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    response = client.patch(
        "/api/me",
        json={
            "profileForm": {
                "aboutMe": "About me",
                "submitted": True,
                "telegram": None,
            }
        },
    )

    assert response.status_code == 200
    assert response.json()["profileForm"]["submitted"] is True
    assert users["u1"]["profileForm"]["telegram"] is None

    app.dependency_overrides.clear()


def test_profile_complete_needs_telegram_only_on_expert_track():
    profile = {"profileForm": {"submitted": True, "telegram": None}}
    assert auth._is_profile_complete(profile) is True
    expert = {**profile, "youtubeOnboarding": {"track": "expert"}}
    assert auth._is_profile_complete(expert) is False
    expert["profileForm"] = {"submitted": True, "telegram": "@alice"}
    assert auth._is_profile_complete(expert) is True


def test_patch_me_clears_display_name_when_profile_names_are_removed(monkeypatch):
    users = {
        "u1": {
            "displayName": "Alice Rivera",
            "email": "u1@example.com",
            "profileForm": {
                "firstName": "Alice",
                "lastName": "Rivera",
                "aboutMe": "Existing bio",
                "submitted": True,
                "telegram": "@alice",
                "socialLinks": [],
                "socialUrl": None,
                "notes": "Existing bio",
            },
        }
    }
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    response = client.patch(
        "/api/me",
        json={
            "profileForm": {
                "firstName": "   ",
                "lastName": "   ",
                "aboutMe": "Updated bio",
            }
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["displayName"] == ""
    assert payload["profileForm"]["firstName"] is None
    assert payload["profileForm"]["lastName"] is None
    assert payload["profileForm"]["submitted"] is True
    assert users["u1"]["displayName"] == ""

    app.dependency_overrides.clear()


def test_patch_me_sends_questionnaire_completed_once_on_course_selection_transition(
    monkeypatch,
):
    users = {
        "u1": {
            "displayName": "User One",
            "email": "u1@example.com",
            "role": "student",
            "status": "active",
            "selectedGoalId": "goal-1",
            "selectedCourses": [],
            "profileForm": {
                "aboutMe": None,
                "submitted": None,
                "telegram": None,
                "socialLinks": [],
                "socialUrl": None,
                "experienceLevel": None,
                "notes": None,
            },
        }
    }
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    sent: dict[str, str] = {}

    async def _fake_send_admin_message(text: str) -> None:
        sent["text"] = text

    monkeypatch.setattr(auth, "send_admin_message", _fake_send_admin_message)
    webhook_calls: list[str] = []

    async def _fake_questionnaire_completed_webhook(uid: str) -> None:
        webhook_calls.append(uid)

    monkeypatch.setattr(
        auth,
        "_call_questionnaire_completed_webhook",
        _fake_questionnaire_completed_webhook,
    )
    client = TestClient(app)

    response = client.patch(
        "/api/me",
        json={"profileForm": {"submitted": True, "telegram": "@alice"}},
    )
    assert response.status_code == 200
    assert "text" in sent
    assert "✅ Questionnaire completed" in sent["text"]
    assert "uid: u1" in sent["text"]
    assert "email: u1@example.com" in sent["text"]
    assert "status: active" in sent["text"]
    assert "role: student" in sent["text"]
    assert (
        users["u1"]["telegramEvents"]["questionnaireCompletedAt"]
        is firestore.SERVER_TIMESTAMP
    )
    assert webhook_calls == ["u1"]

    app.dependency_overrides.clear()


def test_patch_me_questionnaire_completed_webhook_failure_logs_and_continues(
    monkeypatch,
):
    users = {
        "u1": {
            "displayName": "User One",
            "email": "u1@example.com",
            "role": "student",
            "status": "active",
            "selectedGoalId": "goal-1",
            "selectedCourses": [],
            "profileForm": {
                "aboutMe": None,
                "submitted": None,
                "telegram": None,
                "socialLinks": [],
                "socialUrl": None,
                "experienceLevel": None,
                "notes": None,
            },
        }
    }
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user

    async def _fake_send_admin_message(_text: str) -> None:
        return None

    monkeypatch.setattr(auth, "send_admin_message", _fake_send_admin_message)

    class _FailingAsyncClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, *, params):
            assert url == auth.QUESTIONNAIRE_COMPLETED_WEBHOOK_URL
            assert params == {"id": "u1"}
            raise RuntimeError("webhook down")

    log_calls: list[tuple[str, dict]] = []

    def _fake_warning(message, *, extra, exc_info):
        log_calls.append((message, extra))
        assert exc_info is True

    monkeypatch.setattr(auth.httpx, "AsyncClient", _FailingAsyncClient)
    monkeypatch.setattr(auth.logger, "warning", _fake_warning)
    client = TestClient(app)

    response = client.patch(
        "/api/me",
        json={"profileForm": {"submitted": True, "telegram": "@alice"}},
    )

    assert response.status_code == 200
    assert log_calls == [
        (
            "questionnaire_completed_webhook_failed",
            {"event": "questionnaire_completed_webhook_failed", "uid": "u1"},
        )
    ]

    app.dependency_overrides.clear()


def test_call_questionnaire_completed_webhook_sends_user_id(monkeypatch):
    calls: list[tuple[str, dict[str, str]]] = []

    class _Response:
        def raise_for_status(self):
            return None

    class _AsyncClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, *, params):
            calls.append((url, params))
            return _Response()

    monkeypatch.setattr(auth.httpx, "AsyncClient", _AsyncClient)

    anyio.run(auth._call_questionnaire_completed_webhook, "u1")

    assert calls == [
        (auth.QUESTIONNAIRE_COMPLETED_WEBHOOK_URL, {"id": "u1"}),
    ]


def test_patch_me_does_not_resend_questionnaire_completed_when_already_marked(
    monkeypatch,
):
    users = {
        "u1": {
            "displayName": "User One",
            "email": "u1@example.com",
            "role": "student",
            "status": "active",
            "selectedGoalId": "goal-1",
            "selectedCourses": [],
            "telegramEvents": {"questionnaireCompletedAt": "2026-01-01T00:00:00Z"},
            "profileForm": {
                "aboutMe": None,
                "submitted": None,
                "telegram": None,
                "socialLinks": [],
                "socialUrl": None,
                "experienceLevel": None,
                "notes": None,
            },
        }
    }
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    calls = {"count": 0}

    async def _fake_send_admin_message(_text: str) -> None:
        calls["count"] += 1

    monkeypatch.setattr(auth, "send_admin_message", _fake_send_admin_message)
    client = TestClient(app)

    response = client.patch(
        "/api/me",
        json={"profileForm": {"experienceLevel": "beginner"}},
    )
    assert response.status_code == 200
    assert calls["count"] == 0
    assert (
        users["u1"]["telegramEvents"]["questionnaireCompletedAt"]
        == "2026-01-01T00:00:00Z"
    )

    app.dependency_overrides.clear()


def test_patch_me_accepts_preferred_currency_pln(monkeypatch):
    users = {
        "u1": {
            "displayName": "User One",
            "email": "u1@example.com",
        }
    }
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    response = client.patch("/api/me", json={"preferredCurrency": "PLN"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["level"] == 1
    assert payload["preferredCurrency"] == "PLN"
    assert users["u1"]["preferredCurrency"] == "PLN"

    app.dependency_overrides.clear()


def test_patch_me_migrates_missing_status(monkeypatch):
    users = {
        "u1": {
            "displayName": "User One",
            "email": "u1@example.com",
        }
    }
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    response = client.patch("/api/me", json={"displayName": "New Name"})
    assert response.status_code == 200
    assert response.json()["status"] == "active"
    assert users["u1"]["status"] == "active"
    assert users["u1"]["updatedAt"] == "SERVER_TIMESTAMP"

    app.dependency_overrides.clear()


def test_patch_me_rejects_invalid_stored_status(monkeypatch):
    users = {
        "u1": {
            "displayName": "User One",
            "email": "u1@example.com",
            "status": "paused",
        }
    }
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    response = client.patch("/api/me", json={"displayName": "New Name"})
    assert response.status_code == 400

    app.dependency_overrides.clear()


def test_patch_me_allows_subscription_selection_during_incomplete_onboarding_for_non_active(
    monkeypatch,
):
    users = {
        "u1": {
            "displayName": "User One",
            "email": "u1@example.com",
            "status": "disabled",
        }
    }
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user_disabled
    client = TestClient(app)

    response = client.patch("/api/me", json={"subscriptionSelected": True})
    assert response.status_code == 200
    assert users["u1"]["subscriptionSelected"] is True

    app.dependency_overrides.clear()


def test_patch_me_allows_subscription_selection_for_non_active_after_onboarding(
    monkeypatch,
):
    users = {
        "u1": {
            "displayName": "User One",
            "email": "u1@example.com",
            "status": "disabled",
            "selectedGoalId": "goal-1",
            "selectedCourses": ["course-a"],
            "profileForm": {
                "aboutMe": "Ready to go",
                "submitted": True,
                "telegram": None,
                "socialLinks": [],
                "socialUrl": None,
                "experienceLevel": None,
                "notes": "Ready to go",
            },
        }
    }
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user_disabled
    client = TestClient(app)

    response = client.patch("/api/me", json={"subscriptionSelected": True})
    assert response.status_code == 200
    assert users["u1"]["subscriptionSelected"] is True

    app.dependency_overrides.clear()


def test_patch_me_validates_onboarding_fields(monkeypatch):
    users = {"u1": {"displayName": "User One", "email": "u1@example.com"}}
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    long_notes = "x" * 1001
    too_many_courses = [f"c{i}" for i in range(21)]
    cases = [
        {"profileForm": {"telegram": "bad-telegram"}},
        {"profileForm": {"telegram": "@" + ("a" * 65)}},
        {"profileForm": {"socialUrl": "notaurl"}},
        {"profileForm": {"socialUrl": "https://example.com/" + ("x" * 190)}},
        {"profileForm": {"notes": long_notes}},
        {"selectedGoalId": "x" * 65},
        {"selectedCourses": ["c1", "c1"]},
        {"selectedCourses": too_many_courses},
        {"preferredCurrency": "AUD"},
    ]
    for payload in cases:
        response = client.patch("/api/me", json=payload)
        assert response.status_code == 400

    app.dependency_overrides.clear()


def test_patch_me_saves_goal_intake_answers(monkeypatch):
    users = {"u1": {"displayName": "User One", "email": "u1@example.com"}}
    fake_db = FakeFirestore(users)
    monkeypatch.setattr(auth, "get_firestore_client", lambda: fake_db)
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    client = TestClient(app)

    response = client.patch(
        "/api/me",
        json={
            "goalIntakeAnswers": {
                "goalId": "goal-1",
                "answers": [
                    {
                        "questionId": "background",
                        "type": "text",
                        "value": "  Beginner  ",
                    },
                    {
                        "questionId": "interests",
                        "type": "multi_select",
                        "value": ["Editing", "", "Editing", "Writing"],
                    },
                ],
            }
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["goalIntakeAnswers"] == {
        "goalId": "goal-1",
        "answers": [
            {"questionId": "background", "type": "text", "value": "Beginner"},
            {
                "questionId": "interests",
                "type": "multi_select",
                "value": ["Editing", "Writing"],
            },
        ],
    }
    assert users["u1"]["goalIntakeAnswers"] == payload["goalIntakeAnswers"]

    app.dependency_overrides.clear()
