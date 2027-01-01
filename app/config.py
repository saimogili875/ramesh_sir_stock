"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    host: str = os.getenv("HOST", "127.0.0.1")
    debug: bool = _env_bool("DEBUG", False)
    trust_proxy: bool = _env_bool("TRUST_PROXY", False)
    legacy_pages_enabled: bool = _env_bool("LEGACY_PAGES_ENABLED", False)
    trading_enabled: bool = _env_bool("TRADING_ENABLED", False)

    admin_username: str = os.getenv("ADMIN_USERNAME", "admin")
    admin_password_hash: str = os.getenv("ADMIN_PASSWORD_HASH", "")
    session_secret: str = os.getenv("SESSION_SECRET", "")
    encryption_key: str = os.getenv("ENCRYPTION_KEY", "")

    lot_size: int = int(os.getenv("LOT_SIZE", "65"))
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./nifty_dashboard.db")
    be_min_pct: float = float(os.getenv("BE_MIN_PCT", "10"))
    be_max_pct: Optional[float] = (
        float(os.getenv("BE_MAX_PCT"))
        if (os.getenv("BE_MAX_PCT") or "").strip()
        else None
    )
    roi_min_pct: float = float(os.getenv("ROI_MIN_PCT", "6"))
    default_move_pct: float = float(os.getenv("DEFAULT_MOVE_PCT", "15"))
    index_default_move_pct: float = float(os.getenv("INDEX_DEFAULT_MOVE_PCT", "5"))
    extra_move_pct: float = float(os.getenv("EXTRA_MOVE_PCT", "5"))
    sell_scenario: str = os.getenv("SELL_SCENARIO", "flat")
    poll_seconds: float = float(os.getenv("POLL_SECONDS", "5"))
    hot_poll_seconds: float = float(os.getenv("HOT_POLL_SECONDS", "10"))
    warm_sweep_seconds: float = float(os.getenv("WARM_SWEEP_SECONDS", "60"))
    stock_atm_window: int = int(os.getenv("STOCK_ATM_WINDOW", "10"))
    max_calls_per_30min: int = int(os.getenv("MAX_CALLS_PER_30MIN", "1900"))
    hot_max_stocks: int = int(os.getenv("HOT_MAX_STOCKS", "10"))
    min_ltp: float = float(os.getenv("MIN_LTP", "1.0"))
    min_oi: int = int(os.getenv("MIN_OI", "0"))
    stale_minutes: int = int(os.getenv("STALE_MINUTES", "15"))
    roi_warn_pct: float = float(os.getenv("ROI_WARN_PCT", "300"))
    charges_brokerage_per_order: float = float(os.getenv("CHARGES_BROKERAGE_PER_ORDER", "20.0"))
    charges_rate_pct: float = float(os.getenv("CHARGES_RATE_PCT", "0.1"))
    charges_stt_sell_pct: float = float(os.getenv("CHARGES_STT_SELL_PCT", "0.15"))
    charges_nse_txn_pct: float = float(os.getenv("CHARGES_NSE_TXN_PCT", "0.03553"))
    charges_sebi_pct: float = float(os.getenv("CHARGES_SEBI_PCT", "0.0001"))
    charges_stamp_buy_pct: float = float(os.getenv("CHARGES_STAMP_BUY_PCT", "0.003"))
    charges_gst_pct: float = float(os.getenv("CHARGES_GST_PCT", "18.0"))
    instruments_cache_path: str = os.getenv(
        "INSTRUMENTS_CACHE_PATH", "data/nse_instruments.json.gz"
    )
    upstox_api_key: str = os.getenv("UPSTOX_API_KEY", "")
    upstox_api_secret: str = os.getenv("UPSTOX_API_SECRET", "")
    upstox_redirect_uri: str = os.getenv(
        "UPSTOX_REDIRECT_URI", "http://127.0.0.1:8000/auth/callback"
    )
    upstox_analytics_token: str = os.getenv("UPSTOX_ANALYTICS_TOKEN", "")

    waha_url: str = os.getenv("WAHA_URL", "http://127.0.0.1:3000")
    waha_api_key: str = os.getenv("WAHA_API_KEY", "")
    waha_session: str = os.getenv("WAHA_SESSION", "default")
    waha_hmac_key: str = os.getenv("WAHA_HMAC_KEY", "")
    whatsapp_owner: str = os.getenv("WHATSAPP_OWNER", "")

    groq_api_key: str = os.getenv("GROQ_API_KEY", "")
    groq_model: str = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")


settings = Settings()
