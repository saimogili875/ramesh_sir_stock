"""Security, authentication, CSRF, encrypted token, and capability tests."""

from __future__ import annotations

from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketDisconnect

from app import main as main_module
from app.database import Base, get_db
from app.main import app, login_limiter
from app.models import AppSetting
from app.security import validate_session_secret
from app.upstox import (
    ANALYTICS_TOKEN_KEY,
    IST,
    get_active_token,
    save_access_token,
    save_analytics_token,
)
from helpers import TEST_ADMIN_PASS, TEST_ADMIN_USER, authenticate_client


@pytest.fixture()
def raw_client():
    login_limiter.clear_all()
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client, TestingSessionLocal
    app.dependency_overrides.clear()


def test_session_secret_validation():
    with pytest.raises(RuntimeError):
        validate_session_secret("")
    with pytest.raises(RuntimeError):
        validate_session_secret("change-me")
    with pytest.raises(RuntimeError):
        validate_session_secret("short")
    validate_session_secret("a-very-strong-random-session-secret-key")


def test_unauthenticated_requests_are_rejected(raw_client):
    client, _ = raw_client

    # Public /health returns ONLY status and db health
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "db": "ok"}

    # Docs disabled when DEBUG=false (unauthenticated redirects to /login; authenticated returns 404)
    assert client.get("/docs", follow_redirects=False).status_code == 302
    assert client.get("/redoc", follow_redirects=False).status_code == 302
    assert client.get("/openapi.json", follow_redirects=False).status_code == 302

    # Protected HTML pages redirect to /login
    for path in ("/stocks", "/agent", "/settings"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 302
        assert r.headers["location"] == "/login"

    # Protected API & Auth endpoints return 401
    assert client.get("/api/options").status_code == 401
    assert client.get("/api/stocks/options").status_code == 401
    assert client.get("/api/status").status_code == 401
    assert client.get("/auth/status").status_code == 401

    # Protected WebSockets close with code 1008
    for ws_path in ("/ws/options", "/ws/stocks"):
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(ws_path):
                pass
        assert exc_info.value.code == 1008


def test_login_success_failure_and_rate_limit(raw_client):
    client, _ = raw_client

    # 5 failed attempts -> 401, 6th -> 429 locked
    for _ in range(5):
        r = client.post(
            "/login",
            data={"username": TEST_ADMIN_USER, "password": "wrong-password"},
            follow_redirects=False,
        )
        assert r.status_code == 401

    locked = client.post(
        "/login",
        data={"username": TEST_ADMIN_USER, "password": TEST_ADMIN_PASS},
        follow_redirects=False,
    )
    assert locked.status_code == 429
    assert "Too many failed login attempts" in locked.text

    # After limiter clears, valid login succeeds & sets HttpOnly SameSite=Strict cookie
    login_limiter.clear_all()
    ok = client.post(
        "/login",
        data={"username": TEST_ADMIN_USER, "password": TEST_ADMIN_PASS},
        follow_redirects=False,
    )
    assert ok.status_code == 302
    assert ok.headers["location"] == "/stocks"
    set_cookie = ok.headers.get("set-cookie", "").lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie

    # / redirects to /stocks and /trades is 404 when LEGACY_PAGES_ENABLED=false
    root = client.get("/", follow_redirects=False)
    assert root.status_code == 302
    assert root.headers["location"] == "/stocks"
    assert client.get("/trades").status_code == 404


def test_csrf_protection_rejects_missing_token(raw_client):
    client, _ = raw_client
    csrf = authenticate_client(client)

    # Remove CSRF header -> 403
    client.headers.pop("X-CSRF-Token", None)
    r = client.post("/api/stocks/visible", json={"symbols": ["RELIANCE"]})
    assert r.status_code == 403

    # Restore CSRF header -> 200
    client.headers["X-CSRF-Token"] = csrf
    r_ok = client.post("/api/stocks/visible", json={"symbols": ["RELIANCE"]})
    assert r_ok.status_code == 200


def test_analytics_token_encrypted_and_selection_order(raw_client):
    client, SessionLocal = raw_client
    authenticate_client(client)

    secret_token = "super-secret-analytics-token-9876"
    save_resp = client.post("/api/settings/analytics-token", json={"token": secret_token})
    assert save_resp.status_code == 200
    body = save_resp.json()
    assert body["masked"] == "••••9876"
    assert secret_token not in save_resp.text

    # Verify DB stores ciphertext, not plaintext
    db = SessionLocal()
    try:
        row = db.get(AppSetting, ANALYTICS_TOKEN_KEY)
        assert row is not None and row.value is not None
        assert secret_token not in row.value

        # Analytics token takes priority over daily OAuth token
        save_access_token(db, "daily-oauth-token-1111")
        active = get_active_token(db)
        assert active["mode"] == "analytics"
        assert active["token"] == secret_token

        # Clear analytics token -> falls back to daily token with 03:30 IST expiry
        client.delete("/api/settings/analytics-token")
        db.expire_all()
        active_daily = get_active_token(db)
        assert active_daily["mode"] == "daily"
        assert active_daily["token"] == "daily-oauth-token-1111"
        assert "03:30 IST" in active_daily["expires_at_ist"]

        # Past 03:30 IST next day -> expired
        future_ist = datetime(2099, 1, 2, 4, 0, tzinfo=IST)
        expired = get_active_token(db, now_ist=future_ist)
        assert expired["mode"] == "expired"
        assert expired["token"] is None
        assert expired["needs_relogin"] is True
    finally:
        db.close()

    # Settings page never leaks full token; docs remain 404 even when authenticated
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 404
    settings_html = client.get("/settings").text
    assert secret_token not in settings_html


def test_connection_capability_mapping(raw_client, monkeypatch):
    client, SessionLocal = raw_client
    authenticate_client(client)

    db = SessionLocal()
    try:
        save_analytics_token(db, "tok-cap-1234")
    finally:
        db.close()

    async def fake_capabilities(token: str):
        return {
            "ok": True,
            "ltp": {"allowed": True, "error": None},
            "option_chain": {"allowed": True, "error": None},
            "margin": {"allowed": False, "error": "HTTP 403: forbidden"},
            "allowed_list": ["ltp", "option_chain"],
        }

    monkeypatch.setattr(main_module, "probe_token_capabilities", fake_capabilities)
    resp = client.post("/api/settings/test-connection")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["mode"] == "analytics"
    assert data["allowed_list"] == ["ltp", "option_chain"]
    assert data["margin"]["allowed"] is False


def test_invalid_bcrypt_hash_logs_warning_and_returns_401(raw_client, monkeypatch, caplog):
    import bcrypt
    from app.security import normalize_password_hash, verify_admin_credentials_with_reason

    real_hash = bcrypt.hashpw(b"pw", bcrypt.gensalt()).decode("utf-8")
    assert normalize_password_hash(f"  'ADMIN_PASSWORD_HASH={real_hash}'  ") == real_hash
    assert normalize_password_hash(f"extra-junk {real_hash}") == real_hash

    ok, reason = verify_admin_credentials_with_reason("admin", "pw", "admin", "not-a-bcrypt-hash")
    assert ok is False
    assert reason == "invalid hash format"
    assert "ADMIN_PASSWORD_HASH invalid: len=17 prefix='not-' has_space=False has_equals=False" in caplog.text
    assert "not-a-bcrypt-hash" not in caplog.text

    ok2, reason2 = verify_admin_credentials_with_reason("admin", "pw", "admin", "$2b$12$broken")
    assert ok2 is False
    assert reason2 == "invalid hash format"

    client, _ = raw_client
    monkeypatch.setattr(
        main_module,
        "settings",
        type(main_module.settings)(
            **{**main_module.settings.__dict__, "admin_password_hash": "plain-or-broken"}
        ),
    )
    for _ in range(6):
        resp = client.post(
            "/login",
            data={"username": TEST_ADMIN_USER, "password": TEST_ADMIN_PASS},
            follow_redirects=False,
        )
        assert resp.status_code == 401
        assert "Hash must be 60 characters starting with $2b$ (found 15 characters)" in resp.text

    # Startup lifespan logs clear WARNING when ADMIN_PASSWORD_HASH is invalid
    caplog.clear()
    with TestClient(app):
        pass
    assert "Startup auth check: Hash must be 60 characters starting with $2b$" in caplog.text


def test_secure_cookie_uses_scheme_and_trust_proxy(raw_client, monkeypatch):
    client, _ = raw_client

    # Plain HTTP (even with X-Forwarded-Proto when TRUST_PROXY=false) -> no Secure flag
    resp_http = client.post(
        "/login",
        data={"username": TEST_ADMIN_USER, "password": TEST_ADMIN_PASS},
        headers={"X-Forwarded-Proto": "https", "Host": "192.168.1.50:8005"},
        follow_redirects=False,
    )
    assert resp_http.status_code == 302
    assert "secure" not in resp_http.headers.get("set-cookie", "").lower()

    # With TRUST_PROXY=true and X-Forwarded-Proto=https -> Secure flag IS set
    monkeypatch.setattr(
        main_module,
        "settings",
        type(main_module.settings)(**{**main_module.settings.__dict__, "trust_proxy": True}),
    )
    resp_https = client.post(
        "/login",
        data={"username": TEST_ADMIN_USER, "password": TEST_ADMIN_PASS},
        headers={"X-Forwarded-Proto": "https", "Host": "app.onrender.com"},
        follow_redirects=False,
    )
    assert resp_https.status_code == 302
    assert "secure" in resp_https.headers.get("set-cookie", "").lower()

    # /auth/login without admin session redirects 302 to /login (not 401 JSON)
    auth_redirect = client.get("/auth/login", follow_redirects=False)
    assert auth_redirect.status_code == 302
    assert auth_redirect.headers["location"] == "/login"


def test_analytics_token_401_falls_back_and_surfaces_invalid(raw_client, monkeypatch):
    from app.upstox import get_active_token, mark_analytics_token_invalid, save_access_token, save_analytics_token

    main_module.stock_poller.last_warning = None
    client, _ = raw_client
    authenticate_client(client)
    db = main_module._open_db_session()
    try:
        save_analytics_token(db, "bad-analytics-tok")
        save_access_token(db, "good-daily-tok")
        mark_analytics_token_invalid(db, True)
        active = get_active_token(db)
        assert active["token"] == "good-daily-tok"
        assert active["analytics_invalid"] is True
    finally:
        main_module._close_db_session(db)

    res = client.get("/api/stocks/options").json()
    assert res["analytics_invalid"] is True
    assert "Analytics token invalid" in (res.get("warning") or "")

    # Replacing with a NEW analytics token must NOT inherit the old token's invalid mark
    db2 = main_module._open_db_session()
    try:
        from app import upstox as upstox_mod
        from app.upstox import clear_analytics_token

        clear_analytics_token(db2)
        mark_analytics_token_invalid(db2, True, token="bad-analytics-tok")
        monkeypatch.setattr(
            upstox_mod,
            "settings",
            type(upstox_mod.settings)(
                **{**upstox_mod.settings.__dict__, "upstox_analytics_token": "brand-new-analytics-tok"}
            ),
        )
        active_new = get_active_token(db2)
        assert active_new["token"] == "brand-new-analytics-tok"
        assert active_new["mode"] == "analytics"
        assert active_new["analytics_invalid"] is False
    finally:
        main_module._close_db_session(db2)


def test_render_proxy_warning_and_analytics_401_flow(raw_client, monkeypatch, caplog):
    import asyncio
    from app import upstox as upstox_mod
    from app.instruments import StockContract, StockUniverse, StockUniverseEntry
    from app.upstox import UpstoxError

    # 1) RENDER=true + TRUST_PROXY=false logs startup warning
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setattr(
        main_module,
        "settings",
        type(main_module.settings)(**{**main_module.settings.__dict__, "trust_proxy": False}),
    )
    caplog.clear()
    with TestClient(app):
        pass
    assert "TRUST_PROXY is false behind a proxy" in caplog.text

    # 2) Analytics token returning 401 in poll_stocks_once surfaces "Analytics token invalid" on /stocks API
    client, _ = raw_client
    authenticate_client(client)
    main_module.stock_poller.last_warning = None
    main_module.stock_poller.universe = StockUniverse(
        stocks={
            "TCS": StockUniverseEntry(
                symbol="TCS",
                eq_instrument_key="NSE_EQ|INE467B01029",
                lot_size=175,
                contracts_by_expiry={"2026-12-31": [StockContract("TCS", "2026-12-31", 4000.0, "CE", "NSE_FO|1", 175)]},
                strikes_by_expiry={"2026-12-31": [4000.0]},
            )
        },
        expiries=["2026-12-31"],
        nearest_expiry="2026-12-31",
    )
    main_module.stock_poller.visible_symbols = {"TCS"}
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)
    monkeypatch.setattr(
        upstox_mod,
        "settings",
        type(upstox_mod.settings)(
            **{**upstox_mod.settings.__dict__, "upstox_analytics_token": "analytics-401-tok"}
        ),
    )

    async def fail_401(token: str, keys: list[str]):
        raise UpstoxError("Unauthorized", status_code=401, needs_relogin=True)

    monkeypatch.setattr(main_module, "fetch_ltp_batch", fail_401)
    db = main_module._open_db_session()
    try:
        asyncio.run(main_module.poll_stocks_once(db))
    finally:
        main_module._close_db_session(db)

    res = client.get("/api/stocks/options").json()
    assert res["analytics_invalid"] is True
    assert "Analytics token invalid" in (res.get("warning") or "")
