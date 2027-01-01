import asyncio
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from helpers import authenticate_client, ensure_test_env

ensure_test_env()

import app.main as main_module
from app.database import Base, get_db
from app.instruments import StockContract, StockUniverse, StockUniverseEntry
from app.main import (
    _STOCK_RESPONSE_CACHE,
    _build_stock_options_response,
    _build_stock_options_response_with_margins,
    _upsert_stock_rows,
    app,
    stock_poller,
)
from app.market_hours import IST
from app.schemas import StockOptionRowIn


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    return TestingSessionLocal


def test_slow_upstox_10s_does_not_delay_buy_or_status(monkeypatch):
    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    orig_uni = stock_poller.universe
    try:
        today = datetime.now(IST).date()
        exp = (today + timedelta(days=7)).isoformat()
        now_utc = datetime.now(timezone.utc)
        u = StockUniverse(expiries=[exp], nearest_expiry=exp)
        u.stocks["INFY"] = StockUniverseEntry(
            symbol="INFY",
            eq_instrument_key="NSE_EQ|INFY",
            lot_size=400,
            contracts_by_expiry={exp: [StockContract("INFY", exp, 1100.0, "CE", "NSE_FO|INFY_CE", 400)]},
            strikes_by_expiry={exp: [1100.0]},
        )
        stock_poller.universe = u

        db = SessionLocal()
        _upsert_stock_rows(
            db,
            [
                StockOptionRowIn(
                    symbol="INFY",
                    expiry=exp,
                    strike=1100.0,
                    option_type="CE",
                    ltp=20.0,
                    spot_price=1000.0,
                    lot_size=400,
                    instrument_key="NSE_FO|INFY_CE",
                )
            ],
        )
        db.close()

        async def slow_quotes(token, keys):
            await asyncio.sleep(10.0)
            return {}

        monkeypatch.setattr(main_module, "is_market_open", lambda: True)
        monkeypatch.setattr(
            main_module,
            "get_token_status",
            lambda db: {
                "token": "tok-test",
                "connected": True,
                "needs_relogin": False,
                "analytics_invalid": False,
                "mode": "analytics",
            },
        )
        monkeypatch.setattr(main_module, "fetch_quotes_batch", slow_quotes)
        _STOCK_RESPONSE_CACHE.clear()

        client = TestClient(app)
        authenticate_client(client)

        t0 = time.perf_counter()
        res_buy = client.get(f"/api/stocks/options?expiry={exp}&side=BUY&classification=ALL")
        buy_elapsed = time.perf_counter() - t0
        assert res_buy.status_code == 200
        assert len(res_buy.json()["rows"]) == 1
        assert buy_elapsed < 1.0

        t1 = time.perf_counter()
        res_status = client.get("/api/status")
        status_elapsed = time.perf_counter() - t1
        assert res_status.status_code == 200
        assert status_elapsed < 0.5
    finally:
        stock_poller.universe = orig_uni
        app.dependency_overrides.clear()


def test_stale_rows_refreshed_in_background_without_duplicate_tasks(monkeypatch):
    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    orig_uni = stock_poller.universe
    try:
        today = datetime.now(IST).date()
        exp = (today + timedelta(days=7)).isoformat()
        now_utc = datetime.now(timezone.utc)
        stale_ltt = now_utc - timedelta(minutes=30)

        u = StockUniverse(expiries=[exp], nearest_expiry=exp)
        u.stocks["TCS"] = StockUniverseEntry(
            symbol="TCS",
            eq_instrument_key="NSE_EQ|TCS",
            lot_size=175,
            contracts_by_expiry={exp: [StockContract("TCS", exp, 4100.0, "CE", "NSE_FO|TCS_CE", 175)]},
            strikes_by_expiry={exp: [4100.0]},
        )
        stock_poller.universe = u

        db = SessionLocal()
        _upsert_stock_rows(
            db,
            [
                StockOptionRowIn(
                    symbol="TCS",
                    expiry=exp,
                    strike=4100.0,
                    option_type="CE",
                    ltp=30.0,
                    spot_price=4000.0,
                    lot_size=175,
                    oi=100,
                    volume=100,
                    last_trade_time=stale_ltt,
                    instrument_key="NSE_FO|TCS_CE",
                )
            ],
        )
        db.close()

        quote_calls = []

        async def fake_quotes(token, keys):
            quote_calls.append(list(keys))
            return {
                "NSE_FO|TCS_CE": {
                    "ltp": 35.0,
                    "oi": 2500,
                    "volume": 900,
                    "last_trade_time": now_utc,
                }
            }

        monkeypatch.setattr(main_module, "is_market_open", lambda: True)
        monkeypatch.setattr(
            main_module,
            "get_token_status",
            lambda db: {
                "token": "tok-test",
                "connected": True,
                "needs_relogin": False,
                "analytics_invalid": False,
                "mode": "analytics",
            },
        )
        monkeypatch.setattr(main_module, "fetch_quotes_batch", fake_quotes)

        async def run_test():
            _STOCK_RESPONSE_CACHE.clear()
            db1 = SessionLocal()
            try:
                # 1st call: stale row is hidden, but background refresh is scheduled
                res1 = await _build_stock_options_response_with_margins(
                    db1, expiry=exp, side="BUY", stale_minutes=15, classification="ALL"
                )
                assert res1.stale_hidden_count == 1
                assert len(res1.rows) == 0

                # Wait briefly for single background quote task to complete
                if main_module._QUOTE_REFRESH_TASK is not None:
                    await main_module._QUOTE_REFRESH_TASK

                assert len(quote_calls) == 1
                assert quote_calls[0] == ["NSE_FO|TCS_CE"]

                # 2nd call: refreshed row is now visible with fresh OI/LTP
                _STOCK_RESPONSE_CACHE.clear()
                res2 = await _build_stock_options_response_with_margins(
                    db1, expiry=exp, side="BUY", stale_minutes=15, classification="ALL"
                )
                assert res2.stale_hidden_count == 0
                assert len(res2.rows) == 1
                assert res2.rows[0].ltp == 35.0
                assert res2.rows[0].oi == 2500
            finally:
                db1.close()

        asyncio.run(run_test())
    finally:
        stock_poller.universe = orig_uni
        app.dependency_overrides.clear()


def test_fast_buy_sell_buy_and_11_concurrent_tabs_and_parity(monkeypatch):
    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    orig_uni = stock_poller.universe
    try:
        today = datetime.now(IST).date()
        exp = (today + timedelta(days=7)).isoformat()
        now_utc = datetime.now(timezone.utc)
        u = StockUniverse(expiries=[exp], nearest_expiry=exp)
        u.stocks["INFY"] = StockUniverseEntry(
            symbol="INFY",
            eq_instrument_key="NSE_EQ|INFY",
            lot_size=500,
            contracts_by_expiry={exp: [StockContract("INFY", exp, 1090.0, "CE", "NSE_FO|INFY_CE", 500)]},
            strikes_by_expiry={exp: [1090.0]},
        )
        stock_poller.universe = u

        db = SessionLocal()
        _upsert_stock_rows(
            db,
            [
                StockOptionRowIn(
                    symbol="INFY",
                    expiry=exp,
                    strike=1090.0,
                    option_type="CE",
                    ltp=20.0,
                    spot_price=1000.0,
                    lot_size=500,
                    oi=1000,
                    volume=500,
                    last_trade_time=now_utc,
                    instrument_key="NSE_FO|INFY_CE",
                )
            ],
        )

        # Parity check against direct _build_stock_options_response
        expected = _build_stock_options_response(
            db, expiry=exp, side="BUY", include_charges=True, classification="ALL"
        )
        db.close()

        async def fast_margins(token, items):
            return {k: 150000.0 for k, _ in items}

        monkeypatch.setattr(main_module, "is_market_open", lambda: False)
        monkeypatch.setattr(
            main_module,
            "get_token_status",
            lambda db: {
                "token": "tok-test",
                "connected": True,
                "needs_relogin": False,
                "analytics_invalid": False,
                "mode": "analytics",
            },
        )
        monkeypatch.setattr(main_module, "fetch_sell_margins", fast_margins)

        async def run_concurrent():
            _STOCK_RESPONSE_CACHE.clear()
            db_req = SessionLocal()
            try:
                # 11 concurrent BUY requests (11 open tabs)
                results = await asyncio.gather(
                    *[
                        _build_stock_options_response_with_margins(
                            db_req, expiry=exp, side="BUY", include_charges=True, classification="ALL"
                        )
                        for _ in range(11)
                    ]
                )
                assert len(results) == 11
                for r in results:
                    assert r.rows[0].roi_pct == expected.rows[0].roi_pct
                    assert r.rows[0].net_roi_pct == expected.rows[0].net_roi_pct
                    assert r.rows[0].classification == expected.rows[0].classification

                # Fast BUY -> SELL -> BUY switching
                buy1, sell1, buy2 = await asyncio.gather(
                    _build_stock_options_response_with_margins(
                        db_req, expiry=exp, side="BUY", include_charges=True, classification="ALL"
                    ),
                    _build_stock_options_response_with_margins(
                        db_req, expiry=exp, side="SELL", include_charges=True, classification="ALL"
                    ),
                    _build_stock_options_response_with_margins(
                        db_req, expiry=exp, side="BUY", include_charges=True, classification="ALL"
                    ),
                )
                assert buy1.side == "BUY"
                assert sell1.side == "SELL"
                assert buy2.side == "BUY"
                assert buy1.rows[0].roi_pct == buy2.rows[0].roi_pct
            finally:
                db_req.close()

        asyncio.run(run_concurrent())
    finally:
        stock_poller.universe = orig_uni
        app.dependency_overrides.clear()
