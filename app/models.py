"""SQLAlchemy ORM models for OptionRow and Trade."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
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
    oi: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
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
    oi: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    volume: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    last_trade_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    ltp_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="manual")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Investment(Base):
    """Stores a recorded option position in My Investments (records only, no order placement)."""

    __tablename__ = "investments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    expiry: Mapped[str] = mapped_column(String(32), index=True)
    strike: Mapped[float] = mapped_column(Float)
    option_type: Mapped[str] = mapped_column(String(4))  # "CE" or "PE"
    side: Mapped[str] = mapped_column(String(8), default="BUY")  # "BUY" or "SELL"
    entry_date: Mapped[str] = mapped_column(String(16))  # "YYYY-MM-DD"
    entry_price: Mapped[float] = mapped_column(Float)
    lots: Mapped[int] = mapped_column(Integer, default=1)
    lot_size: Mapped[int] = mapped_column(Integer)
    margin: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # used for SELL
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="OPEN")  # "OPEN" | "CLOSED" | "EXPIRED"
    exit_date: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    exit_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class InvestmentSnapshot(Base):
    """Stores one daily EOD/recorded snapshot per investment per date."""

    __tablename__ = "investment_snapshots"
    __table_args__ = (
        UniqueConstraint("investment_id", "date", name="uq_investment_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    investment_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("investments.id", ondelete="CASCADE"), index=True
    )
    date: Mapped[str] = mapped_column(String(16), index=True)  # "YYYY-MM-DD"
    stock_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    option_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    pnl: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    pnl_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class HistoricalOptionBar(Base):
    """Cached daily V3 candle close + volume for an option contract and its underlying."""

    __tablename__ = "historical_option_bars"
    __table_args__ = (
        UniqueConstraint(
            "symbol", "expiry", "strike", "option_type", "trade_date",
            name="uq_hist_contract_date",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    expiry: Mapped[str] = mapped_column(String(32), index=True)
    strike: Mapped[float] = mapped_column(Float, index=True)
    option_type: Mapped[str] = mapped_column(String(4), index=True)
    trade_date: Mapped[str] = mapped_column(String(16), index=True)
    stock_close: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    option_close: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    volume: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    instrument_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class SellMarginSnapshot(Base):
    """Daily saved SELL margin per contract and date (with fetch timestamp)."""

    __tablename__ = "sell_margin_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "symbol", "expiry", "strike", "option_type", "margin_date",
            name="uq_sell_margin_contract_date",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    expiry: Mapped[str] = mapped_column(String(32), index=True)
    strike: Mapped[float] = mapped_column(Float, index=True)
    option_type: Mapped[str] = mapped_column(String(4), index=True)
    margin_date: Mapped[str] = mapped_column(String(16), index=True)
    margin: Mapped[float] = mapped_column(Float)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Watchlist(Base):
    """Named watchlist (e.g. Default, Momentum)."""

    __tablename__ = "watchlists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class WatchlistItem(Base):
    """Watched stock or option contract belonging to a named watchlist."""

    __tablename__ = "watchlist_items"
    __table_args__ = (
        UniqueConstraint(
            "watchlist_id",
            "item_type",
            "symbol",
            "expiry",
            "strike",
            "option_type",
            name="uq_watchlist_item",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    watchlist_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("watchlists.id", ondelete="CASCADE"), index=True
    )
    item_type: Mapped[str] = mapped_column(String(16), default="CONTRACT")  # "STOCK" | "CONTRACT"
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    expiry: Mapped[str] = mapped_column(String(32), default="")  # "" for STOCK
    strike: Mapped[float] = mapped_column(Float, default=0.0)  # 0.0 for STOCK
    option_type: Mapped[str] = mapped_column(String(4), default="")  # "" for STOCK
    added_date: Mapped[str] = mapped_column(String(16))
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")  # "ACTIVE" | "EXPIRED"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class WatchlistSnapshot(Base):
    """Daily EOD snapshot for a watchlist item (one row per item per date)."""

    __tablename__ = "watchlist_snapshots"
    __table_args__ = (
        UniqueConstraint("watchlist_item_id", "date", name="uq_watchlist_item_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    watchlist_item_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("watchlist_items.id", ondelete="CASCADE"), index=True
    )
    date: Mapped[str] = mapped_column(String(16), index=True)
    stock_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    option_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class AlertRule(Base):
    """Editable per-item alert rule for an investment or watchlist item."""

    __tablename__ = "alert_rules"
    __table_args__ = (
        UniqueConstraint("item_kind", "item_id", name="uq_alert_rule_item"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    item_kind: Mapped[str] = mapped_column(String(16), index=True)  # "INVESTMENT" | "WATCHLIST"
    item_id: Mapped[int] = mapped_column(Integer, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    loss_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True, default=20.0)
    price_source: Mapped[str] = mapped_column(String(16), default="OPTION")  # "OPTION" | "STOCK"
    target_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    stop_loss_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    expiry_days: Mapped[int] = mapped_column(Integer, default=3)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class AlertEvent(Base):
    """Persisted alert crossing log (one row per crossing; prevents repeats after restart)."""

    __tablename__ = "alert_events"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_alert_dedupe_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    rule_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    item_kind: Mapped[str] = mapped_column(String(16), index=True)  # "INVESTMENT" | "WATCHLIST" | "SYSTEM"
    item_id: Mapped[int] = mapped_column(Integer, default=0)
    event_type: Mapped[str] = mapped_column(String(32))  # LOSS_PCT | TARGET_HIT | STOP_LOSS | EXPIRY_SOON | DATA_FAILED
    dedupe_key: Mapped[str] = mapped_column(String(128), index=True)
    message: Mapped[str] = mapped_column(Text)
    delivery_status: Mapped[str] = mapped_column(String(24), default="PENDING")  # PENDING | SENT | FAILED
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ProcessedWebhookMessage(Base):
    """Tracks processed WAHA webhook message IDs to ignore duplicates."""

    __tablename__ = "processed_webhook_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    message_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class PendingChatAction(Base):
    """Stores a proposed alert-rule change awaiting explicit 'YES' confirmation."""

    __tablename__ = "pending_chat_actions"

    channel_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    action_type: Mapped[str] = mapped_column(String(32))
    payload_json: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

