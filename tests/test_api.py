"""API and SQLite model tests for Phase 2."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.market_hours import is_market_open, market_status_label


@pytest.fixture()
def client():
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
        yield test_client
    app.dependency_overrides.clear()


def test_health_endpoint(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert isinstance(data["market_open"], bool)
    assert data["market_label"] in ("Market Open", "Market Closed")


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

    ce_25800 = body["rows"][0]
    assert ce_25800["option_type"] == "CE"
    assert ce_25800["break_even"] == 25927.0
    assert ce_25800["cost"] == 8255.0
    assert ce_25800["roi_pct"] == pytest.approx(136.2, abs=0.05)
    assert ce_25800["is_atm"] is True
    assert ce_25800["moneyness"] == "ATM"

    pe_25800 = body["rows"][1]
    assert pe_25800["break_even"] == 25731.70
    assert pe_25800["cost"] == 4439.50

    ce_25900 = body["rows"][2]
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


def test_dashboard_page_and_static_assets(client: TestClient):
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


def test_trades_page_and_payoff_endpoint(client: TestClient):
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


