"""Tests for SELL mode on / and /stocks: margin batching, caching, 429, paging, and Playwright."""

from __future__ import annotations

from datetime import datetime as _dt, timedelta as _td
from zoneinfo import ZoneInfo as _ZI
_TODAY_IST = _dt.now(_ZI("Asia/Kolkata")).date()
FUTURE_EXP = (_TODAY_IST + _td(days=20)).isoformat()
FUTURE_EXP_2 = (_TODAY_IST + _td(days=48)).isoformat()
PAST_TD = (_TODAY_IST - _td(days=1) if _TODAY_IST.weekday() not in (0, 6) else _TODAY_IST - _td(days=3)).isoformat()

import asyncio
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main as main_module
from app import upstox as upstox_module
from app.database import Base, get_db
from app.main import app, login_limiter, stock_poller
from app.upstox import fetch_sell_margins, reset_margin_cache, reset_upstox_call_stats
from helpers import TEST_ADMIN_PASS, TEST_ADMIN_USER, authenticate_client, complete_upstox_oauth


@pytest.fixture()
def client():
    login_limiter.clear_all()
    reset_margin_cache()
    reset_upstox_call_stats()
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


def test_fetch_sell_margins_batching_cache_and_429():
    reset_margin_cache()
    reset_upstox_call_stats()

    calls = 0

    class MockTransport(httpx.AsyncBaseTransport):
        def __init__(self, status_code: int = 200):
            self.status_code = status_code

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if self.status_code == 429:
                return httpx.Response(429, json={"status": "error"})
            import json
            body = json.loads(request.content.decode("utf-8"))
            instruments = body["instruments"]
            assert len(instruments) <= 20
            margins = [{"total_margin": 120000.0 + i} for i, _ in enumerate(instruments)]
            return httpx.Response(200, json={"status": "success", "data": {"margins": margins}})

    items = [(f"NSE_FO|KEY_{i}", 65) for i in range(25)]

    async def run_ok():
        async with httpx.AsyncClient(transport=MockTransport(200)) as http:
            first = await fetch_sell_margins("tok", items, client=http)
            second = await fetch_sell_margins("tok", items, client=http)
            return first, second

    first, second = asyncio.run(run_ok())
    assert len(first) == 25
    assert first["NSE_FO|KEY_0"] == 120000.0
    assert calls == 2  # 25 items split into 20 + 5
    assert second == first  # served from 60s cache, no extra HTTP calls

    # 429 triggers backoff and returns None without raising
    reset_margin_cache()

    async def run_429():
        async with httpx.AsyncClient(transport=MockTransport(429)) as http:
            return await fetch_sell_margins("tok", [("NSE_FO|KEY_X", 65)], client=http)

    res_429 = asyncio.run(run_429())
    assert res_429["NSE_FO|KEY_X"] is None
    assert upstox_module._MARGIN_BACKOFF_SECONDS >= 2.0


def test_sell_mode_on_demand_paging_and_scenarios(client: TestClient, monkeypatch):
    async def fake_exchange(code: str):
        return "tok-123"

    monkeypatch.setattr(main_module, "exchange_code_for_token", fake_exchange)
    complete_upstox_oauth(client, code="abc")
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)

    # Seed 4 stock rows with instrument_key
    client.post(
        "/api/stocks/manual",
        json=[
            {"symbol": "RELIANCE", "expiry": FUTURE_EXP, "strike": 1500, "option_type": "CE", "ltp": 45.0, "spot_price": 1280.0, "lot_size": 500, "instrument_key": "NSE_FO|REL_1500"},
            {"symbol": "RELIANCE", "expiry": FUTURE_EXP, "strike": 1550, "option_type": "CE", "ltp": 35.0, "spot_price": 1280.0, "lot_size": 500, "instrument_key": "NSE_FO|REL_1550"},
            {"symbol": "TCS", "expiry": FUTURE_EXP, "strike": 4600, "option_type": "CE", "ltp": 80.0, "spot_price": 4000.0, "lot_size": 175, "instrument_key": "NSE_FO|TCS_4600"},
            {"symbol": "INFY", "expiry": FUTURE_EXP, "strike": 2100, "option_type": "CE", "ltp": 30.0, "spot_price": 1800.0, "lot_size": 400, "instrument_key": "NSE_FO|INFY_2100"},
        ],
    )

    fetched_batches: list[list[tuple[str, int]]] = []

    async def fake_fetch_sell_margins(token: str, items: list[tuple[str, int]]):
        fetched_batches.append(items)
        return {k: 150000.0 for k, _ in items}

    monkeypatch.setattr(main_module, "fetch_sell_margins", fake_fetch_sell_margins)

    # Request page_size=2 -> all 4 BE-qualified candidates have margin fetched before paging to 2 rows
    resp = client.get(
        "/api/stocks/options",
        params={"side": "SELL", "sell_scenario": "flat", "classification": "ALL", "page": 1, "page_size": 2},
    ).json()
    assert len(resp["rows"]) == 2
    assert len(fetched_batches) == 1
    assert len(fetched_batches[0]) == 4
    assert resp["sell_scenario"] == "flat"
    assert resp["rows"][0]["margin"] == 150000.0
    assert resp["rows"][0]["margin_source"] == "upstox"
    # Stays flat: target_used == spot_price, OTM CE keeps full premium
    assert resp["rows"][0]["target_used"] == resp["rows"][0]["spot_price"]
    assert resp["rows"][0]["roi_pct"] > 0

    # If margin fails (returns None), classification is NO DATA "margin pending", never REJECTED
    async def fake_none_margins(token: str, items: list[tuple[str, int]]):
        return {k: None for k, _ in items}

    monkeypatch.setattr(main_module, "fetch_sell_margins", fake_none_margins)
    reset_margin_cache()  # margins are reused for a while, so clear them first
    none_resp = client.get(
        "/api/stocks/options",
        params={"side": "SELL", "classification": "ALL", "page": 1, "page_size": 2},
    ).json()
    assert all(r["classification"] == "NO DATA" for r in none_resp["rows"])
    assert all(r["no_data_reason"] == "margin pending" for r in none_resp["rows"])


def test_sell_mode_over_50_candidates_ce_and_pe_batches_and_unavailable_reasons(client: TestClient, monkeypatch):
    # Seed 30 CE + 30 PE with BE % >= 10 (11%), plus 10 rows with BE % < 10 (2%)
    rows_payload = []
    for i in range(30):
        rows_payload.append({
            "symbol": f"STKCE{i:02d}",
            "expiry": FUTURE_EXP,
            "strike": 1090,
            "option_type": "CE",
            "ltp": 20.0,
            "spot_price": 1000.0,
            "lot_size": 500,
            "instrument_key": f"NSE_FO|CE_{i:02d}",
        })
        rows_payload.append({
            "symbol": f"STKPE{i:02d}",
            "expiry": FUTURE_EXP,
            "strike": 910,
            "option_type": "PE",
            "ltp": 20.0,
            "spot_price": 1000.0,
            "lot_size": 500,
            "instrument_key": f"NSE_FO|PE_{i:02d}",
        })
    for i in range(10):
        rows_payload.append({
            "symbol": f"LOWBE{i:02d}",
            "expiry": FUTURE_EXP,
            "strike": 1000,
            "option_type": "CE",
            "ltp": 20.0,
            "spot_price": 1000.0,
            "lot_size": 500,
            "instrument_key": f"NSE_FO|LOW_{i:02d}",
        })
    client.post("/api/stocks/manual", json=rows_payload)

    # 1) Upstox not connected during open market -> margin_reason="Upstox not connected", never guessed
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)
    no_tok = client.get(
        "/api/stocks/options",
        params={"side": "SELL", "be_min": 10, "roi_min": 6, "classification": "QUALIFIED"},
    ).json()
    assert no_tok["total_rows"] == 0
    assert no_tok["margin_reason"] == "Upstox not connected"

    # 2) Market closed -> margin_reason="Market closed", never guessed
    monkeypatch.setattr(main_module, "is_market_open", lambda: False)
    closed_res = client.get(
        "/api/stocks/options",
        params={"side": "SELL", "be_min": 10, "roi_min": 6, "classification": "QUALIFIED"},
    ).json()
    assert closed_res["total_rows"] == 0
    assert closed_res["margin_reason"] == "Market closed"

    # 3) Connected + Market open -> fetches all 60 BE-qualified candidates in batches of 20 (20+20+20)
    async def fake_exchange(code: str):
        return "tok-60"

    monkeypatch.setattr(main_module, "exchange_code_for_token", fake_exchange)
    complete_upstox_oauth(client, code="abc")
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)

    batch_sizes: list[int] = []
    requested_keys: list[str] = []

    async def fake_margins(token: str, items: list[tuple[str, int]]):
        assert len(items) <= 20
        batch_sizes.append(len(items))
        for k, _ in items:
            requested_keys.append(k)
        return {k: 150000.0 for k, _ in items}

    monkeypatch.setattr(main_module, "fetch_sell_margins", fake_margins)
    res = client.get(
        "/api/stocks/options",
        params={"side": "SELL", "be_min": 10, "roi_min": 6, "sell_scenario": "flat", "classification": "QUALIFIED", "page": 1, "page_size": 25},
    ).json()
    assert batch_sizes == [20, 20, 20]
    assert len(requested_keys) == 60
    assert not any(k.startswith("NSE_FO|LOW_") for k in requested_keys)
    assert res["margin_fetching"] is False
    assert res["margin_fetched"] == 60
    assert res["margin_total"] == 60
    assert res["total_rows"] == 60
    assert len(res["rows"]) == 25
    assert all(r["classification"] == "QUALIFIED" and r["margin"] == 150000.0 for r in res["rows"])


def test_sell_charges_use_premium_and_roi_uses_margin(client: TestClient, monkeypatch):
    async def fake_exchange(code: str):
        return "tok-sell-chg"

    monkeypatch.setattr(main_module, "exchange_code_for_token", fake_exchange)
    complete_upstox_oauth(client, code="abc")
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)

    client.post(
        "/api/stocks/manual",
        json={
            "symbol": "RELIANCE",
            "expiry": FUTURE_EXP,
            "strike": 1500,
            "option_type": "CE",
            "ltp": 40.0,
            "spot_price": 1300.0,
            "lot_size": 500,
            "instrument_key": "NSE_FO|111",
        },
    )

    async def fake_margins(token: str, items: list[tuple[str, int]]):
        return {"NSE_FO|111": 100000.0}

    monkeypatch.setattr(main_module, "fetch_sell_margins", fake_margins)
    res = client.get(
        "/api/stocks/options",
        params={"symbol": "RELIANCE", "side": "SELL", "sell_scenario": "flat", "include_charges": "true", "classification": "ALL"},
    ).json()
    row = res["rows"][0]
    from app.calc import estimate_roundtrip_charges
    assert row["margin"] == 100000.0
    assert row["est_charges"] == estimate_roundtrip_charges(20000.0, 0.0, side="SELL")
    assert row["profit_at_target"] == 20000.0
    assert row["net_profit"] == round(20000.0 - row["est_charges"], 2)
    assert row["net_roi_pct"] == pytest.approx(round(row["net_profit"] / 100000.0 * 100.0, 2), abs=0.01)


def test_playwright_sell_mode_smoke(monkeypatch):
    from playwright.sync_api import sync_playwright
    from app.instruments import StockUniverse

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
    stock_poller.universe = StockUniverse()
    stock_poller.active_expiry = None

    # Seed token + open market + mocked margin fetcher
    async def fake_exchange(code: str):
        return "tok-pw"

    monkeypatch.setattr(main_module, "exchange_code_for_token", fake_exchange)
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)

    async def fake_margins(token: str, items: list[tuple[str, int]]):
        return {k: 125000.0 for k, _ in items}

    async def fake_option_chain(access_token: str, expiry_date=None):
        return [], 25800.0, FUTURE_EXP

    monkeypatch.setattr(main_module, "fetch_sell_margins", fake_margins)
    monkeypatch.setattr(main_module, "fetch_option_chain", fake_option_chain)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        for _ in range(30):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)

        with TestClient(app) as c:
            authenticate_client(c)
            auth_resp = complete_upstox_oauth(c, code="pw")
            assert auth_resp.headers["location"] == "/stocks?auth=ok"
            assert c.get("/auth/status").json()["connected"] is True
            c.post(
                "/api/stocks/manual",
                json={
                    "symbol": "RELIANCE",
                    "expiry": FUTURE_EXP,
                    "strike": 1500,
                    "option_type": "CE",
                    "ltp": 45.0,
                    "spot_price": 1280.0,
                    "lot_size": 500,
                    "instrument_key": "NSE_FO|REL_1500",
                },
            )

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            console_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(f"http://127.0.0.1:{port}/login", wait_until="networkidle")
            page.fill("input[name='username']", TEST_ADMIN_USER)
            page.fill("input[name='password']", TEST_ADMIN_PASS)
            page.click("button[type='submit']")
            page.wait_for_url(f"http://127.0.0.1:{port}/stocks")
            page.evaluate("document.getElementById('stock-show-all-btn').click()")
            page.wait_for_function(
                "document.getElementById('stock-tbody').textContent.includes('RELIANCE')"
            )
            page.click("#stock-side-toggle button[data-side='SELL']")
            page.wait_for_function(
                "document.getElementById('stock-th-margin').textContent.includes('Margin (blocked)')"
            )
            try:
                page.wait_for_function(
                    "document.getElementById('stock-tbody').textContent.includes('1,25,000.00')",
                    timeout=5000,
                )
            except Exception as exc:
                raise AssertionError(
                    f"tbody was: {page.locator('#stock-tbody').text_content()!r}"
                ) from exc
            assert "ROI % (on margin)" in page.locator("#stock-th-roi").text_content()

            browser.close()
            assert page_errors == []
            assert console_errors == []
    finally:
        server.should_exit = True
        thread.join(timeout=3)
        app.dependency_overrides.clear()
