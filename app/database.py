"""SQLite database engine and session management."""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


def _make_engine(database_url: str):
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    return create_engine(database_url, connect_args=connect_args)


engine = _make_engine(settings.database_url)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    """Yield a SQLAlchemy session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _ensure_column(target_engine, table: str, column: str, ddl_type: str) -> None:
    """Safely add a nullable column to an existing SQLite table if missing."""
    with target_engine.begin() as conn:
        cols = {
            row[1]
            for row in conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
        }
        if cols and column not in cols:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}"))


def init_db(target_engine=None) -> None:
    """Create all database tables if they do not exist and run safe migrations."""
    from app import models  # noqa: F401

    eng = target_engine or engine
    Base.metadata.create_all(bind=eng)
    _ensure_column(eng, "option_rows", "instrument_key", "VARCHAR(64)")
    _ensure_column(eng, "stock_option_rows", "instrument_key", "VARCHAR(64)")
    _ensure_column(eng, "stock_option_rows", "oi", "INTEGER")
    _ensure_column(eng, "stock_option_rows", "volume", "INTEGER")
    _ensure_column(eng, "stock_option_rows", "last_trade_time", "DATETIME")
