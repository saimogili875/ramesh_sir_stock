import asyncio
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from helpers import authenticate_client, ensure_test_env

ensure_test_env()

import app.main as main_module
from app.calc import investment_pnl
from app.database import Base, get_db
from app.investments import (
    backfill_missed_snapshots,
    save_daily_snapshots_after_close,
    serialize_investments_payload,
    upsert_investment_snapshot,
)
from app.main import app, stock_poller
from app.market_hours import IST
from app.models import Investment, InvestmentSnapshot


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    return TestingSessionLocal


def test_investment_pnl_ce_pe_buy_sell():
    # CE BUY: (60 - 40) * 2 * 500 = +20000, +50% on 40000 premium
    pnl, pct = investment_pnl("BUY", 40.0, 60.0, 2, 500)
    assert pnl == 20000.0
    assert pct == 50.0

    # PE BUY loss: (15 - 25) * 1 * 100 = -1000, -40% on 2500 premium
    pnl, pct = investment_pnl("BUY", 25.0, 15.0, 1, 100)
    assert pnl == -1000.0
    assert pct == -40.0

    # CE SELL profit: (30 - 10) * 1 * 500 = +10000, +6.67% on 150000 margin
    pnl, pct = investment_pnl("SELL", 30.0, 10.0, 1, 500, margin=150000.0)
    assert pnl == 10000.0
    assert pct == 6.67

    # PE SELL loss: (20 - 35) * 2 * 250 = -7500, -5% on 150000 margin
    pnl, pct = investment_pnl("SELL", 20.0, 35.0, 2, 250, margin=150000.0)
    assert pnl == -7500.0
    assert pct == -5.0

    # Missing price -> (None, None); SELL missing margin -> (pnl, None)
    assert investment_pnl("BUY", 40.0, None, 1, 500) == (None, None)
    assert investment_pnl("SELL", 30.0, 10.0, 1, 500, margin=None) == (10000.0, None)


def test_no_duplicate_daily_rows_and_stop_at_close_or_expiry():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    try:
        inv_open = Investment(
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
        inv_closed = Investment(
            symbol="TCS",
            expiry="2026-12-31",
            strike=4000.0,
            option_type="PE",
            side="SELL",
            entry_date="2026-12-21",
            entry_price=50.0,
            lots=1,
            lot_size=175,
            margin=120000.0,
            status="CLOSED",
            exit_date="2026-12-22",
            exit_price=30.0,
        )
        db.add_all([inv_open, inv_closed])
        db.commit()
        db.refresh(inv_open)
        db.refresh(inv_closed)

        # Upsert twice for same date -> only 1 row
        upsert_investment_snapshot(db, inv_open, "2026-12-21", 1380.0, 42.0)
        upsert_investment_snapshot(db, inv_open, "2026-12-21", 1385.0, 45.0)
        db.commit()

        rows_21 = db.execute(
            select(InvestmentSnapshot).where(
                InvestmentSnapshot.investment_id == inv_open.id,
                InvestmentSnapshot.date == "2026-12-21",
            )
        ).scalars().all()
        assert len(rows_21) == 1
        assert rows_21[0].option_price == 45.0

        # Save after 15:30 IST on 2026-12-24 (trading day; 2026-12-25 is Christmas holiday)
        after_close = datetime(2026, 12, 24, 15, 35, tzinfo=IST)
        saved_1 = asyncio.run(save_daily_snapshots_after_close(db, None, now_ist=after_close, token=None))
        saved_2 = asyncio.run(save_daily_snapshots_after_close(db, None, now_ist=after_close, token=None))
        assert saved_1 == 1  # only inv_open; inv_closed is skipped
        assert saved_2 == 0  # idempotent: no duplicate row

        # Missing data when token is absent -> None (never guessed)
        snap_24 = db.execute(
            select(InvestmentSnapshot).where(
                InvestmentSnapshot.investment_id == inv_open.id,
                InvestmentSnapshot.date == "2026-12-24",
            )
        ).scalar_one()
        assert snap_24.option_price is None
        assert snap_24.pnl is None

        # Backfill missed trading days; closed investment stops at exit_date 2026-12-22
        asyncio.run(backfill_missed_snapshots(db, None, now_ist=after_close, token=None))
        closed_dates = db.execute(
            select(InvestmentSnapshot.date).where(
                InvestmentSnapshot.investment_id == inv_closed.id
            )
        ).scalars().all()
        assert set(closed_dates) == {"2026-12-21", "2026-12-22"}

        payload = serialize_investments_payload(db, now_ist=after_close)
        closed_item = next(i for i in payload["investments"] if i["id"] == inv_closed.id)
        assert closed_item["current_pnl"] == 3500.0
    finally:
        db.close()


def test_investments_requires_login_and_crud(monkeypatch):
    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(main_module, "get_active_token", lambda db: None)

    try:
        with TestClient(app, follow_redirects=False) as anon:
            assert anon.get("/investments").status_code == 302
            assert anon.get("/api/investments").status_code == 401
            assert anon.post("/api/investments", json={}).status_code in (401, 403)

        with TestClient(app) as client:
            csrf = authenticate_client(client)

            # Create
            resp = client.post(
                "/api/investments",
                headers={"X-CSRF-Token": csrf},
                json={
                    "symbol": "INFY",
                    "expiry": "2026-12-31",
                    "strike": 1800,
                    "option_type": "CE",
                    "side": "BUY",
                    "entry_date": "2026-12-24",
                    "entry_price": 30.0,
                    "lots": 1,
                    "lot_size": 400,
                    "note": "Breakout",
                },
            )
            assert resp.status_code == 200
            data = resp.json()
            assert len(data["investments"]) == 1
            inv_id = data["investments"][0]["id"]

            # Close
            close_resp = client.post(
                f"/api/investments/{inv_id}/close",
                headers={"X-CSRF-Token": csrf},
                json={"exit_date": "2026-12-24", "exit_price": 45.0},
            )
            assert close_resp.status_code == 200
            closed = close_resp.json()["investments"][0]
            assert closed["status"] == "CLOSED"
            assert closed["current_pnl"] == 6000.0
            assert closed["current_pnl_pct"] == 50.0

            # Delete
            del_resp = client.delete(
                f"/api/investments/{inv_id}",
                headers={"X-CSRF-Token": csrf},
            )
            assert del_resp.status_code == 200
            assert del_resp.json()["investments"] == []
    finally:
        app.dependency_overrides.clear()
