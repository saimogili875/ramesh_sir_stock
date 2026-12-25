import hashlib
import hmac
import json
from dataclasses import replace

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from helpers import authenticate_client, ensure_test_env

ensure_test_env()

import app.chatbot as chatbot_mod
import app.main as main_module
from app.database import Base, get_db
from app.main import app
from app.models import AlertRule, Investment


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    return TestingSessionLocal


def _sign_body(raw: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), raw, hashlib.sha512).hexdigest()


def test_waha_webhook_hmac_owner_own_duplicate_and_yes_confirmation(monkeypatch):
    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    db = SessionLocal()
    inv = Investment(
        symbol="RELIANCE",
        expiry="2026-12-31",
        strike=1400.0,
        option_type="CE",
        side="BUY",
        entry_date="2026-12-21",
        entry_price=40.0,
        lots=1,
        lot_size=500,
        status="OPEN",
    )
    db.add(inv)
    db.commit()
    db.refresh(inv)
    inv_id = inv.id
    db.close()

    monkeypatch.setattr(
        chatbot_mod,
        "settings",
        replace(
            chatbot_mod.settings,
            waha_hmac_key="test-hmac-secret",
            whatsapp_owner="919876543210",
            groq_api_key="test-groq-key",
        ),
    )

    waha_replies = []

    async def fake_send_waha(text: str, chat_id: str = None, **kwargs):
        waha_replies.append((chat_id, text))
        return True, "HTTP 200"

    monkeypatch.setattr(main_module, "send_waha_text", fake_send_waha)

    groq_round = [0]

    def groq_handler(request: httpx.Request) -> httpx.Response:
        groq_round[0] += 1
        if groq_round[0] == 1:
            # Model proposes an alert rule change
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "propose_alert_rule",
                                            "arguments": json.dumps(
                                                {
                                                    "item_kind": "INVESTMENT",
                                                    "item_id": inv_id,
                                                    "loss_pct": 15.0,
                                                    "price_source": "OPTION",
                                                    "expiry_days": 3,
                                                }
                                            ),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Proposed 15% loss alert for RELIANCE. Reply YES to save.",
                        }
                    }
                ]
            },
        )

    orig_async_client = chatbot_mod.httpx.AsyncClient
    monkeypatch.setattr(
        chatbot_mod.httpx,
        "AsyncClient",
        lambda *a, **kw: orig_async_client(transport=httpx.MockTransport(groq_handler)),
    )

    try:
        with TestClient(app) as client:
            # 1) Bad HMAC -> 403 (even without login cookie or CSRF)
            bad_res = client.post(
                "/webhooks/waha",
                headers={"X-Webhook-Hmac": "bad-sig"},
                content=b'{"event":"message"}',
            )
            assert bad_res.status_code == 403

            # 2) Wrong sender -> ignored
            wrong_body = json.dumps(
                {
                    "event": "message",
                    "payload": {
                        "id": "msg-wrong",
                        "from": "911111111111@c.us",
                        "fromMe": False,
                        "body": "Show investments",
                    },
                }
            ).encode("utf-8")
            r_wrong = client.post(
                "/webhooks/waha",
                headers={"X-Webhook-Hmac": _sign_body(wrong_body, "test-hmac-secret")},
                content=wrong_body,
            )
            assert r_wrong.status_code == 200
            assert r_wrong.json()["reason"] == "wrong_sender"

            # 3) Own message -> ignored
            own_body = json.dumps(
                {
                    "event": "message",
                    "payload": {
                        "id": "msg-own",
                        "from": "919876543210@c.us",
                        "fromMe": True,
                        "body": "hi",
                    },
                }
            ).encode("utf-8")
            r_own = client.post(
                "/webhooks/waha",
                headers={"X-Webhook-Hmac": _sign_body(own_body, "test-hmac-secret")},
                content=own_body,
            )
            assert r_own.status_code == 200
            assert r_own.json()["reason"] == "own_message"

            # 4) Valid owner proposes alert change -> NOT saved until YES
            prop_body = json.dumps(
                {
                    "event": "message",
                    "payload": {
                        "id": "msg-1",
                        "from": "919876543210@c.us",
                        "fromMe": False,
                        "body": "Change RELIANCE loss alert to 15%",
                    },
                }
            ).encode("utf-8")
            sig1 = _sign_body(prop_body, "test-hmac-secret")
            r1 = client.post("/webhooks/waha", headers={"X-Webhook-Hmac": sig1}, content=prop_body)
            assert r1.status_code == 200
            assert "Reply YES" in r1.json()["reply"]

            # Duplicate msg-1 -> ignored
            r_dup = client.post("/webhooks/waha", headers={"X-Webhook-Hmac": sig1}, content=prop_body)
            assert r_dup.status_code == 200
            assert r_dup.json()["reason"] == "duplicate"

            # Rule NOT saved yet
            db_chk = SessionLocal()
            assert db_chk.execute(select(AlertRule)).scalars().all() == []
            db_chk.close()

            # 5) Owner replies YES -> saved!
            yes_body = json.dumps(
                {
                    "event": "message",
                    "payload": {
                        "id": "msg-2",
                        "from": "919876543210@c.us",
                        "fromMe": False,
                        "body": "YES",
                    },
                }
            ).encode("utf-8")
            r_yes = client.post(
                "/webhooks/waha",
                headers={"X-Webhook-Hmac": _sign_body(yes_body, "test-hmac-secret")},
                content=yes_body,
            )
            assert r_yes.status_code == 200
            assert r_yes.json()["reply"].startswith("Saved:")

            db_chk2 = SessionLocal()
            rule = db_chk2.execute(select(AlertRule)).scalar_one()
            assert rule.loss_pct == 15.0
            db_chk2.close()
    finally:
        app.dependency_overrides.clear()


def test_web_chat_requires_login_and_csrf(monkeypatch):
    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(
        chatbot_mod,
        "settings",
        replace(chatbot_mod.settings, groq_api_key="test-groq-key"),
    )

    def groq_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "You have 0 open investments."}}]},
        )

    orig_async_client = chatbot_mod.httpx.AsyncClient
    monkeypatch.setattr(
        chatbot_mod.httpx,
        "AsyncClient",
        lambda *a, **kw: orig_async_client(transport=httpx.MockTransport(groq_handler)),
    )

    try:
        with TestClient(app, follow_redirects=False) as anon:
            assert anon.post("/api/chat", json={"message": "hi"}).status_code in (401, 403)

        with TestClient(app) as client:
            csrf = authenticate_client(client)
            r = client.post("/api/chat", headers={"X-CSRF-Token": csrf}, json={"message": "show investments"})
            assert r.status_code == 200
            assert "0 open investments" in r.json()["reply"]
    finally:
        app.dependency_overrides.clear()
