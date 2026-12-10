"""SQLAlchemy ORM models for OptionRow and Trade."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class OptionRow(Base):
    """Stores a single option contract snapshot (CE or PE) for a strike and expiry."""

    __tablename__ = "option_rows"
    __table_args__ = (
        UniqueConstraint("expiry", "strike", "option_type", name="uq_expiry_strike_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    expiry: Mapped[str] = mapped_column(String(32), index=True)
    strike: Mapped[float] = mapped_column(Float, index=True)
    option_type: Mapped[str] = mapped_column(String(4), index=True)  # "CE" or "PE"
    ltp: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    oi: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    nifty_spot: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    instrument_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="manual")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Trade(Base):
    """Stores a personal option trade in the trade journal."""

    __tablename__ = "trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    expiry: Mapped[str] = mapped_column(String(32), index=True)
    strike: Mapped[float] = mapped_column(Float)
    option_type: Mapped[str] = mapped_column(String(4))  # "CE" or "PE"
    side: Mapped[str] = mapped_column(String(8), default="BUY")  # "BUY" or "SELL"
    entry_price: Mapped[float] = mapped_column(Float)
    lots: Mapped[int] = mapped_column(Integer, default=1)
    lot_size: Mapped[int] = mapped_column(Integer, default=65)
    exit_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="OPEN")  # "OPEN" or "CLOSED"
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class AppSetting(Base):
    """Simple key-value store for daily Upstox access token and app state."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class StockOptionRow(Base):
    """Stores an option contract snapshot for any F&O stock or index."""

    __tablename__ = "stock_option_rows"
    __table_args__ = (
        UniqueConstraint("symbol", "expiry", "strike", "option_type", name="uq_stock_expiry_strike_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    expiry: Mapped[str] = mapped_column(String(32), index=True)
    strike: Mapped[float] = mapped_column(Float, index=True)
    option_type: Mapped[str] = mapped_column(String(4), index=True)
    ltp: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    spot_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    lot_size: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    instrument_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    oi: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    volume: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_trade_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="manual")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

