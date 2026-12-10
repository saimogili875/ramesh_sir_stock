"""Verify database connectivity using DATABASE_URL from .env.

Usage:
    python3 scripts/test_db.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import text

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database import _make_engine, classify_db_error, log_db_error  # noqa: E402


def main() -> int:
    load_dotenv()
    url = os.getenv("DATABASE_URL", "")
    try:
        eng = _make_engine(url)
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        print("connected")
        return 0
    except Exception as exc:
        err_type = classify_db_error(exc)
        log_db_error(exc, "scripts/test_db.py")
        print(err_type)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
