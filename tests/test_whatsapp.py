import asyncio
from datetime import datetime

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from helpers import ensure_test_env

ensure_test_env()

from app.alerts import record_alert_event_once
from app.database import Base, get_db
from app.investments import upsert_investment_snapshot
from app.market_hours import IST
from app.models import AlertEvent, Investment, Watchlist, WatchlistItem
from app.watchlist import upsert_watchlist_snapshot
from app.whatsapp import (
    build_daily_summary_text,
    deliver_pending_alerts,
    normalize_chat_id,
    send_daily_summary_if_due,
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


def test_normalize_chat_id():
    assert normalize_chat_id("919876543210") == "919876543210@c.us"
    assert normalize_chat_id("+91 98765-43210") == "919876543210@c.us"
    assert normalize_chat_id("919876543210@c.us") == "919876543210@c.us"


def test_waha_send_retry_without_duplicates():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    try:
        ev = record_alert_event_once(
            db,
            rule_id=None,
            item_kind="INVESTMENT",
            item_id=1,
            event_type="LOSS_PCT",
            dedupe_key="INV:1:LOSS_PCT:20",
            message="RELIANCE 1400 CE down 22%",
        )
        db.commit()
        assert ev is not None

        calls = []
        fail_mode = [True]

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append((str(request.url), request.headers.get("x-api-key")))
            if fail_mode[0]:
                return httpx.Response(503, text="unavailable")
            return httpx.Response(200, json={"id": "msg-1"})

        async def _run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                # 1) Fails -> marked FAILED
                s1, f1 = await deliver_pending_alerts(
                    db, client=client, waha_url="http://waha.local:3000", api_key="k1", session="default", owner="919800000000"
                )
                assert (s1, f1) == (0, 1)
                assert ev.delivery_status == "FAILED"

                # 2) Retry succeeds -> marked SENT
                fail_mode[0] = False
                s2, f2 = await deliver_pending_alerts(
                    db, client=client, waha_url="http://waha.local:3000", api_key="k1", session="default", owner="919800000000"
                )
                assert (s2, f2) == (1, 0)
                assert ev.delivery_status == "SENT"

                # 3) Third run -> 0 calls (no duplicate)
                s3, f3 = await deliver_pending_alerts(
                    db, client=client, waha_url="http://waha.local:3000", api_key="k1", session="default", owner="919800000000"
                )
                assert (s3, f3) == (0, 0)

        asyncio.run(_run())
        assert len(calls) == 2
        assert calls[0] == ("http://waha.local:3000/api/sendText", "k1")
    finally:
        db.close()


def test_daily_summary_at_4pm_ist_skips_holidays_and_deduplicates():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    try:
        inv = Investment(
            symbol="INFY", expiry="2026-12-31", strike=1800.0, option_type="CE", side="BUY",
            entry_date="2026-12-21", entry_price=30.0, lots=1, lot_size=400, status="OPEN",
        )
        wl = Watchlist(name="Default")
        db.add_all([inv, wl])
        db.commit()
        db.refresh(inv)
        db.refresh(wl)
        it = WatchlistItem(
            watchlist_id=wl.id, item_type="STOCK", symbol="TCS", expiry="", strike=0.0,
            option_type="", added_date="2026-12-21", status="ACTIVE",
        )
        db.add(it)
        db.commit()
        db.refresh(it)

        upsert_investment_snapshot(db, inv, "2026-12-23", 1790.0, 35.0)
        upsert_investment_snapshot(db, inv, "2026-12-24", 1820.0, 45.0)
        upsert_watchlist_snapshot(db, it, "2026-12-23", 4000.0, None)
        upsert_watchlist_snapshot(db, it, "2026-12-24", 4080.0, None)
        db.commit()

        sent_texts = []

        def handler(request: httpx.Request) -> httpx.Response:
            sent_texts.append(request.content.decode("utf-8"))
            return httpx.Response(200, json={"id": "sum-1"})

        async def _run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                # 15:59 IST -> too early
                early = datetime(2026, 12, 24, 15, 59, tzinfo=IST)
                assert await send_daily_summary_if_due(
                    db, now_ist=early, client=client, waha_url="http://waha.local:3000", api_key="k1", owner="919800000000"
                ) is False

                # 2026-12-25 is Christmas holiday -> skipped
                holiday = datetime(2026, 12, 25, 16, 5, tzinfo=IST)
                assert await send_daily_summary_if_due(
                    db, now_ist=holiday, client=client, waha_url="http://waha.local:3000", api_key="k1", owner="919800000000"
                ) is False

                # 2026-12-24 16:01 IST -> sends once, second call deduplicated
                due = datetime(2026, 12, 24, 16, 1, tzinfo=IST)
                assert await send_daily_summary_if_due(
                    db, now_ist=due, client=client, waha_url="http://waha.local:3000", api_key="k1", owner="919800000000"
                ) is True
                assert await send_daily_summary_if_due(
                    db, now_ist=due, client=client, waha_url="http://waha.local:3000", api_key="k1", owner="919800000000"
                ) is False

        asyncio.run(_run())
        assert len(sent_texts) == 1
        summary = build_daily_summary_text(db, now_ist=datetime(2026, 12, 24, 16, 1, tzinfo=IST))
        assert "INFY 1800 CE (BUY)" in summary
        assert "TCS (EQ)" in summary
    finally:
        db.close()
