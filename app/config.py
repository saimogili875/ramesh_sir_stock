"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    lot_size: int = int(os.getenv("LOT_SIZE", "65"))
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./nifty_dashboard.db")
    be_min_pct: float = float(os.getenv("BE_MIN_PCT", "10"))
    roi_min_pct: float = float(os.getenv("ROI_MIN_PCT", "6"))
    default_move_pct: float = float(os.getenv("DEFAULT_MOVE_PCT", "15"))
    sell_scenario: str = os.getenv("SELL_SCENARIO", "flat")
    poll_seconds: float = float(os.getenv("POLL_SECONDS", "1"))
    hot_poll_seconds: float = float(os.getenv("HOT_POLL_SECONDS", "1"))
    warm_sweep_seconds: float = float(os.getenv("WARM_SWEEP_SECONDS", "10"))
    stock_atm_window: int = int(os.getenv("STOCK_ATM_WINDOW", "10"))
    max_calls_per_30min: int = int(os.getenv("MAX_CALLS_PER_30MIN", "1500"))
    instruments_cache_path: str = os.getenv(
        "INSTRUMENTS_CACHE_PATH", "data/nse_instruments.json.gz"
    )
    upstox_api_key: str = os.getenv("UPSTOX_API_KEY", "")
    upstox_api_secret: str = os.getenv("UPSTOX_API_SECRET", "")
    upstox_redirect_uri: str = os.getenv(
        "UPSTOX_REDIRECT_URI", "http://127.0.0.1:8000/auth/callback"
    )


settings = Settings()
