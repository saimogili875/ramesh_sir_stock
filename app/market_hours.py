"""IST market hours helper (Mon-Fri, 09:15 AM to 3:30 PM IST) with NSE holidays."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MARKET_OPEN_TIME = time(9, 15)
MARKET_CLOSE_TIME = time(15, 30)

# Official NSE Equity Derivatives (F&O) trading holidays for 2026
# (Circular NSE/FAOP/71777, Ref 212/2025). 2027 official circular not yet published.
NSE_HOLIDAYS: set[date] = {
    date(2026, 1, 26),   # Republic Day
    date(2026, 3, 3),    # Holi
    date(2026, 3, 26),   # Shri Ram Navami
    date(2026, 3, 31),   # Shri Mahavir Jayanti
    date(2026, 4, 3),    # Good Friday
    date(2026, 4, 14),   # Dr. Baba Saheb Ambedkar Jayanti
    date(2026, 5, 1),    # Maharashtra Day
    date(2026, 5, 28),   # Bakri Id
    date(2026, 6, 26),   # Muharram
    date(2026, 9, 14),   # Ganesh Chaturthi
    date(2026, 10, 2),   # Mahatma Gandhi Jayanti
    date(2026, 10, 20),  # Dussehra
    date(2026, 11, 10),  # Diwali-Balipratipada
    date(2026, 11, 24),  # Prakash Gurpurb Sri Guru Nanak Dev
    date(2026, 12, 25),  # Christmas
    date(2027, 1, 26),  # Republic Day
    date(2027, 3, 10),  # Id-Ul-Fitr
    date(2027, 3, 22),  # Holi
    date(2027, 3, 26),  # Good Friday
    date(2027, 4, 14),  # Ambedkar Jayanti
    date(2027, 4, 15),  # Shri Ram Navami
    date(2027, 4, 19),  # Shri Mahavir Jayanti
    date(2027, 5, 17),  # Bakri Id
    date(2027, 6, 16),  # Muharram
    date(2027, 10, 29),  # Diwali Laxmi Pujan
}


def is_market_open(now: Optional[datetime] = None) -> bool:
    """Return True if Indian equity/F&O market is currently open."""
    current = now.astimezone(IST) if now is not None else datetime.now(IST)
    if current.weekday() >= 5:  # Saturday=5, Sunday=6
        return False
    if current.date() in NSE_HOLIDAYS:
        return False
    return MARKET_OPEN_TIME <= current.time() <= MARKET_CLOSE_TIME


def market_status_label(now: Optional[datetime] = None) -> str:
    """Return human-readable market status label."""
    return "Market Open" if is_market_open(now) else "Market Closed"


def is_trading_day(d: date) -> bool:
    """Return True if d is a Mon-Fri NSE F&O trading day."""
    return d.weekday() < 5 and d not in NSE_HOLIDAYS


def last_trading_session_date(now: Optional[datetime] = None) -> date:
    """Return the most recent NSE trading session date (today if >= close, else prior trading day)."""
    current = (
        (now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now).astimezone(IST)
        if now is not None
        else datetime.now(IST)
    )
    d = current.date()
    if is_trading_day(d) and current.time() >= MARKET_OPEN_TIME:
        return d
    d = d - timedelta(days=1)
    while not is_trading_day(d):
        d = d - timedelta(days=1)
    return d


def is_price_old(
    updated_at: datetime,
    now: Optional[datetime] = None,
    stale_minutes: int = 15,
) -> bool:
    """Return True if saved price is old.

    - During market hours: old if from an earlier date or older than stale_minutes (default 15).
    - When market is closed: prices from the last trading session are NOT old; older sessions stay old.
    """
    now_utc = (
        (now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc))
        if now is not None
        else datetime.now(timezone.utc)
    )
    upd_utc = (
        updated_at.replace(tzinfo=timezone.utc)
        if updated_at.tzinfo is None
        else updated_at.astimezone(timezone.utc)
    )
    now_ist = now_utc.astimezone(IST)
    upd_ist = upd_utc.astimezone(IST)

    if is_market_open(now_ist):
        if upd_ist.date() < now_ist.date():
            return True
        limit_min = stale_minutes if stale_minutes > 0 else 15
        return (now_utc - upd_utc) > timedelta(minutes=limit_min)

    last_sess = last_trading_session_date(now_ist)
    return upd_ist.date() < last_sess
