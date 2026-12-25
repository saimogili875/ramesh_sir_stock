from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from helpers import authenticate_client, ensure_test_env

ensure_test_env()

import app.main as main_module
from app.alerts import run_alert_checks, upsert_alert_rule
from app.database import Base, get_db
from app.main import app
from app.market_hours import IST
from app.models import AlertEvent, Investment


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    return TestingSessionLocal


def test_buy_and_sell_loss_target_stoploss_expiry_and_no_repeat_after_restart():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    try:
        inv_buy = Investment(
            symbol="RELIANCE",
            expiry="2026-12-26",
            strike=1400.0,
            option_type="CE",
            side="BUY",
            entry_date="2026-12-21",
            entry_price=100.0,
            lots=1,
            lot_size=500,
            status="OPEN",
        )
        inv_sell = Investment(
            symbol="TCS",
            expiry="2026-12-31",
            strike=4000.0,
            option_type="PE",
            side="SELL",
            entry_date="2026-12-21",
            entry_price=100.0,
            lots=1,
            lot_size=175,
            margin=120000.0,
            status="OPEN",
        )
        db.add_all([inv_buy, inv_sell])
        db.commit()
        db.refresh(inv_buy)
        db.refresh(inv_sell)

        upsert_alert_rule(
            db, "INVESTMENT", inv_buy.id,
            loss_pct=20.0, price_source="OPTION", target_price=140.0, stop_loss_price=75.0, expiry_days=3,
        )
        upsert_alert_rule(
            db, "INVESTMENT", inv_sell.id,
            loss_pct=20.0, price_source="OPTION", target_price=60.0, stop_loss_price=125.0, expiry_days=3,
        )
        db.commit()

        # 2026-12-24: BUY price 110 (no loss), SELL price 90 (no loss) -> only BUY expiry_soon (2d left)
        now = datetime(2026, 12, 24, 11, 0, tzinfo=IST)
        evs1 = run_alert_checks(
            db,
            inv_prices={inv_buy.id: (1410.0, 110.0), inv_sell.id: (4050.0, 90.0)},
            wl_prices={},
            data_ok=True,
            now_ist=now,
        )
        assert [e.event_type for e in evs1] == ["EXPIRY_SOON"]

        # BUY falls to 70 (30% loss >= 20% AND stop-loss <= 75); SELL rises to 130 (30% loss >= 20% AND SL >= 125)
        evs2 = run_alert_checks(
            db,
            inv_prices={inv_buy.id: (1350.0, 70.0), inv_sell.id: (3920.0, 130.0)},
            wl_prices={},
            data_ok=True,
            now_ist=now,
        )
        types2 = sorted((e.item_id, e.event_type) for e in evs2)
        assert (inv_buy.id, "LOSS_PCT") in types2
        assert (inv_buy.id, "STOP_LOSS") in types2
        assert (inv_sell.id, "LOSS_PCT") in types2
        assert (inv_sell.id, "STOP_LOSS") in types2
        assert (inv_buy.id, "EXPIRY_SOON") not in types2  # never repeats!
    finally:
        db.close()

    # Simulate restart: new session on same engine -> same crossings must NOT repeat
    db2 = SessionLocal()
    try:
        evs3 = run_alert_checks(
            db2,
            inv_prices={inv_buy.id: (1340.0, 65.0), inv_sell.id: (3900.0, 135.0)},
            wl_prices={},
            data_ok=True,
            now_ist=datetime(2026, 12, 24, 12, 0, tzinfo=IST),
        )
        assert evs3 == []
    finally:
        db2.close()


def test_data_failure_in_market_hours_alerts_once():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    try:
        # 2026-12-24 10:30 IST is open market
        mkt_time = datetime(2026, 12, 24, 10, 30, tzinfo=IST)
        e1 = run_alert_checks(db, {}, {}, data_ok=False, data_error="Upstox 503", now_ist=mkt_time)
        e2 = run_alert_checks(db, {}, {}, data_ok=False, data_error="Upstox 503", now_ist=mkt_time)
        assert len(e1) == 1
        assert "Alerts are not working" in e1[0].message
        assert e2 == []  # no repeat spam while still failing

        # Recovers, then fails again -> new episode alerts once
        run_alert_checks(db, {}, {}, data_ok=True, now_ist=mkt_time)
        e3 = run_alert_checks(db, {}, {}, data_ok=False, data_error="Timeout", now_ist=mkt_time)
        assert len(e3) == 1
    finally:
        db.close()


def test_alerts_api_requires_login_and_csrf(monkeypatch):
    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app, follow_redirects=False) as anon:
            assert anon.get("/api/alerts").status_code == 401
            assert anon.put("/api/alerts/INVESTMENT/1", json={}).status_code in (401, 403)

        with TestClient(app) as client:
            csrf = authenticate_client(client)
            r = client.put(
                "/api/alerts/INVESTMENT/1",
                headers={"X-CSRF-Token": csrf},
                json={"enabled": True, "loss_pct": 15.0, "price_source": "STOCK", "expiry_days": 5},
            )
            assert r.status_code == 200
            rules = r.json()["rules"]
            assert len(rules) == 1
            assert rules[0]["loss_pct"] == 15.0
            assert rules[0]["price_source"] == "STOCK"
    finally:
        app.dependency_overrides.clear()
