"""API and SQLite model tests for Phase 2."""

from __future__ import annotations

from datetime import datetime as _dt, timedelta as _td
from zoneinfo import ZoneInfo as _ZI
_TODAY_IST = _dt.now(_ZI("Asia/Kolkata")).date()
FUTURE_EXP = (_TODAY_IST + _td(days=20)).isoformat()
FUTURE_EXP_2 = (_TODAY_IST + _td(days=48)).isoformat()
PAST_TD = (_TODAY_IST - _td(days=1) if _TODAY_IST.weekday() not in (0, 6) else _TODAY_IST - _td(days=3)).isoformat()

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main as main_module
from app.config import Settings
from app.database import Base, get_db
from app.main import app, login_limiter, stock_poller
from app.market_hours import is_market_open, market_status_label
from helpers import authenticate_client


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


def test_health_endpoint(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "db": "ok"}


def test_manual_entry_and_computed_options(client: TestClient):
    payload = [
        {
            "expiry": "2026-12-10",
            "strike": 25800,
            "option_type": "CE",
            "ltp": 127.0,
            "oi": 150000,
            "nifty_spot": 25810.0,
        },
        {
            "expiry": "2026-12-10",
            "strike": 25800,
            "option_type": "PE",
            "ltp": 68.30,
            "oi": 120000,
            "nifty_spot": 25810.0,
        },
        {
            "expiry": "2026-12-10",
            "strike": 25900,
            "option_type": "CE",
            "ltp": 75.0,
            "oi": 200000,
            "nifty_spot": 25810.0,
        },
    ]
    post_resp = client.post("/api/options/manual", json=payload)
    assert post_resp.status_code == 200
    assert post_resp.json()["saved"] == 3

    get_resp = client.get("/api/options", params={"expiry": "2026-12-10", "target_nifty": 26100})
    assert get_resp.status_code == 200
    body = get_resp.json()
    assert body["atm_strike"] == 25800.0
    assert body["expiries"] == ["2026-12-10"]
    assert len(body["rows"]) == 3

    ce_25800 = next(r for r in body["rows"] if r["strike"] == 25800 and r["option_type"] == "CE")
    assert ce_25800["option_type"] == "CE"
    assert ce_25800["break_even"] == 25927.0
    assert ce_25800["cost"] == 8255.0
    assert ce_25800["roi_pct"] == pytest.approx(136.2, abs=0.05)
    assert ce_25800["is_atm"] is True
    assert ce_25800["moneyness"] == "ATM"

    pe_25800 = next(r for r in body["rows"] if r["strike"] == 25800 and r["option_type"] == "PE")
    assert pe_25800["break_even"] == 25731.70
    assert pe_25800["cost"] == 4439.50

    ce_25900 = next(r for r in body["rows"] if r["strike"] == 25900 and r["option_type"] == "CE")
    assert ce_25900["is_atm"] is False
    assert ce_25900["moneyness"] == "OTM"


def test_manual_upsert_updates_existing_row(client: TestClient):
    client.post(
        "/api/options/manual",
        json={"expiry": "2026-12-10", "strike": 25800, "option_type": "CE", "ltp": 127.0},
    )
    client.post(
        "/api/options/manual",
        json={"expiry": "2026-12-10", "strike": 25800, "option_type": "CE", "ltp": 140.0},
    )
    rows = client.get("/api/options").json()["rows"]
    assert len(rows) == 1
    assert rows[0]["ltp"] == 140.0
    assert rows[0]["break_even"] == 25940.0


def test_csv_upload_with_missing_values_and_bad_row(client: TestClient):
    csv_data = (
        "expiry,strike,option_type,ltp,oi,nifty_spot\n"
        "2026-12-10,25800,CE,127,100000,25800\n"
        "2026-12-10,25800,PE,,,\n"
        "2026-12-10,bad_strike,CE,50,1000,25800\n"
    )
    resp = client.post("/api/options/csv", data={"csv_text": csv_data})
    assert resp.status_code == 200
    result = resp.json()
    assert result["saved"] == 2
    assert result["skipped"] == 1

    rows = client.get("/api/options").json()["rows"]
    assert len(rows) == 2
    assert rows[1]["ltp"] is None
    assert rows[1]["break_even"] is None


def test_trade_lifecycle_and_pnl(client: TestClient):
    # Seed option row so open trade gets live unrealized P&L
    client.post(
        "/api/options/manual",
        json={"expiry": "2026-12-10", "strike": 25800, "option_type": "CE", "ltp": 150.0},
    )

    create_resp = client.post(
        "/api/trades",
        json={
            "expiry": "2026-12-10",
            "strike": 25800,
            "option_type": "CE",
            "side": "BUY",
            "entry_price": 127.0,
            "lots": 2,
            "lot_size": 65,
            "notes": "Breakout trade",
        },
    )
    assert create_resp.status_code == 201
    trade_id = create_resp.json()["id"]

    trades = client.get("/api/trades").json()
    assert len(trades) == 1
    assert trades[0]["pnl"] == (150.0 - 127.0) * 2 * 65

    close_resp = client.patch(f"/api/trades/{trade_id}/close", json={"exit_price": 160.0})
    assert close_resp.status_code == 200
    assert close_resp.json()["status"] == "CLOSED"
    assert close_resp.json()["pnl"] == (160.0 - 127.0) * 2 * 65

    del_resp = client.delete(f"/api/trades/{trade_id}")
    assert del_resp.status_code == 200
    assert client.get("/api/trades").json() == []


def test_market_hours_ist():
    ist = ZoneInfo("Asia/Kolkata")
    # Monday 10:30 AM IST -> open
    assert is_market_open(datetime(2026, 12, 7, 10, 30, tzinfo=ist)) is True
    assert market_status_label(datetime(2026, 12, 7, 10, 30, tzinfo=ist)) == "Market Open"
    # Monday 4:00 PM IST -> closed
    assert is_market_open(datetime(2026, 12, 7, 16, 0, tzinfo=ist)) is False
    assert market_status_label(datetime(2026, 12, 7, 16, 0, tzinfo=ist)) == "Market Closed"
    # Sunday 11:00 AM IST -> closed
    assert is_market_open(datetime(2026, 12, 6, 11, 0, tzinfo=ist)) is False


def test_dashboard_page_and_static_assets(client: TestClient, monkeypatch):
    from dataclasses import replace
    monkeypatch.setattr(main_module, "settings", replace(main_module.settings, legacy_pages_enabled=True))
    page = client.get("/")
    assert page.status_code == 200
    assert "Nifty Options" in page.text
    assert 'id="expiry-select"' in page.text
    assert 'id="target-input"' in page.text

    css = client.get("/static/style.css")
    assert css.status_code == 200
    assert ".row-atm" in css.text

    js = client.get("/static/dashboard.js")
    assert js.status_code == 200
    assert "loadOptions" in js.text


def test_trades_page_and_payoff_endpoint(client: TestClient, monkeypatch):
    from dataclasses import replace
    monkeypatch.setattr(main_module, "settings", replace(main_module.settings, legacy_pages_enabled=True))
    page = client.get("/trades")
    assert page.status_code == 200
    assert "Trade Journal" in page.text
    assert 'id="payoff-canvas"' in page.text

    js = client.get("/static/trades.js")
    assert js.status_code == 200
    assert "Chart" in js.text

    create_resp = client.post(
        "/api/trades",
        json={
            "expiry": "2026-12-10",
            "strike": 25800,
            "option_type": "CE",
            "side": "BUY",
            "entry_price": 127.0,
            "lots": 1,
            "lot_size": 65,
        },
    )
    trade_id = create_resp.json()["id"]

    payoff_resp = client.get(f"/api/trades/{trade_id}/payoff", params={"span": 300, "step": 100})
    assert payoff_resp.status_code == 200
    body = payoff_resp.json()
    assert body["break_even"] == 25927.0
    assert len(body["points"]) == 7
    assert body["points"][-1]["nifty"] == 26100.0
    assert body["points"][-1]["profit"] == pytest.approx((300 - 127) * 65, abs=0.01)


def test_options_classification_filters_and_missing_data(client: TestClient):
    # Spot = 25800, Target = 29000
    # 1) 28500 CE @ 100 -> BE = 28600, BE% = 10.85% (>=10), ROI = (500-100)/100*100 = 400% (>=6) -> QUALIFIED
    # 2) 25800 CE @ 127 -> BE = 25927, BE% = 0.49% (<10), ROI = 2419.69% (>=6) -> PARTIAL
    # 3) 25800 PE @ 68.30 -> BE = 25731.7, BE% = 0.26% (<10), ROI = -100% (<6) -> REJECTED
    # 4) 26000 PE @ None -> NO DATA
    client.post(
        "/api/options/manual",
        json=[
            {"expiry": "2026-12-10", "strike": 25800, "option_type": "PE", "ltp": 68.30, "nifty_spot": 25800},
            {"expiry": "2026-12-10", "strike": 26000, "option_type": "PE", "ltp": None, "nifty_spot": 25800},
            {"expiry": "2026-12-10", "strike": 25800, "option_type": "CE", "ltp": 127.0, "nifty_spot": 25800},
            {"expiry": "2026-12-10", "strike": 28500, "option_type": "CE", "ltp": 100.0, "nifty_spot": 25800},
        ],
    )

    resp = client.get(
        "/api/options",
        params={"expiry": "2026-12-10", "target_nifty": 29000, "be_min": 10, "roi_min": 6, "side": "BUY"},
    )
    assert resp.status_code == 200
    data = resp.json()
    classes = [r["classification"] for r in data["rows"]]
    assert classes == ["QUALIFIED", "PARTIAL", "REJECTED", "NO DATA"]
    assert data["counts"] == {"QUALIFIED": 1, "PARTIAL": 1, "REJECTED": 1, "NO DATA": 1}

    qual_row = data["rows"][0]
    assert qual_row["be_pct"] == pytest.approx(10.85, abs=0.05)
    assert qual_row["margin"] == 6500.0

    # Filter param works
    filtered = client.get(
        "/api/options",
        params={"expiry": "2026-12-10", "target_nifty": 29000, "classification": "QUALIFIED"},
    ).json()
    assert len(filtered["rows"]) == 1
    assert filtered["rows"][0]["strike"] == 28500.0

    # SELL side without span_margin returns None
    sell_data = client.get(
        "/api/options",
        params={"expiry": "2026-12-10", "target_nifty": 29000, "side": "SELL"},
    ).json()
    assert sell_data["rows"][0]["margin"] is None

    # Missing target_nifty -> ROI is None -> always NO DATA, never REJECTED
    no_target = client.get("/api/options", params={"expiry": "2026-12-10"}).json()
    by_strike_type = {(r["strike"], r["option_type"]): r["classification"] for r in no_target["rows"]}
    assert by_strike_type[(28500.0, "CE")] == "NO DATA"
    assert by_strike_type[(26000.0, "PE")] == "NO DATA"
    assert by_strike_type[(25800.0, "CE")] == "NO DATA"
    assert by_strike_type[(25800.0, "PE")] == "NO DATA"


def test_nse_holiday_is_market_closed():
    ist = ZoneInfo("Asia/Kolkata")
    # Official 2026 NSE F&O holidays -> closed at 11:00 AM IST
    for m, d in ((1, 26), (5, 28), (6, 26), (9, 14), (11, 10), (11, 24)):
        assert is_market_open(datetime(2026, m, d, 11, 0, tzinfo=ist)) is False
    # 2026-11-09 is Monday, NOT an NSE F&O holiday (Diwali-Balipratipada is Nov 10)
    assert is_market_open(datetime(2026, 11, 9, 11, 0, tzinfo=ist)) is True


def test_stocks_screener_page_and_api(client: TestClient):
    page = client.get("/stocks")
    assert page.status_code == 200
    assert ("F&amp;O Stocks" in page.text or "F&O Stocks" in page.text)

    js = client.get("/static/stocks.js")
    assert js.status_code == 200
    assert "loadStocks" in js.text

    # Seed RELIANCE CE (QUALIFIED at target 1600), RELIANCE PE (REJECTED), and HDFCBANK (NO DATA)
    post_resp = client.post(
        "/api/stocks/manual",
        json=[
            {
                "symbol": "RELIANCE",
                "expiry": FUTURE_EXP,
                "strike": 1400,
                "option_type": "CE",
                "ltp": 55.0,
                "spot_price": 1280.0,
                "lot_size": 500,
            },
            {
                "symbol": "RELIANCE",
                "expiry": FUTURE_EXP,
                "strike": 1300,
                "option_type": "PE",
                "ltp": 38.0,
                "spot_price": 1280.0,
                "lot_size": 500,
            },
            {
                "symbol": "HDFCBANK",
                "expiry": FUTURE_EXP,
                "strike": 1800,
                "option_type": "CE",
                "ltp": None,
                "spot_price": 1750.0,
                "lot_size": 550,
            },
        ],
    )
    assert post_resp.status_code == 200
    assert post_resp.json()["saved"] == 3

    resp = client.get(
        "/api/stocks/options",
        params={"symbol": "RELIANCE", "target_price": 1600, "be_min": 10, "roi_min": 6, "side": "BUY"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert [r["classification"] for r in data["rows"]] == ["QUALIFIED", "REJECTED"]
    assert data["rows"][0]["symbol"] == "RELIANCE"
    assert data["rows"][0]["margin"] == 27500.0
    assert data["rows"][0]["updated_at"].endswith("Z")
    assert data["counts"] == {"QUALIFIED": 1, "PARTIAL": 0, "REJECTED": 1, "NO DATA": 0}


def test_stocks_spot_override_directional_target_and_null_ltp(client: TestClient):
    client.post(
        "/api/stocks/manual",
        json=[
            {"symbol": "RELIANCE", "expiry": FUTURE_EXP, "strike": 1400, "option_type": "CE", "ltp": 45.0, "spot_price": 1280.0, "lot_size": 500},
            {"symbol": "TCS", "expiry": FUTURE_EXP, "strike": 3400, "option_type": "PE", "ltp": 50.0, "spot_price": 4000.0, "lot_size": 175},
        ],
    )

    # 1) All Stocks ignores spot_price and target_price overrides, uses directional default move %
    all_resp = client.get(
        "/api/stocks/options",
        params={"spot_price": 9999, "target_price": 9999, "default_move_pct": 15},
    ).json()
    rel = next(r for r in all_resp["rows"] if r["symbol"] == "RELIANCE")
    tcs = next(r for r in all_resp["rows"] if r["symbol"] == "TCS")
    assert rel["spot_price"] == 1280.0
    assert rel["target_used"] == pytest.approx(1280.0 * 1.15, abs=0.01)  # CE up
    assert tcs["spot_price"] == 4000.0
    assert tcs["target_used"] == pytest.approx(4000.0 * 0.85, abs=0.01)  # PE down

    # 2) Single stock applies spot_price override only to that stock
    rel_only = client.get(
        "/api/stocks/options",
        params={"symbol": "RELIANCE", "spot_price": 1300.0},
    ).json()
    assert rel_only["rows"][0]["spot_price"] == 1300.0

    # 3) Null LTP update does not erase existing LTP
    client.post(
        "/api/stocks/manual",
        json={"symbol": "RELIANCE", "expiry": FUTURE_EXP, "strike": 1400, "option_type": "CE", "ltp": None, "lot_size": 500},
    )
    after_null = client.get("/api/stocks/options", params={"symbol": "RELIANCE"}).json()
    assert after_null["rows"][0]["ltp"] == 45.0


def test_stocks_missing_lot_size_two_expiries_filters_and_xss(client: TestClient):
    client.post(
        "/api/stocks/manual",
        json=[
            {"symbol": "INFY", "expiry": FUTURE_EXP, "strike": 1900, "option_type": "CE", "ltp": 40.0, "spot_price": 1800.0, "lot_size": None},
            {"symbol": "RELIANCE", "expiry": FUTURE_EXP, "strike": 1400, "option_type": "CE", "ltp": 45.0, "spot_price": 1280.0, "lot_size": 500},
            {"symbol": "RELIANCE", "expiry": FUTURE_EXP_2, "strike": 1400, "option_type": "CE", "ltp": 75.0, "spot_price": 1280.0, "lot_size": 500},
            {"symbol": "<img src=x onerror=alert(1)>", "expiry": FUTURE_EXP, "strike": 100, "option_type": "CE", "ltp": 10.0, "spot_price": 100.0, "lot_size": 100},
        ],
    )

    # Missing lot_size -> NO DATA with reason "lot size missing", never 65
    infy = client.get("/api/stocks/options", params={"symbol": "INFY"}).json()
    assert infy["rows"][0]["lot_size"] is None
    assert infy["rows"][0]["classification"] == "NO DATA"
    assert infy["rows"][0]["no_data_reason"] == "lot size missing"

    # Same strike with two expiries returns two distinct rows when expiry=ALL
    rel_all = client.get("/api/stocks/options", params={"symbol": "RELIANCE", "expiry": "ALL"}).json()
    assert len(rel_all["rows"]) == 2
    assert {r["expiry"] for r in rel_all["rows"]} == {FUTURE_EXP, FUTURE_EXP_2}

    # Counts match filtered rows (max_cost=25000 keeps RELIANCE 1400 CE cost=22500 and <img...> cost=1000, excludes INFY None)
    filtered = client.get(
        "/api/stocks/options",
        params={"expiry": FUTURE_EXP, "option_type": "CE", "max_cost": 25000},
    ).json()
    assert filtered["total_matching"] == len(filtered["rows"])
    assert sum(filtered["counts"].values()) == filtered["total_matching"]

    # Frontend uses textContent/createElement (no unescaped innerHTML for symbol) and converts to Asia/Kolkata
    js_text = client.get("/static/stocks.js").text
    assert "textContent" in js_text
    assert "Asia/Kolkata" in js_text
    assert "Last fetch" in js_text


def test_database_url_normalization_and_validation(caplog):
    from app.database import _make_engine, classify_db_error, mask_database_url, normalize_database_url

    assert normalize_database_url('  "postgres://user:pass@host:5432/db"\n') == (
        "postgresql+psycopg://user:pass@host:5432/db"
    )
    assert normalize_database_url("DATABASE_URL='postgresql://user:pass@host:5432/db'") == (
        "postgresql+psycopg://user:pass@host:5432/db"
    )
    assert mask_database_url("postgresql+psycopg://user:supersecret@host:5432/db") == (
        "user:***@host:5432/db"
    )
    for empty in ("", "   ", '""', "''", "DATABASE_URL="):
        with pytest.raises(ValueError, match="DATABASE_URL is empty"):
            _make_engine(empty)
    for placeholder in (
        "postgresql://postgres:<YOUR_PASSWORD>@db.ref.supabase.co:5432/postgres",
        "postgresql://postgres:[YOUR_PASSWORD]@db.ref.supabase.co:5432/postgres",
    ):
        with pytest.raises(ValueError, match="placeholder brackets"):
            _make_engine(placeholder)
    with pytest.raises(ValueError, match="Invalid DATABASE_URL format") as exc_info:
        _make_engine("not-a-valid-url://user:secret-password@bad")
    assert "secret-password" not in str(exc_info.value)

    # Direct Supabase IPv6 host logs a warning without leaking password
    caplog.clear()
    _make_engine("postgresql://postgres:secretpw@db.xyz123.supabase.co:5432/postgres")
    assert "Direct Supabase host is IPv6-only" in caplog.text
    assert "secretpw" not in caplog.text

    assert classify_db_error(ValueError("bad")) == "invalid_url"
    assert classify_db_error(RuntimeError("FATAL: Tenant or user not found")) == "tenant_or_user_not_found"
    assert classify_db_error(RuntimeError("FATAL: password authentication failed for user postgres")) == "authentication_failed"
    assert classify_db_error(RuntimeError("could not connect to server: Network is unreachable")) == "network_unreachable"


def test_nifty_lot_size_from_instruments_with_env_fallback(client: TestClient):
    from app.instruments import parse_nse_instruments
    from app.main import stock_poller

    raw_items = [
        {
            "segment": "NSE_FO",
            "instrument_type": "CE",
            "underlying_type": "INDEX",
            "underlying_symbol": "NIFTY",
            "expiry": FUTURE_EXP,
            "strike_price": 25800,
            "lot_size": 75,
            "instrument_key": "NSE_FO|NIFTY_CE",
        }
    ]
    uni = parse_nse_instruments(raw_items, today_ist="2026-12-01")
    assert uni.nifty_lot_size == 75
    assert "NIFTY" in uni.stocks
    assert uni.stocks["NIFTY"].lot_size == 75

    stock_poller.universe = uni
    res = client.get("/api/options").json()
    assert res["lot_size"] == 75

    # Fallback to LOT_SIZE env when instrument data has no Nifty lot size
    stock_poller.universe = parse_nse_instruments([], today_ist="2026-12-01")
    fallback_res = client.get("/api/options").json()
    assert fallback_res["lot_size"] == 65





