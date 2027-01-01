"""Daily EOD snapshot saving, startup candle backfill, and payload helpers for My Investments."""

from __future__ import annotations

import asyncio

from datetime import date, datetime, timedelta
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.calc import investment_pnl
from app.instruments import StockUniverse
from app.market_hours import IST, MARKET_CLOSE_TIME, NSE_HOLIDAYS
from app.models import Investment, InvestmentSnapshot, OptionRow, StockOptionRow
from app.upstox import fetch_daily_candles, fetch_ltp_batch


def is_trading_day(d: date) -> bool:
    """Return True if d is a weekday and not an NSE holiday."""
    return d.weekday() < 5 and d not in NSE_HOLIDAYS


def trading_dates_between(start_str: str, end_str: str) -> list[str]:
    """Return sorted YYYY-MM-DD trading dates in [start_str, end_str]."""
    try:
        start_d = date.fromisoformat(start_str[:10])
        end_d = date.fromisoformat(end_str[:10])
    except ValueError:
        return []
    if start_d > end_d:
        return []
    out: list[str] = []
    cur = start_d
    while cur <= end_d:
        if is_trading_day(cur):
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def last_completed_trading_day(now_ist: Optional[datetime] = None) -> str:
    """Return the most recent trading date whose 15:30 IST close has passed."""
    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    d = cur_dt.date()
    if is_trading_day(d) and cur_dt.time() >= MARKET_CLOSE_TIME:
        return d.isoformat()
    d -= timedelta(days=1)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d.isoformat()


def upsert_investment_snapshot(
    db: Session,
    inv: Investment,
    snap_date: str,
    stock_price: Optional[float],
    option_price: Optional[float],
) -> InvestmentSnapshot:
    """Insert or update the single snapshot row for (investment_id, date)."""
    pnl, pnl_pct = investment_pnl(
        inv.side,
        inv.entry_price,
        option_price,
        inv.lots,
        inv.lot_size,
        inv.margin,
    )
    existing = db.execute(
        select(InvestmentSnapshot).where(
            InvestmentSnapshot.investment_id == inv.id,
            InvestmentSnapshot.date == snap_date,
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.stock_price = stock_price
        existing.option_price = option_price
        existing.pnl = pnl
        existing.pnl_pct = pnl_pct
        return existing

    snap = InvestmentSnapshot(
        investment_id=inv.id,
        date=snap_date,
        stock_price=stock_price,
        option_price=option_price,
        pnl=pnl,
        pnl_pct=pnl_pct,
    )
    db.add(snap)
    db.flush()
    return snap


def recompute_investment_snapshots(db: Session, inv: Investment) -> None:
    """Recompute pnl and pnl_pct for all existing snapshots of an investment."""
    snaps = db.execute(
        select(InvestmentSnapshot).where(InvestmentSnapshot.investment_id == inv.id)
    ).scalars().all()
    for s in snaps:
        pnl, pnl_pct = investment_pnl(
            inv.side,
            inv.entry_price,
            s.option_price,
            inv.lots,
            inv.lot_size,
            inv.margin,
        )
        s.pnl = pnl
        s.pnl_pct = pnl_pct


def resolve_instrument_keys(
    db: Session,
    universe: Optional[StockUniverse],
    symbol: str,
    expiry: str,
    strike: float,
    option_type: str,
) -> tuple[Optional[str], Optional[str]]:
    """Return (underlying_eq_key, option_instrument_key) from universe or DB."""
    sym = symbol.strip().upper()
    opt_t = option_type.strip().upper()
    eq_key: Optional[str] = None
    opt_key: Optional[str] = None

    if universe is not None and sym in universe.stocks:
        entry = universe.stocks[sym]
        eq_key = entry.eq_instrument_key or None
        for c in entry.contracts_by_expiry.get(expiry, []):
            if abs(c.strike - strike) < 1e-6 and c.option_type == opt_t:
                opt_key = c.instrument_key
                break

    if opt_key is None:
        row = db.execute(
            select(StockOptionRow).where(
                StockOptionRow.symbol == sym,
                StockOptionRow.expiry == expiry,
                StockOptionRow.strike == strike,
                StockOptionRow.option_type == opt_t,
            )
        ).scalar_one_or_none()
        if row is not None and row.instrument_key:
            opt_key = row.instrument_key

    if opt_key is None and sym == "NIFTY":
        nrow = db.execute(
            select(OptionRow).where(
                OptionRow.expiry == expiry,
                OptionRow.strike == strike,
                OptionRow.option_type == opt_t,
            )
        ).scalar_one_or_none()
        if nrow is not None and nrow.instrument_key:
            opt_key = nrow.instrument_key

    return eq_key, opt_key


def _db_fallback_prices_for_today(
    db: Session,
    inv: Investment,
    today_str: str,
) -> tuple[Optional[float], Optional[float]]:
    """Read today's spot and option LTP from local DB only if updated today in IST."""
    sym = inv.symbol.strip().upper()
    if sym == "NIFTY":
        nrow = db.execute(
            select(OptionRow).where(
                OptionRow.expiry == inv.expiry,
                OptionRow.strike == inv.strike,
                OptionRow.option_type == inv.option_type,
            )
        ).scalar_one_or_none()
        if nrow is not None and nrow.updated_at is not None:
            if nrow.updated_at.astimezone(IST).date().isoformat() == today_str:
                return nrow.nifty_spot, nrow.ltp
        return None, None

    srow = db.execute(
        select(StockOptionRow).where(
            StockOptionRow.symbol == sym,
            StockOptionRow.expiry == inv.expiry,
            StockOptionRow.strike == inv.strike,
            StockOptionRow.option_type == inv.option_type,
        )
    ).scalar_one_or_none()
    if srow is not None and srow.updated_at is not None:
        if srow.updated_at.astimezone(IST).date().isoformat() == today_str:
            return srow.spot_price, srow.ltp
    return None, None


def expire_past_investments(db: Session, today_str: str) -> int:
    """Mark OPEN investments whose expiry < today_str as EXPIRED. Returns count updated."""
    open_invs = db.execute(
        select(Investment).where(Investment.status == "OPEN")
    ).scalars().all()
    changed = 0
    for inv in open_invs:
        if inv.expiry < today_str:
            inv.status = "EXPIRED"
            changed += 1
    return changed


async def save_daily_snapshots_after_close(
    db: Session,
    universe: Optional[StockUniverse],
    now_ist: Optional[datetime] = None,
    token: Optional[str] = None,
) -> int:
    """After 15:30 IST on trading days, save one snapshot per OPEN investment for today."""
    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    today_str = cur_dt.date().isoformat()
    expire_past_investments(db, today_str)

    if not is_trading_day(cur_dt.date()) or cur_dt.time() < MARKET_CLOSE_TIME:
        db.commit()
        return 0

    open_invs = db.execute(
        select(Investment).where(Investment.status == "OPEN")
    ).scalars().all()

    saved = 0
    for inv in open_invs:
        if today_str < inv.entry_date or today_str > inv.expiry:
            continue
        existing = db.execute(
            select(InvestmentSnapshot).where(
                InvestmentSnapshot.investment_id == inv.id,
                InvestmentSnapshot.date == today_str,
            )
        ).scalar_one_or_none()
        if existing is not None:
            continue

        stock_price: Optional[float] = None
        option_price: Optional[float] = None
        eq_key, opt_key = resolve_instrument_keys(
            db, universe, inv.symbol, inv.expiry, inv.strike, inv.option_type
        )
        if token and (eq_key or opt_key):
            keys = [k for k in (eq_key, opt_key) if k]
            try:
                ltps = await fetch_ltp_batch(token, keys)
                if eq_key:
                    stock_price = ltps.get(eq_key)
                if opt_key:
                    option_price = ltps.get(opt_key)
            except Exception:
                pass

        if stock_price is None or option_price is None:
            fb_spot, fb_opt = _db_fallback_prices_for_today(db, inv, today_str)
            if stock_price is None:
                stock_price = fb_spot
            if option_price is None:
                option_price = fb_opt

        upsert_investment_snapshot(db, inv, today_str, stock_price, option_price)
        saved += 1

    db.commit()
    return saved


async def _backfill_missed_snapshots(
    db: Session,
    universe: Optional[StockUniverse],
    now_ist: Optional[datetime] = None,
    token: Optional[str] = None,
) -> int:
    """Fill missed trading days from Upstox daily candles (never guess missing data)."""
    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    today_str = cur_dt.date().isoformat()
    expire_past_investments(db, today_str)
    last_close_str = last_completed_trading_day(cur_dt)

    invs = db.execute(select(Investment)).scalars().all()
    created = 0
    for inv in invs:
        end_bound = min(last_close_str, inv.expiry)
        if inv.status == "CLOSED" and inv.exit_date:
            end_bound = min(end_bound, inv.exit_date)
        if inv.entry_date > end_bound:
            continue

        expected_dates = trading_dates_between(inv.entry_date, end_bound)
        if not expected_dates:
            continue

        saved = {
            row.date: row
            for row in db.execute(select(InvestmentSnapshot).where(InvestmentSnapshot.investment_id == inv.id)).scalars()
        }
        # A day with a price still blank is fetched again
        existing_dates = {
            d for d, row in saved.items()
            if row.stock_price is not None and (row.option_price is not None or not (True))
        }
        missing_dates = [d for d in expected_dates if d not in existing_dates]
        if not missing_dates:
            continue

        stock_candles: dict[str, float] = {}
        opt_candles: dict[str, float] = {}
        eq_key, opt_key = resolve_instrument_keys(
            db, universe, inv.symbol, inv.expiry, inv.strike, inv.option_type
        )
        db.commit()  # hold no transaction while waiting on Upstox
        if token:
            from_d = missing_dates[0]
            to_d = missing_dates[-1]
            if eq_key:
                stock_candles = await fetch_daily_candles(token, eq_key, from_d, to_d)
            if opt_key:
                opt_candles = await fetch_daily_candles(token, opt_key, from_d, to_d)

        for d in missing_dates:
            s_px = stock_candles.get(d)
            o_px = opt_candles.get(d)
            if inv.status == "CLOSED" and inv.exit_date == d and inv.exit_price is not None:
                o_px = inv.exit_price
            old_row = saved.get(d)
            if old_row is not None:
                s_px = s_px if s_px is not None else old_row.stock_price
                o_px = o_px if o_px is not None else old_row.option_price
            if old_row is None:
                created += 1
            upsert_investment_snapshot(db, inv, d, s_px, o_px)

    db.commit()
    return created


def _days_left(expiry_str: str, status: str, today_d: date) -> Optional[int]:
    if status != "OPEN":
        return 0
    try:
        exp_d = date.fromisoformat(expiry_str[:10])
    except ValueError:
        return None
    return max(0, (exp_d - today_d).days)


def serialize_investments_payload(
    db: Session,
    now_ist: Optional[datetime] = None,
) -> dict[str, Any]:
    """Return all investments and their daily snapshots for /api/investments."""
    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    today_d = cur_dt.date()
    today_str = today_d.isoformat()
    if expire_past_investments(db, today_str) > 0:
        db.commit()

    invs = db.execute(
        select(Investment).order_by(Investment.status.asc(), Investment.id.desc())
    ).scalars().all()
    snaps = db.execute(
        select(InvestmentSnapshot).order_by(InvestmentSnapshot.date.asc())
    ).scalars().all()

    snaps_by_inv: dict[int, list[dict[str, Any]]] = {inv.id: [] for inv in invs}
    for s in snaps:
        if s.investment_id not in snaps_by_inv:
            continue
        snaps_by_inv[s.investment_id].append(
            {
                "id": s.id,
                "investment_id": s.investment_id,
                "date": s.date,
                "stock_price": s.stock_price,
                "option_price": s.option_price,
                "pnl": s.pnl,
                "pnl_pct": s.pnl_pct,
            }
        )

    items: list[dict[str, Any]] = []
    for inv in invs:
        inv_snaps = snaps_by_inv.get(inv.id, [])
        latest = inv_snaps[-1] if inv_snaps else None

        current_price = latest["option_price"] if latest else None
        current_stock_price = latest["stock_price"] if latest else None
        current_pnl = latest["pnl"] if latest else None
        current_pnl_pct = latest["pnl_pct"] if latest else None
        current_date = latest["date"] if latest else None

        if inv.status == "CLOSED" and inv.exit_price is not None:
            current_price = inv.exit_price
            current_date = inv.exit_date or current_date
            current_pnl, current_pnl_pct = investment_pnl(
                inv.side,
                inv.entry_price,
                inv.exit_price,
                inv.lots,
                inv.lot_size,
                inv.margin,
            )
        elif inv.status == "EXPIRED":
            exp_snap = next((s for s in inv_snaps if s["date"] == inv.expiry), None)
            if exp_snap is not None and exp_snap["stock_price"] is not None:
                exp_close = float(exp_snap["stock_price"])
                settlement = (
                    max(exp_close - inv.strike, 0.0)
                    if inv.option_type == "CE"
                    else max(inv.strike - exp_close, 0.0)
                )
                current_price = round(settlement, 2)
                current_stock_price = exp_close
                current_date = inv.expiry
                current_pnl, current_pnl_pct = investment_pnl(
                    inv.side,
                    inv.entry_price,
                    settlement,
                    inv.lots,
                    inv.lot_size,
                    inv.margin,
                )
            else:
                current_price = None
                current_pnl = None
                current_pnl_pct = None
                current_date = inv.expiry

        items.append(
            {
                "id": inv.id,
                "symbol": inv.symbol,
                "expiry": inv.expiry,
                "strike": inv.strike,
                "option_type": inv.option_type,
                "side": inv.side,
                "entry_date": inv.entry_date,
                "entry_price": inv.entry_price,
                "lots": inv.lots,
                "lot_size": inv.lot_size,
                "margin": inv.margin,
                "note": inv.note or "",
                "status": inv.status,
                "exit_date": inv.exit_date,
                "exit_price": inv.exit_price,
                "days_left": _days_left(inv.expiry, inv.status, today_d),
                "current_date": current_date,
                "current_stock_price": current_stock_price,
                "current_price": current_price,
                "current_pnl": current_pnl,
                "current_pnl_pct": current_pnl_pct,
            }
        )

    return {
        "investments": items,
        "snapshots": {str(k): v for k, v in snaps_by_inv.items()},
    }


_backfill_lock: Optional[tuple] = None


async def backfill_missed_snapshots(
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
        return await _backfill_missed_snapshots(db, universe, now_ist=now_ist, token=token)
