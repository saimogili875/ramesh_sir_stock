"""IST market hours helper (Mon-Fri, 09:15 AM to 3:30 PM IST)."""

from __future__ import annotations

from datetime import datetime, time
from typing import Optional
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MARKET_OPEN_TIME = time(9, 15)
MARKET_CLOSE_TIME = time(15, 30)


def is_market_open(now: Optional[datetime] = None) -> bool:
    """Return True if Indian equity/F&O market is currently open."""
    current = now.astimezone(IST) if now is not None else datetime.now(IST)
    if current.weekday() >= 5:  # Saturday=5, Sunday=6
        return False
    return MARKET_OPEN_TIME <= current.time() <= MARKET_CLOSE_TIME


def market_status_label(now: Optional[datetime] = None) -> str:
    """Return human-readable market status label."""
    return "Market Open" if is_market_open(now) else "Market Closed"
