import base64
import json

from fastapi.testclient import TestClient

from app.main import app
from app.routers import gmail_webhook


class _Settings:
    def __init__(self):
        self.GMAIL_WEBHOOK_SECRET = "whsec-1"
        self.BOOSTY_EMAIL_FILTER = "Boosty"
        self.GMAIL_WEBHOOK_MAX_MESSAGES = 20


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

    def get(self):
        return _FakeSnap(self)

    def set(self, data, merge=False):
        payload = dict(data)
        if merge and self.id in self._store:
            self._store[self.id].update(payload)
        else:
            self._store[self.id] = payload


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


class _FakeFirestore:
    def __init__(self):
        self._settings: dict[str, dict] = {}
        self._payments: dict[str, dict] = {}
        self._users: dict[str, dict] = {}

    def collection(self, name):
        if name == "settings":
            return _FakeCollection(self._settings)
        if name == "payments":
            return _FakeCollection(self._payments)
        if name == "users":
            return _FakeCollection(self._users)
        raise ValueError(f"unsupported collection {name}")


def _pubsub_body(email: str, history_id: str) -> dict:
    encoded = base64.b64encode(
        json.dumps({"emailAddress": email, "historyId": history_id}).encode("utf-8")
    ).decode("ascii")
    return {"message": {"data": encoded}}


def test_gmail_webhook_rejects_invalid_secret(monkeypatch):
    monkeypatch.setattr(gmail_webhook, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gmail_webhook, "get_firestore_client", _FakeFirestore)
    client = TestClient(app)

    response = client.post(
        "/webhooks/gmail",
        headers={"X-Webhook-Secret": "wrong"},
        json=_pubsub_body("user@example.com", "100"),
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


def test_gmail_webhook_updates_history_checkpoint(monkeypatch):
    fake_db = _FakeFirestore()
    fake_db._settings["gmail"] = {
        "enabled": True,
        "watchTopic": "projects/p/topics/gmail",
        "lastHistoryId": "90",
    }
    monkeypatch.setattr(gmail_webhook, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gmail_webhook, "get_firestore_client", lambda: fake_db)

    class _FakeGmailClient:
        def list_history(self, _start):
            return []

    monkeypatch.setattr(gmail_webhook, "GmailClient", _FakeGmailClient)
    client = TestClient(app)

    response = client.post(
        "/webhooks/gmail",
        headers={"X-Webhook-Secret": "whsec-1"},
        json=_pubsub_body("user@example.com", "101"),
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert fake_db._settings["gmail"]["lastHistoryId"] == "101"


def test_gmail_webhook_triggers_activation_for_boosty_codes(monkeypatch):
    fake_db = _FakeFirestore()
    fake_db._settings["gmail"] = {
        "enabled": True,
        "watchTopic": "projects/p/topics/gmail",
        "lastHistoryId": "150",
    }
    monkeypatch.setattr(gmail_webhook, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gmail_webhook, "get_firestore_client", lambda: fake_db)

    class _FakeGmailClient:
        def list_history(self, _start):
            return ["m1"]

        def get_message(self, message_id: str, format: str = "full"):
            _ = (message_id, format)
            return {
                "headers": {
                    "From": "Boosty <payments@boosty.to>",
                    "Subject": "Boosty payment confirmation",
                },
                "bodyText": "Thanks! Activation code: SW-ABCD2345",
            }

    activated: list[tuple[str, str | None]] = []

    def _fake_activate(_db, code: str, evidence: str | None = None):
        activated.append((code, evidence))
        return True

    monkeypatch.setattr(gmail_webhook, "GmailClient", _FakeGmailClient)
    monkeypatch.setattr(gmail_webhook, "activate_by_code", _fake_activate)
    client = TestClient(app)

    response = client.post(
        "/webhooks/gmail",
        headers={"X-Webhook-Secret": "whsec-1"},
        json=_pubsub_body("user@example.com", "202"),
    )

    assert response.status_code == 200
    assert activated
    assert activated[0][0] == "SW-ABCD2345"
    assert "gmail_message_id=m1" in (activated[0][1] or "")
    assert fake_db._settings["gmail"]["lastHistoryId"] == "202"


def test_gmail_webhook_accepts_direct_n8n_payload_without_gmail_settings(monkeypatch):
    fake_db = _FakeFirestore()
    monkeypatch.setattr(gmail_webhook, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gmail_webhook, "get_firestore_client", lambda: fake_db)

    activated: list[tuple[str, str | None]] = []

    def _fake_activate(_db, code: str, evidence: str | None = None):
        activated.append((code, evidence))
        return True

    monkeypatch.setattr(gmail_webhook, "activate_by_code", _fake_activate)
    client = TestClient(app)

    response = client.post(
        "/webhooks/gmail",
        headers={"X-Webhook-Secret": "whsec-1"},
        json={
            "from": "Boosty <payments@boosty.to>",
            "subject": "Boosty payment confirmation",
            "text": "Activation code: SW-ZYXW9876",
            "messageId": "n8n-msg-1",
        },
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert activated == [
        (
            "SW-ZYXW9876",
            "gmail_message_id=n8n-msg-1;email_address=-;history_id=-;subject=Boosty payment confirmation",
        )
    ]


def test_gmail_webhook_accepts_direct_n8n_payload_and_persists_history(monkeypatch):
    fake_db = _FakeFirestore()
    monkeypatch.setattr(gmail_webhook, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gmail_webhook, "get_firestore_client", lambda: fake_db)

    activated: list[tuple[str, str | None]] = []

    def _fake_activate(_db, code: str, evidence: str | None = None):
        activated.append((code, evidence))
        return True

    monkeypatch.setattr(gmail_webhook, "activate_by_code", _fake_activate)
    client = TestClient(app)

    response = client.post(
        "/webhooks/gmail",
        headers={"X-Webhook-Secret": "whsec-1"},
        json={
            "message": {
                "headers": [
                    {"name": "From", "value": "Boosty <payments@boosty.to>"},
                    {"name": "Subject", "value": "Boosty payment confirmation"},
                ],
                "bodyText": "Activation code: SW-ASDF1234",
                "emailAddress": "user@example.com",
                "historyId": "501",
                "id": "n8n-msg-2",
            }
        },
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert activated
    assert activated[0][0] == "SW-ASDF1234"
    assert "gmail_message_id=n8n-msg-2" in (activated[0][1] or "")
    assert fake_db._settings["gmail"]["lastHistoryId"] == "501"


def test_gmail_webhook_direct_payload_logs_processed_event(monkeypatch):
    fake_db = _FakeFirestore()
    monkeypatch.setattr(gmail_webhook, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gmail_webhook, "get_firestore_client", lambda: fake_db)
    monkeypatch.setattr(
        gmail_webhook, "activate_by_code", lambda *_args, **_kwargs: True
    )

    log_calls: list[tuple[str, dict]] = []

    class _Logger:
        def info(self, message: str, *, extra: dict | None = None):
            log_calls.append((message, extra or {}))

    monkeypatch.setattr(gmail_webhook, "logger", _Logger())
    client = TestClient(app)

    response = client.post(
        "/webhooks/gmail",
        headers={"X-Webhook-Secret": "whsec-1"},
        json={
            "from": "Boosty <payments@boosty.to>",
            "subject": "Boosty payment confirmation",
            "text": "Activation code: SW-ZYXW9876",
            "messageId": "n8n-msg-1",
            "historyId": "777",
        },
    )

    assert response.status_code == 200
    assert log_calls == [
        (
            "gmail_webhook_processed",
            {
                "event": "gmail_webhook_processed",
                "incomingHistoryId": "777",
                "activationCodes": 1,
                "messagesSeen": 1,
                "messagesProcessed": 1,
                "maxMessages": 1,
                "deliveryMode": "direct",
            },
        )
    ]


def test_gmail_webhook_notifies_when_processed_email_has_no_activation_code(
    monkeypatch,
):
    fake_db = _FakeFirestore()
    monkeypatch.setattr(gmail_webhook, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gmail_webhook, "get_firestore_client", lambda: fake_db)

    sent_messages: list[str] = []

    def _fake_notify(text: str) -> None:
        sent_messages.append(text)

    monkeypatch.setattr(gmail_webhook, "_notify_admin_async", _fake_notify)
    client = TestClient(app)

    response = client.post(
        "/webhooks/gmail",
        headers={"X-Webhook-Secret": "whsec-1"},
        json={
            "from": "Boosty <payments@boosty.to>",
            "subject": "Boosty payment confirmation",
            "text": "Thanks for your payment",
            "messageId": "n8n-msg-3",
            "emailAddress": "user@example.com",
            "historyId": "888",
        },
    )

    assert response.status_code == 200
    assert len(sent_messages) == 1
    assert "ℹ️ Email processed without activation" in sent_messages[0]
    assert "reason: activation_code_not_found_in_message" in sent_messages[0]
    assert "delivery_mode: direct" in sent_messages[0]
    assert "message_id: n8n-msg-3" in sent_messages[0]
    assert "email_address: user@example.com" in sent_messages[0]
    assert "history_id: 888" in sent_messages[0]


def test_gmail_webhook_parses_n8n_donation_and_saves_boosty_user_id(monkeypatch):
    fake_db = _FakeFirestore()
    fake_db._users["u1"] = {
        "email": "maria16392@gmail.com",
        "displayName": "Maria App",
        "role": "student",
        "status": "active",
    }
    monkeypatch.setattr(gmail_webhook, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gmail_webhook, "get_firestore_client", lambda: fake_db)

    sent_messages: list[str] = []
    monkeypatch.setattr(gmail_webhook, "_notify_admin_async", sent_messages.append)

    client = TestClient(app)

    response = client.post(
        "/webhooks/gmail",
        headers={"X-Webhook-Secret": "whsec-1"},
        json={
            "emailId": "n8n-msg-4",
            "from": "Boosty <noreply@boosty.to>",
            "subject": "У вас новый донат",
            "text": (
                "Boosty.\n"
                "У вас новый донат\n"
                "Мария П.\n"
                "maria16392@gmail.com\n"
                "+ 300 ₽\n"
                "Плательщик компенсировал вам комиссию сервиса\n"
                "Написать сообщение"
            ),
            "html": (
                '<a href="https://boosty.to/app/messages?userId=43061401&from=email">'
                "Написать сообщение</a>"
            ),
            "date": "2026-03-20T09:30:00+00:00",
            "historyId": "901",
        },
    )

    assert response.status_code == 200
    assert fake_db._users["u1"]["boostyUserId"] == "43061401"
    assert len(sent_messages) == 1
    assert "💸 Boosty donation" in sent_messages[0]
    assert "event_type: donation" in sent_messages[0]
    assert "user_name: Maria App" in sent_messages[0]
    assert "user_email: maria16392@gmail.com" in sent_messages[0]
    assert "boosty_name: Мария П." in sent_messages[0]
    assert "boosty_user_id: 43061401" in sent_messages[0]
    assert "boosty_email: maria16392@gmail.com" in sent_messages[0]
    assert "amount: 300 ₽" in sent_messages[0]
    assert "service_fee_compensated: yes" in sent_messages[0]
    assert "time: 2026-03-20T09:30:00+00:00" in sent_messages[0]
    assert "message_id: n8n-msg-4" in sent_messages[0]


def test_gmail_webhook_parses_subscription_without_link_noise(monkeypatch):
    fake_db = _FakeFirestore()
    monkeypatch.setattr(gmail_webhook, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gmail_webhook, "get_firestore_client", lambda: fake_db)

    sent_messages: list[str] = []
    monkeypatch.setattr(gmail_webhook, "_notify_admin_async", sent_messages.append)

    client = TestClient(app)

    response = client.post(
        "/webhooks/gmail",
        headers={"X-Webhook-Secret": "whsec-1"},
        json={
            "emailId": "n8n-sub-1",
            "from": "Boosty <noreply@boosty.to>",
            "subject": "У вас появился новый подписчик",
            "text": (
                "Boosty.\n"
                "У вас появился новый подписчик\n"
                "[https://images.boosty.to/user/21985241/avatar?change_time=1693386646&croped=1&mh=120&mw=120]\n"
                "Вадим Тип подписки Мотиватор 300 ₽ в месяц\n"
                "Написать сообщение"
            ),
            "html": (
                '<a href="https://boosty.to/app/messages?userId=21985241&from=email">'
                "Написать сообщение</a>"
            ),
            "date": "2026-03-16T00:36:02.000Z",
        },
    )

    assert response.status_code == 200
    assert len(sent_messages) == 1
    assert "⭐ Boosty subscription" in sent_messages[0]
    assert "time: 2026-03-16T00:36:02.000Z" in sent_messages[0]
    assert "boosty_name: Вадим" in sent_messages[0]
    assert "boosty_user_id: 21985241" in sent_messages[0]
    assert "subscription_tier: Мотиватор" in sent_messages[0]
    assert "amount: 300 ₽ в месяц" in sent_messages[0]
    assert "https://images.boosty.to" not in sent_messages[0]
    assert "boosty_email:" not in sent_messages[0]
    assert "comment:" not in sent_messages[0]


def test_gmail_webhook_parses_donation_with_merged_name_email_without_comment(
    monkeypatch,
):
    fake_db = _FakeFirestore()
    fake_db._users["u1"] = {
        "email": "maria16392@gmail.com",
        "displayName": "Maria App",
        "role": "student",
        "status": "active",
    }
    monkeypatch.setattr(gmail_webhook, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gmail_webhook, "get_firestore_client", lambda: fake_db)

    sent_messages: list[str] = []
    monkeypatch.setattr(gmail_webhook, "_notify_admin_async", sent_messages.append)

    client = TestClient(app)

    response = client.post(
        "/webhooks/gmail",
        headers={"X-Webhook-Secret": "whsec-1"},
        json={
            "emailId": "n8n-don-merged-1",
            "from": "Boosty <noreply@boosty.to>",
            "subject": "У вас новый донат",
            "text": (
                "Boosty.\n"
                "У вас новый донат\n"
                "Мария\n"
                "П.maria16392@gmail.com  + 300 ₽\n"
                "Написать сообщение"
            ),
            "html": (
                '<a href="https://boosty.to/app/messages?userId=43061401&from=email">'
                "Написать сообщение</a>"
            ),
        },
    )

    assert response.status_code == 200
    assert fake_db._users["u1"]["boostyUserId"] == "43061401"
    assert "boosty_name: Мария П." in sent_messages[0]
    assert "boosty_email: maria16392@gmail.com" in sent_messages[0]
    assert "amount: 300 ₽" in sent_messages[0]
    assert "comment:" not in sent_messages[0]


def test_gmail_webhook_parses_donation_with_merged_name_email_and_comment(monkeypatch):
    fake_db = _FakeFirestore()
    fake_db._users["u1"] = {
        "email": "olesj9515727136@gmail.com",
        "displayName": "Olesya App",
        "role": "student",
        "status": "active",
    }
    monkeypatch.setattr(gmail_webhook, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gmail_webhook, "get_firestore_client", lambda: fake_db)

    sent_messages: list[str] = []
    monkeypatch.setattr(gmail_webhook, "_notify_admin_async", sent_messages.append)

    client = TestClient(app)

    response = client.post(
        "/webhooks/gmail",
        headers={"X-Webhook-Secret": "whsec-1"},
        json={
            "emailId": "n8n-don-merged-2",
            "from": "Boosty <noreply@boosty.to>",
            "subject": "У вас новый донат",
            "text": (
                "Boosty.\n"
                "У вас новый донат\n"
                "Олеся\n"
                "Фрешерolesj9515727136@gmail.com Круто + 300 ₽\n"
                "Написать сообщение"
            ),
            "html": (
                '<a href="https://boosty.to/app/messages?userId=40705654&from=email">'
                "Написать сообщение</a>"
            ),
        },
    )

    assert response.status_code == 200
    assert fake_db._users["u1"]["boostyUserId"] == "40705654"
    assert "boosty_name: Олеся Фрешер" in sent_messages[0]
    assert "boosty_email: olesj9515727136@gmail.com" in sent_messages[0]
    assert "comment: Круто" in sent_messages[0]
    assert "amount: 300 ₽" in sent_messages[0]


def test_gmail_webhook_rejects_spoofed_sender_and_failed_auth(monkeypatch):
    fake_db = _FakeFirestore()
    fake_db._users["u1"] = {
        "email": "victim@example.com",
        "displayName": "Victim",
        "role": "student",
        "status": "active",
    }
    monkeypatch.setattr(gmail_webhook, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gmail_webhook, "get_firestore_client", lambda: fake_db)
    activated: list[str] = []
    monkeypatch.setattr(
        gmail_webhook,
        "activate_by_code",
        lambda _db, code, _ev=None: activated.append(code) or True,
    )
    sent_messages: list[str] = []
    monkeypatch.setattr(gmail_webhook, "_notify_admin_async", sent_messages.append)

    client = TestClient(app)

    # Spoofed display name from non-boosty domain
    spoofed = client.post(
        "/webhooks/gmail",
        headers={"X-Webhook-Secret": "whsec-1"},
        json={
            "from": "Boosty <attacker@evil.example>",
            "subject": "У вас новый донат SW-ABCD2345",
            "text": "Boosty.\nУ вас новый донат\nAttacker\nvictim@example.com\n+ 300 ₽\nSW-ABCD2345",
            "html": '<a href="https://boosty.to/app/messages?userId=99999">msg</a>',
        },
    )
    assert spoofed.status_code == 200
    assert activated == []
    assert "boostyUserId" not in fake_db._users["u1"]

    # Right domain but failed SPF/DKIM authentication header
    failed_auth = client.post(
        "/webhooks/gmail",
        headers={"X-Webhook-Secret": "whsec-1"},
        json={
            "headers": {
                "From": "Boosty <noreply@boosty.to>",
                "Subject": "Boosty payment confirmation",
                "Authentication-Results": "mx.google.com; spf=fail; dkim=fail",
            },
            "text": "Activation code: SW-ABCD2345",
        },
    )
    assert failed_auth.status_code == 200
    assert activated == []
    assert all("reason: filter_mismatch" in msg for msg in sent_messages)
