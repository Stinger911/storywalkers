from google.cloud import firestore

from app.services import payments as payments_service


class _Settings:
    PAYMENT_REJECT_NOTIFY = True
    PAYMENT_AUTO_ACTIVATE_NOTIFY = True


class _FakeSnap:
    def __init__(self, doc):
        self._doc = doc
        self.id = doc.id
        self._data = doc._store.get(doc.id)

    @property
    def exists(self):
        return self._data is not None

    @property
    def reference(self):
        return self._doc

    def to_dict(self):
        return self._data


class _FakeDoc:
    def __init__(self, store, doc_id):
        self._store = store
        self.id = doc_id

    def get(self, transaction=None):
        _ = transaction
        return _FakeSnap(self)

    def set(self, data, merge=False):
        payload = _normalize(data)
        if merge and self.id in self._store:
            self._store[self.id].update(payload)
        else:
            self._store[self.id] = payload

    def update(self, data):
        if self.id not in self._store:
            raise KeyError("missing doc")
        self._store[self.id].update(_normalize(data))


class _FakeQuery:
    def __init__(self, store):
        self._store = store
        self._filters = []
        self._limit = None

    def where(self, field, op, value):
        self._filters.append((field, op, value))
        return self

    def limit(self, value):
        self._limit = value
        return self

    def stream(self):
        snaps = []
        for doc_id, data in self._store.items():
            include = True
            for field, op, value in self._filters:
                if op == "==":
                    include = data.get(field) == value
                else:
                    include = False
                if not include:
                    break
            if include:
                snaps.append(_FakeSnap(_FakeDoc(self._store, doc_id)))
        if self._limit is not None:
            snaps = snaps[: self._limit]
        return snaps


class _FakeCollection(_FakeQuery):
    def document(self, doc_id=None):
        if doc_id is None:
            raise ValueError("doc_id required")
        return _FakeDoc(self._store, doc_id)


class _FakeTransaction:
    def __init__(self):
        self._ops = []
        self._id = b"fake-tx"
        self._max_attempts = 1
        self._read_only = False
        self.in_progress = False
        self.committed = False

    def _begin(self, retry_id=None):
        _ = retry_id
        self.in_progress = True

    def _clean_up(self):
        self.in_progress = False

    def _rollback(self):
        self._ops.clear()
        self.in_progress = False

    def set(self, doc_ref, data, merge=False):
        self._ops.append(("set", doc_ref, data, merge))

    def update(self, doc_ref, data):
        self._ops.append(("update", doc_ref, data, False))

    def _commit(self):
        self.commit()

    def commit(self):
        for op, doc_ref, data, merge in self._ops:
            if op == "set":
                doc_ref.set(data, merge=merge)
            else:
                doc_ref.update(data)
        self.in_progress = False
        self.committed = True


class _FakeFirestore:
    def __init__(self, payments=None, users=None):
        self._payments = payments or {}
        self._users = users or {}
        self._transactions: list[_FakeTransaction] = []

    def collection(self, name):
        if name == "payments":
            return _FakeCollection(self._payments)
        if name == "users":
            return _FakeCollection(self._users)
        raise ValueError(f"unsupported collection {name}")

    def transaction(self):
        tx = _FakeTransaction()
        self._transactions.append(tx)
        return tx


def _normalize(data):
    normalized = {}
    for key, value in data.items():
        if value is firestore.SERVER_TIMESTAMP:
            normalized[key] = "SERVER_TIMESTAMP"
        else:
            normalized[key] = value
    return normalized


def test_activate_by_code_is_idempotent_when_already_activated(monkeypatch):
    fake_db = _FakeFirestore(
        payments={
            "p1": {
                "activationCode": "SW-AAAA1111",
                "status": "activated",
                "userUid": "u1",
            }
        },
        users={"u1": {"status": "disabled"}},
    )
    monkeypatch.setattr(payments_service, "get_settings", lambda: _Settings())
    sent_messages: list[str] = []
    monkeypatch.setattr(payments_service, "_notify_admin_async", sent_messages.append)

    result = payments_service.activate_by_code(fake_db, "SW-AAAA1111", "ev-1")

    assert result is True
    assert fake_db._payments["p1"]["status"] == "activated"
    assert len(fake_db._transactions) == 0
    assert len(sent_messages) == 1
    assert "ℹ️ Email activation noop" in sent_messages[0]
    assert "reason: already_activated" in sent_messages[0]
    assert "activation_code: SW-AAAA1111" in sent_messages[0]
    assert "evidence: ev-1" in sent_messages[0]


def test_activate_by_code_rejects_payment_with_invalid_status(monkeypatch):
    fake_db = _FakeFirestore(
        payments={
            "p2": {
                "activationCode": "SW-BBBB2222",
                "status": "paid",
                "userUid": "u2",
            }
        },
        users={"u2": {"status": "disabled"}},
    )
    monkeypatch.setattr(payments_service, "get_settings", lambda: _Settings())
    monkeypatch.setattr(
        payments_service,
        "append_courses_to_student_plan",
        lambda db, uid, course_ids: {"addedCourseIds": course_ids, "createdSteps": 0},
    )
    sent_messages: list[str] = []
    monkeypatch.setattr(payments_service, "_notify_admin_async", sent_messages.append)

    result = payments_service.activate_by_code(fake_db, "SW-BBBB2222", "ev-2")

    assert result is False
    assert fake_db._payments["p2"]["status"] == "paid"
    assert fake_db._payments["p2"]["emailEvidence"] == "ev-2"
    assert len(fake_db._transactions) == 0
    assert len(sent_messages) == 1
    assert "❌ Email activation failed" in sent_messages[0]
    assert "reason: invalid_payment_status" in sent_messages[0]
    assert "activation_code: SW-BBBB2222" in sent_messages[0]
    assert "payment_status: paid" in sent_messages[0]
    assert "evidence: ev-2" in sent_messages[0]


def test_activate_by_code_rejects_when_user_status_is_blocked(monkeypatch):
    fake_db = _FakeFirestore(
        payments={
            "p3": {
                "activationCode": "SW-CCCC3333",
                "status": "created",
                "userUid": "u3",
            }
        },
        users={"u3": {"status": "expired"}},
    )
    monkeypatch.setattr(payments_service, "get_settings", lambda: _Settings())
    monkeypatch.setattr(
        payments_service,
        "append_courses_to_student_plan",
        lambda db, uid, course_ids: {"addedCourseIds": course_ids, "createdSteps": 0},
    )
    sent_messages: list[str] = []
    monkeypatch.setattr(payments_service, "_notify_admin_async", sent_messages.append)

    result = payments_service.activate_by_code(fake_db, "SW-CCCC3333", "ev-3")

    assert result is False
    assert fake_db._payments["p3"]["status"] == "created"
    assert len(fake_db._transactions) == 1
    assert len(sent_messages) == 1
    assert "❌ Email activation failed" in sent_messages[0]
    assert "reason: user_not_disabled" in sent_messages[0]
    assert "user_uid: u3" in sent_messages[0]
    assert "user_status: expired" in sent_messages[0]
    assert "evidence: ev-3" in sent_messages[0]


def test_activate_by_code_appends_selected_lessons(monkeypatch):
    fake_db = _FakeFirestore(
        payments={
            "p5": {
                "activationCode": "SW-EEEE5555",
                "status": "created",
                "userUid": "u5",
                "selectedCourses": [],
                "selectedLessons": [
                    {"courseId": "course-1", "lessonId": "lesson-1"},
                    {"courseId": "course-1", "lessonId": "lesson-2"},
                ],
            }
        },
        users={"u5": {"status": "disabled"}},
    )
    monkeypatch.setattr(payments_service, "get_settings", lambda: _Settings())
    course_calls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(
        payments_service,
        "append_courses_to_student_plan",
        lambda db, uid, course_ids: course_calls.append((uid, course_ids)),
    )
    lesson_calls: list[tuple[str, list[dict]]] = []
    monkeypatch.setattr(
        payments_service,
        "append_lessons_to_student_plan",
        lambda db, uid, items: (
            lesson_calls.append((uid, items))
            or {"addedLessons": items, "createdSteps": len(items)}
        ),
    )
    sent_messages: list[str] = []
    monkeypatch.setattr(payments_service, "_notify_admin_async", sent_messages.append)

    result = payments_service.activate_by_code(fake_db, "SW-EEEE5555", "ev-5")

    assert result is True
    assert course_calls == []
    assert lesson_calls == [
        (
            "u5",
            [
                {"courseId": "course-1", "lessonId": "lesson-1"},
                {"courseId": "course-1", "lessonId": "lesson-2"},
            ],
        )
    ]
    assert fake_db._users["u5"]["status"] == "active"
    assert fake_db._payments["p5"]["status"] == "activated"


def test_activate_by_code_transaction_activates_user_and_payment(monkeypatch):
    fake_db = _FakeFirestore(
        payments={
            "p4": {
                "activationCode": "SW-DDDD4444",
                "status": "email_detected",
                "userUid": "u4",
                "selectedCourses": ["course-1"],
            }
        },
        users={"u4": {"status": "disabled"}},
    )
    monkeypatch.setattr(payments_service, "get_settings", lambda: _Settings())
    append_calls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(
        payments_service,
        "append_courses_to_student_plan",
        lambda db, uid, course_ids: (
            append_calls.append((uid, course_ids))
            or {"addedCourseIds": course_ids, "createdSteps": 2}
        ),
    )
    sent_messages: list[str] = []
    monkeypatch.setattr(payments_service, "_notify_admin_async", sent_messages.append)

    result = payments_service.activate_by_code(fake_db, "SW-DDDD4444", "ev-4")

    assert result is True
    assert len(fake_db._transactions) == 1
    assert fake_db._transactions[0].committed is True
    assert append_calls == [("u4", ["course-1"])]
    assert fake_db._users["u4"]["status"] == "active"
    assert fake_db._users["u4"]["updatedAt"] == "SERVER_TIMESTAMP"
    assert fake_db._payments["p4"]["status"] == "activated"
    assert fake_db._payments["p4"]["activatedAt"] == "SERVER_TIMESTAMP"
    assert fake_db._payments["p4"]["emailEvidence"] == "ev-4"
    assert len(sent_messages) == 1
    assert "✅ Email activation succeeded" in sent_messages[0]
    assert "payment_id: p4" in sent_messages[0]
    assert "activation_code: SW-DDDD4444" in sent_messages[0]
    assert "user_uid: u4" in sent_messages[0]
    assert "evidence: ev-4" in sent_messages[0]


def test_activate_by_code_not_found_sends_failure_notification(monkeypatch):
    fake_db = _FakeFirestore()
    monkeypatch.setattr(payments_service, "get_settings", lambda: _Settings())
    sent_messages: list[str] = []
    monkeypatch.setattr(payments_service, "_notify_admin_async", sent_messages.append)

    result = payments_service.activate_by_code(fake_db, "SW-MISSING1", "ev-404")

    assert result is False
    assert len(sent_messages) == 1
    assert "❌ Email activation failed" in sent_messages[0]
    assert "reason: activation_code_not_found" in sent_messages[0]
    assert "activation_code: SW-MISSING1" in sent_messages[0]
    assert "evidence: ev-404" in sent_messages[0]


def test_activate_by_code_leaves_blocked_user_inactive(monkeypatch):
    fake_db = _FakeFirestore(
        payments={
            "p1": {
                "activationCode": "SW-BLOCKED1",
                "status": "created",
                "userUid": "u1",
                "selectedCourses": ["c1"],
            }
        },
        users={"u1": {"status": "disabled", "accessBlocked": True}},
    )
    notifications: list[str] = []
    appended: list[str] = []
    monkeypatch.setattr(payments_service, "get_settings", lambda: _Settings())
    monkeypatch.setattr(payments_service, "_notify_admin_async", notifications.append)
    monkeypatch.setattr(
        payments_service,
        "append_courses_to_student_plan",
        lambda *_args: appended.append("courses"),
    )

    result = payments_service.activate_by_code(
        fake_db, "SW-BLOCKED1", "gmail_message_id=m1"
    )

    assert result is False
    assert fake_db._users["u1"]["status"] == "disabled"
    # The payment stays open so staff can decide what to do with the money.
    assert fake_db._payments["p1"]["status"] == "created"
    assert fake_db._payments["p1"]["emailEvidence"] == "gmail_message_id=m1"
    assert appended == []
    assert len(notifications) == 1
    assert "user_access_blocked" in notifications[0]
