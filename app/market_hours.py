"""IST market hours helper (Mon-Fri, 09:15 AM to 3:30 PM IST) with NSE holidays."""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Optional
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MARKET_OPEN_TIME = time(9, 15)
MARKET_CLOSE_TIME = time(15, 30)

# Major NSE F&O trading holidays (YYYY-MM-DD)
NSE_HOLIDAYS: set[date] = {
    date(2026, 1, 26),   # Republic Day
    date(2026, 3, 3),    # Holi
    date(2026, 3, 26),   # Shri Ram Navami
    date(2026, 3, 31),   # Shri Mahavir Jayanti
    date(2026, 4, 3),    # Good Friday
    date(2026, 4, 14),   # Dr. Baba Saheb Ambedkar Jayanti
    date(2026, 5, 1),    # Maharashtra Day
    date(2026, 8, 15),   # Independence Day
    date(2026, 10, 2),   # Mahatma Gandhi Jayanti
    date(2026, 10, 20),  # Dussehra
    date(2026, 11, 9),   # Diwali Laxmi Pujan
    date(2026, 12, 25),  # Christmas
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
