"""Pydantic schemas for request validation and API responses."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_serializer, field_validator


class OptionRowIn(BaseModel):
    expiry: str = Field(..., min_length=1, max_length=32)
    strike: float = Field(..., gt=0)
    option_type: Literal["CE", "PE"]
    ltp: Optional[float] = Field(default=None, ge=0)
    oi: Optional[int] = Field(default=None, ge=0)
    nifty_spot: Optional[float] = Field(default=None, gt=0)
    instrument_key: Optional[str] = Field(default=None, max_length=64)

    @field_validator("option_type", mode="before")
    @classmethod
    def normalize_type(cls, value: str) -> str:
        return str(value).strip().upper()

    @field_validator("expiry", mode="before")
    @classmethod
    def strip_expiry(cls, value: str) -> str:
        return str(value).strip()


class OptionRowComputed(BaseModel):
    id: int
    expiry: str
    strike: float
    option_type: str
    ltp: Optional[float]
    oi: Optional[int]
    nifty_spot: Optional[float]
    source: str
    updated_at: datetime
    break_even: Optional[float]
    cost: Optional[float]
    value_at_target: Optional[float]
    roi_pct: Optional[float]
    profit: Optional[float]
    intrinsic: Optional[float]
    time_value: Optional[float]
    be_pct: Optional[float] = None
    margin: Optional[float] = None
    margin_source: str = "unavailable"
    classification: str = "NO DATA"
    no_data_reason: Optional[str] = None
    instrument_key: Optional[str] = None
    moneyness: Optional[str] = None
    is_atm: bool = False


class OptionsResponse(BaseModel):
    market_open: bool
    market_label: str
    lot_size: int
    be_min: float = 10.0
    be_max: Optional[float] = None
    roi_min: float = 6.0
    side: str = "BUY"
    sell_scenario: str = "flat"
    nifty_spot: Optional[float]
    atm_strike: Optional[float]
    target_nifty: Optional[float]
    selected_expiry: Optional[str]
    expiries: list[str]
    last_fetch_time: Optional[str] = None
    poll_seconds: float = 1.0
    counts: dict[str, int] = Field(default_factory=dict)
    rows: list[OptionRowComputed]


class TradeIn(BaseModel):
    expiry: str = Field(..., min_length=1, max_length=32)
    strike: float = Field(..., gt=0)
    option_type: Literal["CE", "PE"]
    side: Literal["BUY", "SELL"] = "BUY"
    entry_price: float = Field(..., ge=0)
    lots: int = Field(default=1, ge=1)
    lot_size: int = Field(default=65, ge=1)
    notes: Optional[str] = None

    @field_validator("option_type", "side", mode="before")
    @classmethod
    def upper_str(cls, value: str) -> str:
        return str(value).strip().upper()


class TradeCloseIn(BaseModel):
    exit_price: float = Field(..., ge=0)


class TradeOut(BaseModel):
    id: int
    expiry: str
    strike: float
    option_type: str
    side: str
    entry_price: float
    lots: int
    lot_size: int
    exit_price: Optional[float]
    status: str
    notes: Optional[str]
    created_at: datetime
    closed_at: Optional[datetime]
    pnl: Optional[float] = None


class StockOptionRowIn(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=32)
    expiry: str = Field(..., min_length=1, max_length=32)
    strike: float = Field(..., gt=0)
    option_type: Literal["CE", "PE"]
    ltp: Optional[float] = Field(default=None, ge=0)
    spot_price: Optional[float] = Field(default=None, gt=0)
    lot_size: Optional[int] = Field(default=None, ge=1)
    instrument_key: Optional[str] = Field(default=None, max_length=64)
    oi: Optional[int] = Field(default=None, ge=0)
    volume: Optional[int] = Field(default=None, ge=0)
    last_trade_time: Optional[datetime] = None

    @field_validator("symbol", "option_type", mode="before")
    @classmethod
    def upper_clean(cls, value: str) -> str:
        return str(value).strip().upper()

    @field_validator("expiry", mode="before")
    @classmethod
    def strip_stock_expiry(cls, value: str) -> str:
        return str(value).strip()


class StockOptionRowComputed(BaseModel):
    id: int
    symbol: str
    expiry: str
    strike: float
    option_type: str
    ltp: Optional[float]
    spot_price: Optional[float]
    lot_size: Optional[int]
    source: str
    updated_at: datetime
    break_even: Optional[float]
    be_pct: Optional[float]
    roi_pct: Optional[float]
    profit_at_target: Optional[float] = None
    margin: Optional[float]
    margin_source: str = "unavailable"
    classification: str
    price_quality: str = "OK"
    roi_warn: bool = False
    thin_edge: bool = False
    oi: Optional[int] = None
    volume: Optional[int] = None
    last_trade_time: Optional[str] = None
    est_charges: Optional[float] = None
    total_cost_with_charges: Optional[float] = None
    loss_if_worthless: Optional[float] = None
    net_profit: Optional[float] = None
    net_roi_pct: Optional[float] = None
    move_pct_used: Optional[float] = None
    no_data_reason: Optional[str] = None
    target_used: Optional[float] = None
    price_age_seconds: Optional[float] = None
    is_old: bool = False
    is_index: bool = False
    settlement_type: str = "physical"
    instrument_key: Optional[str] = None
    margin_fetched_at: Optional[str] = None

    @field_serializer("updated_at")
    def serialize_updated_at(self, dt: datetime) -> str:
        utc_dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class StockOptionsResponse(BaseModel):
    market_open: bool
    market_label: str
    be_min: float = 10.0
    be_max: Optional[float] = None
    roi_min: float = 6.0
    default_move_pct: float = 15.0
    target_mode: str = "fixed"
    extra_move_pct: float = 5.0
    roi_warn_pct: float = 300.0
    include_charges: bool = False
    move_source: str = "fixed"
    historical_moves_available: bool = False
    side: str = "BUY"
    sell_scenario: str = "flat"
    selected_symbol: Optional[str]
    symbols: list[str]
    selected_expiry: Optional[str] = None
    expiries: list[str] = Field(default_factory=list)
    expiries_by_symbol: dict[str, list[str]] = Field(default_factory=dict)
    target_price: Optional[float]
    total_matching: int = 0
    total_rows: int = 0
    stale_hidden_count: int = 0
    page: int = 1
    page_size: int = 50
    stocks_loaded: int = 0
    stocks_total: int = 0
    hot_count: int = 0
    hot_poll_seconds: float = 1.0
    warm_sweep_seconds: float = 10.0
    last_fetch_time: Optional[str] = None
    poll_seconds: float = 1.0
    throttled: bool = False
    upstox_connected: bool = False
    needs_relogin: bool = False
    analytics_invalid: bool = False
    margin_fetching: bool = False
    margin_fetched: int = 0
    margin_total: int = 0
    margin_reason: Optional[str] = None
    instruments_loading: bool = False
    instruments_updated_at: Optional[str] = None
    data_incomplete: bool = False
    data_incomplete_message: Optional[str] = None
    poller_state: str = "stopped"
    poller_reason: Optional[str] = None
    poller_last_error: Optional[str] = None
    poller_last_error_time: Optional[str] = None
    warning: Optional[str] = None
    counts: dict[str, int] = Field(default_factory=dict)
    rows: list[StockOptionRowComputed]
    best_roi_pct: Optional[float] = None
    best_roi_label: Optional[str] = None
    best_net_profit: Optional[float] = None
    best_net_profit_label: Optional[str] = None
    data_date: str = "live"
    available_data_dates: list[str] = Field(default_factory=list)
    hist_job_running: bool = False
    hist_job_done: int = 0
    hist_job_total: int = 0
    hist_job_complete: bool = True
    hist_job_error: Optional[str] = None
    lot_size_note: Optional[str] = None


class VisibleStocksIn(BaseModel):
    symbols: list[str] = Field(default_factory=list)


class InvestmentIn(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    expiry: str = Field(min_length=8, max_length=32)
    strike: float = Field(gt=0)
    option_type: Literal["CE", "PE"]
    side: Literal["BUY", "SELL"] = "BUY"
    entry_date: str = Field(min_length=8, max_length=16)
    entry_price: float = Field(ge=0)
    lots: int = Field(ge=1, default=1)
    lot_size: int = Field(ge=1)
    margin: Optional[float] = Field(default=None, ge=0)
    note: Optional[str] = None


class InvestmentUpdateIn(BaseModel):
    symbol: Optional[str] = Field(default=None, min_length=1, max_length=32)
    expiry: Optional[str] = Field(default=None, min_length=8, max_length=32)
    strike: Optional[float] = Field(default=None, gt=0)
    option_type: Optional[Literal["CE", "PE"]] = None
    side: Optional[Literal["BUY", "SELL"]] = None
    entry_date: Optional[str] = Field(default=None, min_length=8, max_length=16)
    entry_price: Optional[float] = Field(default=None, ge=0)
    lots: Optional[int] = Field(default=None, ge=1)
    lot_size: Optional[int] = Field(default=None, ge=1)
    margin: Optional[float] = Field(default=None, ge=0)
    note: Optional[str] = None
    status: Optional[Literal["OPEN", "CLOSED", "EXPIRED"]] = None
    exit_date: Optional[str] = Field(default=None, max_length=16)
    exit_price: Optional[float] = Field(default=None, ge=0)


class InvestmentCloseIn(BaseModel):
    exit_date: str = Field(min_length=8, max_length=16)
    exit_price: float = Field(ge=0)


class WatchlistCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class WatchlistItemIn(BaseModel):
    watchlist_id: Optional[int] = None
    watchlist_name: Optional[str] = None
    item_type: Literal["STOCK", "CONTRACT"] = "CONTRACT"
    symbol: str = Field(min_length=1, max_length=32)
    expiry: str = ""
    strike: float = 0.0
    option_type: str = ""
    note: Optional[str] = None


class WatchlistStarToggleIn(BaseModel):
    watchlist_name: str = "Default"
    item_type: Literal["STOCK", "CONTRACT"] = "CONTRACT"
    symbol: str = Field(min_length=1, max_length=32)
    expiry: str = ""
    strike: float = 0.0
    option_type: str = ""


class AlertRuleIn(BaseModel):
    enabled: bool = True
    loss_pct: Optional[float] = Field(default=20.0, ge=0)
    price_source: Literal["OPTION", "STOCK"] = "OPTION"
    target_price: Optional[float] = Field(default=None, ge=0)
    stop_loss_price: Optional[float] = Field(default=None, ge=0)
    expiry_days: int = Field(default=3, ge=0, le=30)


class ChatMessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
