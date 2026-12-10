"""One-time idempotent migration script: copy data from SQLite to PostgreSQL.

Usage:
    DATABASE_URL=postgresql://... python3 scripts/migrate_sqlite_to_postgres.py
    python3 scripts/migrate_sqlite_to_postgres.py --sqlite-path ./nifty_dashboard.db
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database import _make_engine, init_db  # noqa: E402
from app.models import AppSetting, OptionRow, StockOptionRow, Trade  # noqa: E402


def _row_to_dict(obj, columns: list[str]) -> dict:
    return {col: getattr(obj, col) for col in columns}


def migrate(sqlite_path: str, pg_url: str, batch_size: int = 500) -> dict[str, int]:
    if not os.path.exists(sqlite_path):
        raise FileNotFoundError(f"SQLite database not found: {sqlite_path}")
    if not pg_url or pg_url.startswith("sqlite"):
        raise ValueError("DATABASE_URL must point to PostgreSQL, not SQLite.")

    sqlite_engine = create_engine(f"sqlite:///{sqlite_path}", connect_args={"check_same_thread": False})
    pg_engine = _make_engine(pg_url)
    init_db(pg_engine)

    tables = [
        (AppSetting, ["key", "value", "updated_at"], ["key"]),
        (
            OptionRow,
            ["id", "expiry", "strike", "option_type", "ltp", "oi", "nifty_spot", "instrument_key", "source", "updated_at"],
            ["expiry", "strike", "option_type"],
        ),
        (
            Trade,
            ["id", "expiry", "strike", "option_type", "side", "entry_price", "lots", "lot_size", "exit_price", "status", "notes", "created_at", "closed_at"],
            ["id"],
        ),
        (
            StockOptionRow,
            ["id", "symbol", "expiry", "strike", "option_type", "ltp", "spot_price", "lot_size", "instrument_key", "oi", "volume", "last_trade_time", "source", "updated_at"],
            ["symbol", "expiry", "strike", "option_type"],
        ),
    ]

    copied: dict[str, int] = {}
    with Session(sqlite_engine) as src, pg_engine.begin() as dst:
        for model, cols, conflict_cols in tables:
            rows = src.scalars(select(model)).all()
            total = len(rows)
            for i in range(0, total, batch_size):
                chunk = [_row_to_dict(r, cols) for r in rows[i : i + batch_size]]
                stmt = pg_insert(model).values(chunk).on_conflict_do_nothing(index_elements=conflict_cols)
                dst.execute(stmt)
            copied[model.__tablename__] = total

        for table_name in ("option_rows", "trades", "stock_option_rows"):
            dst.execute(
                text(
                    f"SELECT setval(pg_get_serial_sequence('{table_name}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {table_name}), 1), true)"
                )
            )

    return copied


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Migrate SQLite data to Supabase PostgreSQL.")
    parser.add_argument("--sqlite-path", default="nifty_dashboard.db", help="Path to local SQLite file.")
    args = parser.parse_args()

    pg_url = os.getenv("DATABASE_URL", "").strip()
    counts = migrate(args.sqlite_path, pg_url)
    for table, count in counts.items():
        print(f"Migrated {count} rows from {table}")


if __name__ == "__main__":
    main()
