import asyncio
from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from helpers import authenticate_client, ensure_test_env

ensure_test_env()

import app.main as main_module
from app.database import Base, get_db
from app.main import app
from app.market_hours import IST
from app.models import Watchlist, WatchlistItem, WatchlistSnapshot
from app.watchlist import (
    backfill_watchlist_snapshots,
    save_watchlist_snapshots_after_close,
    serialize_watchlist_payload,
)


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    return TestingSessionLocal


def test_watchlist_star_named_lists_and_auth(monkeypatch):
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
            assert anon.get("/api/watchlist").status_code == 401
            assert anon.post("/api/watchlist/star", json={}).status_code in (401, 403)

        with TestClient(app) as client:
            csrf = authenticate_client(client)

            # Create named list
            r_list = client.post(
                "/api/watchlist/lists",
                headers={"X-CSRF-Token": csrf},
                json={"name": "Momentum"},
            )
            assert r_list.status_code == 200
            names = {w["name"] for w in r_list.json()["watchlists"]}
            assert {"Default", "Momentum"}.issubset(names)

            # Star a contract -> starred=True
            star_payload = {
                "watchlist_name": "Default",
                "item_type": "CONTRACT",
                "symbol": "RELIANCE",
                "expiry": "2026-12-31",
                "strike": 1400,
                "option_type": "CE",
            }
            r_star1 = client.post("/api/watchlist/star", headers={"X-CSRF-Token": csrf}, json=star_payload)
            assert r_star1.status_code == 200
            assert r_star1.json()["starred"] is True
            assert "RELIANCE|2026-12-31|1400.0|CE" in r_star1.json()["starred_keys"]

            # Star again -> unstarred (removed)
            r_star2 = client.post("/api/watchlist/star", headers={"X-CSRF-Token": csrf}, json=star_payload)
            assert r_star2.status_code == 200
            assert r_star2.json()["starred"] is False
            assert r_star2.json()["items"] == []

            # Add STOCK item to Momentum list
            r_stock = client.post(
                "/api/watchlist/items",
                headers={"X-CSRF-Token": csrf},
                json={"watchlist_name": "Momentum", "item_type": "STOCK", "symbol": "TCS", "note": "Watch"},
            )
            assert r_stock.status_code == 200
            assert len(r_stock.json()["items"]) == 1
            assert r_stock.json()["items"][0]["item_type"] == "STOCK"
            assert r_stock.json()["items"][0]["watchlist_name"] == "Momentum"
    finally:
        app.dependency_overrides.clear()


def test_watchlist_daily_snapshot_no_duplicates_and_no_guessing():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    try:
        wl = Watchlist(name="Default")
        db.add(wl)
        db.commit()
        db.refresh(wl)

        it_stock = WatchlistItem(
            watchlist_id=wl.id,
            item_type="STOCK",
            symbol="INFY",
            expiry="",
            strike=0.0,
            option_type="",
            added_date="2026-12-23",
            status="ACTIVE",
        )
        it_exp = WatchlistItem(
            watchlist_id=wl.id,
            item_type="CONTRACT",
            symbol="INFY",
            expiry="2026-12-20",
            strike=1800.0,
            option_type="CE",
            added_date="2026-12-18",
            status="ACTIVE",
        )
        db.add_all([it_stock, it_exp])
        db.commit()
        db.refresh(it_stock)
        db.refresh(it_exp)

        after_close = datetime(2026, 12, 24, 15, 35, tzinfo=IST)
        saved_1 = asyncio.run(save_watchlist_snapshots_after_close(db, None, now_ist=after_close, token=None))
        saved_2 = asyncio.run(save_watchlist_snapshots_after_close(db, None, now_ist=after_close, token=None))
        assert saved_1 == 1  # it_exp is marked EXPIRED and skipped
        assert saved_2 == 0  # idempotent

        snaps = db.execute(
            select(WatchlistSnapshot).where(WatchlistSnapshot.watchlist_item_id == it_stock.id)
        ).scalars().all()
        assert len(snaps) == 1
        assert snaps[0].stock_price is None  # never guessed

        asyncio.run(backfill_watchlist_snapshots(db, None, now_ist=after_close, token=None))
        payload = serialize_watchlist_payload(db, now_ist=after_close)
        exp_item = next(i for i in payload["items"] if i["id"] == it_exp.id)
        assert exp_item["status"] == "EXPIRED"
    finally:
        db.close()
