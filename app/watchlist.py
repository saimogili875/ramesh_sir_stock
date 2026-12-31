"""Watchlist management, daily EOD snapshots, and candle backfill."""

from __future__ import annotations

import asyncio

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.instruments import StockUniverse
from app.investments import (
    is_trading_day,
    last_completed_trading_day,
    resolve_instrument_keys,
    trading_dates_between,
)
from app.market_hours import IST, MARKET_CLOSE_TIME
from app.models import OptionRow, StockOptionRow, Watchlist, WatchlistItem, WatchlistSnapshot
from app.upstox import fetch_daily_candles, fetch_ltp_batch, get_upstox_call_stats


def ensure_default_watchlist(db: Session) -> Watchlist:
    """Return the 'Default' watchlist, creating it if missing."""
    wl = db.execute(select(Watchlist).where(Watchlist.name == "Default")).scalar_one_or_none()
    if wl is None:
        wl = Watchlist(name="Default")
        db.add(wl)
        db.flush()
    return wl


def get_or_create_watchlist(db: Session, name: str) -> Watchlist:
    clean = name.strip() or "Default"
    wl = db.execute(select(Watchlist).where(Watchlist.name == clean)).scalar_one_or_none()
    if wl is None:
        wl = Watchlist(name=clean)
        db.add(wl)
        db.flush()
    return wl


def _normalize_item_fields(
    item_type: str,
    symbol: str,
    expiry: str = "",
    strike: float = 0.0,
    option_type: str = "",
) -> tuple[str, str, str, float, str]:
    itype = item_type.strip().upper()
    sym = symbol.strip().upper()
    if itype == "STOCK":
        return "STOCK", sym, "", 0.0, ""
    return "CONTRACT", sym, expiry.strip()[:10], float(strike), option_type.strip().upper()


def toggle_star_item(
    db: Session,
    watchlist_name: str,
    item_type: str,
    symbol: str,
    expiry: str = "",
    strike: float = 0.0,
    option_type: str = "",
    now_ist: Optional[datetime] = None,
) -> bool:
    """Toggle star on a stock or contract. Returns True if now starred, False if removed."""
    wl = get_or_create_watchlist(db, watchlist_name)
    itype, sym, exp, k, opt_t = _normalize_item_fields(item_type, symbol, expiry, strike, option_type)
    existing = db.execute(
        select(WatchlistItem).where(
            WatchlistItem.watchlist_id == wl.id,
            WatchlistItem.item_type == itype,
            WatchlistItem.symbol == sym,
            WatchlistItem.expiry == exp,
            WatchlistItem.strike == k,
            WatchlistItem.option_type == opt_t,
        )
    ).scalar_one_or_none()
    if existing is not None:
        snaps = db.execute(
            select(WatchlistSnapshot).where(WatchlistSnapshot.watchlist_item_id == existing.id)
        ).scalars().all()
        for s in snaps:
            db.delete(s)
        db.delete(existing)
        db.commit()
        return False

    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    item = WatchlistItem(
        watchlist_id=wl.id,
        item_type=itype,
        symbol=sym,
        expiry=exp,
        strike=k,
        option_type=opt_t,
        added_date=cur_dt.date().isoformat(),
        status="ACTIVE",
    )
    db.add(item)
    db.commit()
    return True


def upsert_watchlist_snapshot(
    db: Session,
    item: WatchlistItem,
    snap_date: str,
    stock_price: Optional[float],
    option_price: Optional[float],
) -> WatchlistSnapshot:
    """Insert or update the single daily snapshot for (watchlist_item_id, date)."""
    existing = db.execute(
        select(WatchlistSnapshot).where(
            WatchlistSnapshot.watchlist_item_id == item.id,
            WatchlistSnapshot.date == snap_date,
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.stock_price = stock_price
        existing.option_price = option_price
        return existing

    snap = WatchlistSnapshot(
        watchlist_item_id=item.id,
        date=snap_date,
        stock_price=stock_price,
        option_price=option_price,
    )
    db.add(snap)
    db.flush()
    return snap


def expire_past_watchlist_items(db: Session, today_str: str) -> int:
    active_contracts = db.execute(
        select(WatchlistItem).where(
            WatchlistItem.status == "ACTIVE",
            WatchlistItem.item_type == "CONTRACT",
        )
    ).scalars().all()
    changed = 0
    for item in active_contracts:
        if item.expiry and item.expiry < today_str:
            item.status = "EXPIRED"
            changed += 1
    return changed


def _db_fallback_for_watchlist_today(
    db: Session,
    item: WatchlistItem,
    today_str: str,
) -> tuple[Optional[float], Optional[float]]:
    if item.item_type == "STOCK":
        srow = db.execute(
            select(StockOptionRow)
            .where(StockOptionRow.symbol == item.symbol, StockOptionRow.spot_price.is_not(None))
            .limit(1)
        ).scalar_one_or_none()
        if srow is not None and srow.updated_at is not None:
            if srow.updated_at.astimezone(IST).date().isoformat() == today_str:
                return srow.spot_price, None
        return None, None

    if item.symbol == "NIFTY":
        nrow = db.execute(
            select(OptionRow).where(
                OptionRow.expiry == item.expiry,
                OptionRow.strike == item.strike,
                OptionRow.option_type == item.option_type,
            )
        ).scalar_one_or_none()
        if nrow is not None and nrow.updated_at is not None:
            if nrow.updated_at.astimezone(IST).date().isoformat() == today_str:
                return nrow.nifty_spot, nrow.ltp
        return None, None

    srow = db.execute(
        select(StockOptionRow).where(
            StockOptionRow.symbol == item.symbol,
            StockOptionRow.expiry == item.expiry,
            StockOptionRow.strike == item.strike,
            StockOptionRow.option_type == item.option_type,
        )
    ).scalar_one_or_none()
    if srow is not None and srow.updated_at is not None:
        if srow.updated_at.astimezone(IST).date().isoformat() == today_str:
            return srow.spot_price, srow.ltp
    return None, None


async def save_watchlist_snapshots_after_close(
    db: Session,
    universe: Optional[StockUniverse],
    now_ist: Optional[datetime] = None,
    token: Optional[str] = None,
) -> int:
    """After 15:30 IST on trading days, save one snapshot per ACTIVE watchlist item."""
    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    today_str = cur_dt.date().isoformat()
    expire_past_watchlist_items(db, today_str)

    if not is_trading_day(cur_dt.date()) or cur_dt.time() < MARKET_CLOSE_TIME:
        db.commit()
        return 0

    items = db.execute(
        select(WatchlistItem).where(WatchlistItem.status == "ACTIVE")
    ).scalars().all()

    pending: list[WatchlistItem] = []
    keys_needed: set[str] = set()
    item_keys: dict[int, tuple[Optional[str], Optional[str]]] = {}

    for item in items:
        if today_str < item.added_date:
            continue
        if item.item_type == "CONTRACT" and item.expiry and today_str > item.expiry:
            continue
        existing = db.execute(
            select(WatchlistSnapshot).where(
                WatchlistSnapshot.watchlist_item_id == item.id,
                WatchlistSnapshot.date == today_str,
            )
        ).scalar_one_or_none()
        if existing is not None:
            continue
        pending.append(item)
        if item.item_type == "STOCK":
            eq_key = (
                universe.stocks[item.symbol].eq_instrument_key
                if (universe is not None and item.symbol in universe.stocks)
                else None
            )
            opt_key = None
        else:
            eq_key, opt_key = resolve_instrument_keys(
                db, universe, item.symbol, item.expiry, item.strike, item.option_type
            )
        item_keys[item.id] = (eq_key, opt_key)
        if eq_key:
            keys_needed.add(eq_key)
        if opt_key:
            keys_needed.add(opt_key)

    db.commit()  # hold no transaction while waiting on Upstox
    ltps: dict[str, float] = {}
    if token and keys_needed and get_upstox_call_stats()["calls_last_30m"] < settings.max_calls_per_30min:
        key_list = sorted(keys_needed)
        for i in range(0, len(key_list), 200):
            try:
                batch_res = await fetch_ltp_batch(token, key_list[i : i + 200])
                ltps.update(batch_res)
            except Exception:
                break

    saved = 0
    for item in pending:
        eq_key, opt_key = item_keys.get(item.id, (None, None))
        s_px = ltps.get(eq_key) if eq_key else None
        o_px = ltps.get(opt_key) if opt_key else None
        if s_px is None or (item.item_type == "CONTRACT" and o_px is None):
            fb_s, fb_o = _db_fallback_for_watchlist_today(db, item, today_str)
            if s_px is None:
                s_px = fb_s
            if item.item_type == "CONTRACT" and o_px is None:
                o_px = fb_o
        upsert_watchlist_snapshot(db, item, today_str, s_px, o_px if item.item_type == "CONTRACT" else None)
        saved += 1

    db.commit()
    return saved


async def _backfill_watchlist_snapshots(
    db: Session,
    universe: Optional[StockUniverse],
    now_ist: Optional[datetime] = None,
    token: Optional[str] = None,
) -> int:
    """Fill missed trading days for watchlist items from Upstox daily candles (never guess)."""
    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    today_str = cur_dt.date().isoformat()
    expire_past_watchlist_items(db, today_str)
    last_close_str = last_completed_trading_day(cur_dt)

    items = db.execute(select(WatchlistItem)).scalars().all()
    created = 0
    for item in items:
        end_bound = last_close_str
        if item.item_type == "CONTRACT" and item.expiry:
            end_bound = min(end_bound, item.expiry)
        if item.added_date > end_bound:
            continue

        expected_dates = trading_dates_between(item.added_date, end_bound)
        if not expected_dates:
            continue
        saved = {
            row.date: row
            for row in db.execute(select(WatchlistSnapshot).where(WatchlistSnapshot.watchlist_item_id == item.id)).scalars()
        }
        # A day with a price still blank is fetched again
        existing_dates = {
            d for d, row in saved.items()
            if row.stock_price is not None and (row.option_price is not None or not (item.item_type == "CONTRACT"))
        }
        missing_dates = [d for d in expected_dates if d not in existing_dates]
        if not missing_dates:
            continue

        stock_candles: dict[str, float] = {}
        opt_candles: dict[str, float] = {}
        if item.item_type == "STOCK":
            eq_key = (
                universe.stocks[item.symbol].eq_instrument_key
                if (universe is not None and item.symbol in universe.stocks)
                else None
            )
            opt_key = None
        else:
            eq_key, opt_key = resolve_instrument_keys(
                db, universe, item.symbol, item.expiry, item.strike, item.option_type
            )

        db.commit()  # hold no transaction while waiting on Upstox
        if token and get_upstox_call_stats()["calls_last_30m"] < settings.max_calls_per_30min:
            from_d = missing_dates[0]
            to_d = missing_dates[-1]
            if eq_key:
                stock_candles = await fetch_daily_candles(token, eq_key, from_d, to_d)
            if opt_key:
                opt_candles = await fetch_daily_candles(token, opt_key, from_d, to_d)

        for d in missing_dates:
            s_px = stock_candles.get(d)
            o_px = opt_candles.get(d) if item.item_type == "CONTRACT" else None
            old_row = saved.get(d)
            if old_row is not None:
                s_px = s_px if s_px is not None else old_row.stock_price
                o_px = o_px if o_px is not None else old_row.option_price
            if old_row is None:
                created += 1
            upsert_watchlist_snapshot(db, item, d, s_px, o_px)

    db.commit()
    return created


def serialize_watchlist_payload(
    db: Session,
    now_ist: Optional[datetime] = None,
) -> dict[str, Any]:
    """Return watchlists, items, daily snapshots, and starred contract keys."""
    ensure_default_watchlist(db)
    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    today_str = cur_dt.date().isoformat()
    if expire_past_watchlist_items(db, today_str) > 0:
        db.commit()
    else:
        db.commit()

    lists = db.execute(select(Watchlist).order_by(Watchlist.id.asc())).scalars().all()
    items = db.execute(select(WatchlistItem).order_by(WatchlistItem.id.desc())).scalars().all()
    snaps = db.execute(select(WatchlistSnapshot).order_by(WatchlistSnapshot.date.asc())).scalars().all()

    wl_name_map = {w.id: w.name for w in lists}
    snaps_by_item: dict[int, list[dict[str, Any]]] = {it.id: [] for it in items}
    for s in snaps:
        if s.watchlist_item_id not in snaps_by_item:
            continue
        snaps_by_item[s.watchlist_item_id].append(
            {
                "id": s.id,
                "watchlist_item_id": s.watchlist_item_id,
                "date": s.date,
                "stock_price": s.stock_price,
                "option_price": s.option_price,
            }
        )

    out_items: list[dict[str, Any]] = []
    starred_keys: list[str] = []
    for it in items:
        it_snaps = snaps_by_item.get(it.id, [])
        latest = it_snaps[-1] if it_snaps else None
        prev = it_snaps[-2] if len(it_snaps) >= 2 else None

        day_change = None
        day_change_pct = None
        if latest and prev:
            cur_v = latest["option_price"] if it.item_type == "CONTRACT" else latest["stock_price"]
            prev_v = prev["option_price"] if it.item_type == "CONTRACT" else prev["stock_price"]
            if cur_v is not None and prev_v is not None and prev_v > 0:
                day_change = round(cur_v - prev_v, 2)
                day_change_pct = round((day_change / prev_v) * 100.0, 2)

        if it.item_type == "CONTRACT":
            starred_keys.append(f"{it.symbol}|{it.expiry}|{it.strike}|{it.option_type}")
        else:
            starred_keys.append(f"{it.symbol}|||")

        out_items.append(
            {
                "id": it.id,
                "watchlist_id": it.watchlist_id,
                "watchlist_name": wl_name_map.get(it.watchlist_id, "Default"),
                "item_type": it.item_type,
                "symbol": it.symbol,
                "expiry": it.expiry,
                "strike": it.strike,
                "option_type": it.option_type,
                "added_date": it.added_date,
                "note": it.note or "",
                "status": it.status,
                "current_date": latest["date"] if latest else None,
                "current_stock_price": latest["stock_price"] if latest else None,
                "current_price": latest["option_price"] if latest else None,
                "day_change": day_change,
                "day_change_pct": day_change_pct,
            }
        )

    return {
        "watchlists": [{"id": w.id, "name": w.name} for w in lists],
        "items": out_items,
        "snapshots": {str(k): v for k, v in snaps_by_item.items()},
        "starred_keys": sorted(set(starred_keys)),
    }


_backfill_lock: Optional[tuple] = None


async def backfill_watchlist_snapshots(
    db: Session,
    universe: Optional[StockUniverse],
    now_ist: Optional[datetime] = None,
    token: Optional[str] = None,
) -> int:
    """Run one backfill at a time."""
    global _backfill_lock
    loop = asyncio.get_running_loop()
    if _backfill_lock is None or _backfill_lock[0] is not loop:
        _backfill_lock = (loop, asyncio.Lock())
    async with _backfill_lock[1]:
        return await _backfill_watchlist_snapshots(db, universe, now_ist=now_ist, token=token)
