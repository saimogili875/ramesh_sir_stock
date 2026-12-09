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
    poll_seconds: float = float(os.getenv("POLL_SECONDS", "1"))
    upstox_api_key: str = os.getenv("UPSTOX_API_KEY", "")
    upstox_api_secret: str = os.getenv("UPSTOX_API_SECRET", "")
    upstox_redirect_uri: str = os.getenv(
        "UPSTOX_REDIRECT_URI", "http://127.0.0.1:8000/auth/callback"
    )


settings = Settings()
