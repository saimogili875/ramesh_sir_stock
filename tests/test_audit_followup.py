import asyncio
from datetime import datetime, timedelta, timezone

import app.main as main_module
import app.upstox as upstox
from app.database import Base
from app.models import StockOptionRow
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


def _session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return Session(engine)


def test_stale_rows_beyond_first_page_are_refreshed(monkeypatch):
    db = _session()
    expiry = (datetime.now(main_module.IST).date() + timedelta(days=20)).isoformat()
    old = datetime.now(timezone.utc) - timedelta(minutes=16)
    main_module._upsert_stock_rows(db, [
        main_module.StockOptionRowIn(
            symbol="AAA", expiry=expiry, strike=900 + i, option_type="CE", ltp=20,
            spot_price=1000, lot_size=500, instrument_key=f"follow{i}", oi=100,
            volume=1000 - i, last_trade_time=old,
        )
        for i in range(120)
    ], "upstox")

    async def quotes(token, keys):
        now = datetime.now(timezone.utc)
        return {k: {"ltp": 20.0, "oi": 100, "volume": 5, "last_trade_time": now} for k in keys}

    monkeypatch.setattr(main_module, "fetch_quotes_batch", quotes)
    monkeypatch.setattr(main_module, "is_market_open", lambda *a, **k: True)
    monkeypatch.setattr(main_module, "get_token_status", lambda db: {
        "token": "t", "needs_relogin": False, "mode": "daily"})
    main_module.quote_fetched_at.clear()

    resp = asyncio.run(main_module._build_stock_options_response_with_margins(
        db, min_ltp=0, page_size=50, classification="ALL"))

    assert db.query(StockOptionRow).count() == 120
    assert resp.total_rows == 120
    assert resp.stale_hidden_count == 0


def test_login_works_without_encryption_key(monkeypatch):
    class Blank:
        encryption_key = ""

    monkeypatch.setattr(upstox, "settings", Blank())
    assert upstox._seal_daily_token("abc") == "abc"
