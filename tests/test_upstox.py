"""Tests for Phase 5: Upstox OAuth, option chain parsing, error handling, and WebSocket."""

from __future__ import annotations
from urllib.parse import parse_qs, urlsplit

import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketDisconnect

from app import main as main_module
from app.database import Base, get_db
from app.main import app, login_limiter, poll_upstox_once, poller
from app.upstox import UpstoxError, parse_upstox_option_chain, reset_upstox_call_stats
from helpers import authenticate_client, complete_upstox_oauth


@pytest.fixture()
def client():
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
        authenticate_client(test_client)
        yield test_client
    app.dependency_overrides.clear()


def test_parse_upstox_option_chain_with_missing_values():
    sample_payload = {
        "data": [
            {
                "expiry": "2026-12-10",
                "strike_price": 25800,
                "underlying_spot_price": 25810.5,
                "call_options": {"market_data": {"ltp": 127.0, "oi": 150000}},
                "put_options": {"market_data": {"ltp": None, "oi": None}},
            }
        ]
    }
    items, spot, expiry = parse_upstox_option_chain(sample_payload)
    assert spot == 25810.5
    assert expiry == "2026-12-10"
    assert len(items) == 2
    assert items[0].option_type == "CE"
    assert items[0].ltp == 127.0
    assert items[1].option_type == "PE"
    assert items[1].ltp is None


def test_auth_callback_and_status(client: TestClient, monkeypatch):
    async def fake_exchange(code: str):
        assert code == "test-code"
        return "daily-token-123"

    monkeypatch.setattr(main_module, "exchange_code_for_token", fake_exchange)

    # Missing/invalid state is rejected and redirects to /stocks?auth_error=...
    bad = client.get("/auth/callback?code=test-code", follow_redirects=False)
    assert bad.status_code == 307
    assert bad.headers["location"].startswith("/stocks?auth_error=")

    resp = complete_upstox_oauth(client, code="test-code")
    assert resp.status_code == 307
    assert resp.headers["location"] == "/stocks?auth=ok"

    status = client.get("/auth/status").json()
    assert status["connected"] is True
    assert status["needs_relogin"] is False


def test_trades_redirect_uri_handles_oauth_code(client: TestClient, monkeypatch):
    async def fake_exchange(code: str):
        assert code == "trades-code"
        return "daily-token-456"

    monkeypatch.setattr(main_module, "exchange_code_for_token", fake_exchange)

    # A code without the signed state from /auth/login is refused
    client.get("/trades?code=trades-code")
    assert client.get("/auth/status").json()["connected"] is False

    login = client.get("/auth/login", follow_redirects=False)
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    hop = client.get(f"/trades?code=trades-code&state={state}", follow_redirects=False)
    assert hop.headers["location"].startswith("/auth/callback?")
    resp = client.get(hop.headers["location"], follow_redirects=False)
    assert resp.status_code == 307
    assert resp.headers["location"] == "/stocks?auth=ok"
    assert client.get("/auth/status").json()["connected"] is True


def test_upstox_fetch_success_and_error_handling(client: TestClient, monkeypatch):
    # First seed token via callback
    async def fake_exchange(code: str):
        return "daily-token-123"

    monkeypatch.setattr(main_module, "exchange_code_for_token", fake_exchange)
    complete_upstox_oauth(client, code="abc")

    # 1) Successful fetch
    async def fake_fetch(access_token: str, expiry_date=None):
        assert access_token == "daily-token-123"
        items, spot, exp = parse_upstox_option_chain(
            {
                "data": [
                    {
                        "expiry": "2026-12-10",
                        "strike_price": 25800,
                        "underlying_spot_price": 25810,
                        "call_options": {"market_data": {"ltp": 127.0, "oi": 1000}},
                        "put_options": {"market_data": {"ltp": 68.3, "oi": 2000}},
                    }
                ]
            }
        )
        return items, spot, exp

    monkeypatch.setattr(main_module, "fetch_option_chain", fake_fetch)
    resp = client.post("/api/upstox/fetch")
    assert resp.status_code == 200
    assert resp.json()["saved"] == 2

    # 2) Rate limit (429) -> keeps token, returns clear message
    async def fake_rate_limit(access_token: str, expiry_date=None):
        raise UpstoxError("Rate limit", status_code=429, rate_limited=True)

    monkeypatch.setattr(main_module, "fetch_option_chain", fake_rate_limit)
    rl_resp = client.post("/api/upstox/fetch")
    assert rl_resp.status_code == 429
    assert rl_resp.json()["detail"]["rate_limited"] is True
    assert client.get("/auth/status").json()["connected"] is True

    # 3) Token expired (401) -> clears token and flags needs_relogin
    async def fake_expired(access_token: str, expiry_date=None):
        raise UpstoxError("Expired", status_code=401, needs_relogin=True)

    monkeypatch.setattr(main_module, "fetch_option_chain", fake_expired)
    exp_resp = client.post("/api/upstox/fetch")
    assert exp_resp.status_code == 401
    assert exp_resp.json()["detail"]["needs_relogin"] is True
    assert client.get("/auth/status").json()["connected"] is False


def test_websocket_streams_saved_options(client: TestClient):
    client.post(
        "/api/options/manual",
        json={
            "expiry": "2026-12-10",
            "strike": 25800,
            "option_type": "CE",
            "ltp": 127.0,
            "nifty_spot": 25810.0,
        },
    )

    with client.websocket_connect("/ws/options?interval=1") as ws:
        msg = ws.receive_json()
        assert msg["selected_expiry"] == "2026-12-10"
        assert len(msg["rows"]) == 1
        assert msg["rows"][0]["break_even"] == 25927.0
        assert "market_label" in msg
        assert "poll_seconds" in msg
        assert "last_fetch_time" in msg


def test_websocket_interval_validation(client: TestClient):
    with client.websocket_connect("/ws/options?interval=1") as ws:
        assert "rows" in ws.receive_json()

    for bad_interval in (0, 61):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(f"/ws/options?interval={bad_interval}"):
                pass


def test_two_ws_clients_cause_only_one_upstox_fetch_per_poll_cycle(client: TestClient, monkeypatch):
    reset_upstox_call_stats()
    poller.last_fetch_time = None
    poller.last_warning = None
    poller.needs_relogin = False
    poller.backoff_seconds = 5.0

    async def fake_exchange(code: str):
        return "daily-token-123"

    monkeypatch.setattr(main_module, "exchange_code_for_token", fake_exchange)
    complete_upstox_oauth(client, code="abc")
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)

    fetch_calls = 0

    async def fake_fetch(access_token: str, expiry_date=None):
        nonlocal fetch_calls
        fetch_calls += 1
        items, spot, exp = parse_upstox_option_chain(
            {
                "data": [
                    {
                        "expiry": "2026-12-10",
                        "strike_price": 25800,
                        "underlying_spot_price": 25810,
                        "call_options": {"market_data": {"ltp": 127.0, "oi": 1000}},
                        "put_options": {"market_data": {"ltp": 68.3, "oi": 2000}},
                    }
                ]
            }
        )
        return items, spot, exp

    monkeypatch.setattr(main_module, "fetch_option_chain", fake_fetch)

    # The background poller starts fetching once a client connects
    with client.websocket_connect("/ws/options?interval=1") as ws1:
        with client.websocket_connect("/ws/options?interval=1") as ws2:
            for ws in (ws1, ws2):
                msg = ws.receive_json()
                for _ in range(3):
                    if msg["rows"]:
                        break
                    msg = ws.receive_json()
                assert len(msg["rows"]) == 2
                assert msg["last_fetch_time"] is not None

    assert fetch_calls == 1
    status = client.get("/api/status").json()
    assert status["calls_last_60s"] == 1
    assert status["calls_last_30m"] == 1


def test_poller_429_backoff_and_401_relogin(client: TestClient, monkeypatch):
    monkeypatch.setattr(
        main_module,
        "settings",
        type(main_module.settings)(**{**main_module.settings.__dict__, "poll_seconds": 1.0}),
    )
    poller.backoff_seconds = 1.0
    poller.needs_relogin = False
    poller.last_warning = None

    async def fake_exchange(code: str):
        return "daily-token-123"

    monkeypatch.setattr(main_module, "exchange_code_for_token", fake_exchange)
    complete_upstox_oauth(client, code="abc")
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)

    async def fake_rate_limit(access_token: str, expiry_date=None):
        raise UpstoxError("Rate limit", status_code=429, rate_limited=True)

    monkeypatch.setattr(main_module, "fetch_option_chain", fake_rate_limit)
    db = main_module._open_db_session()
    try:
        asyncio.run(poll_upstox_once(db))
        assert poller.backoff_seconds == 2.0
        asyncio.run(poll_upstox_once(db))
        assert poller.backoff_seconds == 4.0
        asyncio.run(poll_upstox_once(db))
        assert poller.backoff_seconds == 8.0
        asyncio.run(poll_upstox_once(db))
        assert poller.backoff_seconds == 10.0  # capped at 10s
    finally:
        main_module._close_db_session(db)

    async def fake_expired(access_token: str, expiry_date=None):
        raise UpstoxError("Expired", status_code=401, needs_relogin=True)

    monkeypatch.setattr(main_module, "fetch_option_chain", fake_expired)
    db = main_module._open_db_session()
    try:
        asyncio.run(poll_upstox_once(db))
    finally:
        main_module._close_db_session(db)

    assert poller.needs_relogin is True
    assert client.get("/auth/status").json()["connected"] is False


def test_relogin_flags_reset_on_oauth_and_analytics_save(client: TestClient, monkeypatch):
    main_module.poller.needs_relogin = True
    main_module.stock_poller.needs_relogin = True
    main_module.stock_poller.poller_reason = "token expired"

    async def fake_exchange(code: str):
        return "fresh-daily-tok"

    # Keep the background loop from overwriting the poller state under test
    async def idle_tick(db, now, next_nifty_at, next_stocks_at):
        return next_nifty_at, next_stocks_at

    monkeypatch.setattr(main_module, "_run_poller_tick", idle_tick)
    monkeypatch.setattr(main_module, "exchange_code_for_token", fake_exchange)
    complete_upstox_oauth(client, code="ok")
    assert main_module.poller.needs_relogin is False
    assert main_module.stock_poller.needs_relogin is False
    assert main_module.stock_poller.poller_reason is None

    # Also verify saving a new analytics token resets both relogin flags
    main_module.poller.needs_relogin = True
    main_module.stock_poller.needs_relogin = True
    resp = client.post("/api/settings/analytics-token", json={"token": "new-analytics-tok"})
    assert resp.status_code == 200
    assert main_module.poller.needs_relogin is False
    assert main_module.stock_poller.needs_relogin is False


def test_background_pollers_have_independent_backoff_timing(client: TestClient, monkeypatch):
    from app.config import Settings

    default_cfg = Settings()
    assert default_cfg.poll_seconds == 5.0
    assert default_cfg.hot_poll_seconds == 10.0
    assert default_cfg.warm_sweep_seconds == 60.0
    assert default_cfg.hot_max_stocks == 10
    assert default_cfg.max_calls_per_30min == 1900

    calls = {"nifty": 0, "stocks": 0}

    async def fake_nifty(db):
        calls["nifty"] += 1

    async def fake_stocks(db):
        calls["stocks"] += 1

    monkeypatch.setattr(main_module, "poll_upstox_once", fake_nifty)
    monkeypatch.setattr(main_module, "poll_stocks_once", fake_stocks)
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)

    poller.backoff_seconds = 10.0
    main_module.stock_poller.backoff_seconds = 1.0

    db = main_module._open_db_session()
    try:
        # With NO WebSocket clients connected, neither poller runs
        main_module.active_ws_clients.clear()
        asyncio.run(main_module._run_poller_tick(db, 100.0, 0.0, 0.0))
        assert calls == {"nifty": 0, "stocks": 0}
        assert main_module.stock_poller.poller_reason == "no active clients"

        # With a WebSocket client connected, independent backoff timing applies
        main_module.active_ws_clients.add(999)
        n1, s1 = asyncio.run(main_module._run_poller_tick(db, 100.0, 0.0, 0.0))
        assert calls == {"nifty": 1, "stocks": 1}
        assert n1 == pytest.approx(110.0)
        assert s1 == pytest.approx(101.0)

        # At t=101.0: stocks runs again, nifty stays backed off until t=110.0
        n2, s2 = asyncio.run(main_module._run_poller_tick(db, 101.0, n1, s1))
        assert calls == {"nifty": 1, "stocks": 2}
        assert n2 == pytest.approx(110.0)
        assert s2 == pytest.approx(102.0)
    finally:
        main_module.active_ws_clients.clear()
        main_module._close_db_session(db)
