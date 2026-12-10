"""Database engine and session management (PostgreSQL via DATABASE_URL, SQLite fallback for tests)."""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


def normalize_database_url(database_url: str) -> str:
    """Strip whitespace/quotes and normalize Postgres URLs to use psycopg (v3)."""
    url = (database_url or "").strip()
    while len(url) >= 2 and url[0] == url[-1] and url[0] in ('"', "'"):
        url = url[1:-1].strip()
    if not url:
        raise ValueError("DATABASE_URL is empty; set a valid PostgreSQL or SQLite connection URL.")
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def _make_engine(database_url: str):
    url = normalize_database_url(database_url)
    try:
        if url.startswith("sqlite"):
            return create_engine(url, connect_args={"check_same_thread": False})
        if url.startswith("postgresql"):
            connect_args = {} if "sslmode=" in url else {"sslmode": "require"}
            return create_engine(url, pool_pre_ping=True, connect_args=connect_args)
        return create_engine(url, pool_pre_ping=True)
    except Exception as exc:
        raise ValueError("Invalid DATABASE_URL format; check scheme, host, and credentials.") from None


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
    """Safely add a nullable column to an existing table if missing (SQLite & Postgres)."""
    insp = inspect(target_engine)
    if not insp.has_table(table):
        return
    cols = {col["name"] for col in insp.get_columns(table)}
    if column not in cols:
        with target_engine.begin() as conn:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}"))


def init_db(target_engine=None) -> None:
    """Create all database tables if they do not exist and run safe migrations."""
    from app import models  # noqa: F401

    eng = target_engine or engine
    Base.metadata.create_all(bind=eng)
    ts_type = "TIMESTAMP WITH TIME ZONE" if eng.dialect.name == "postgresql" else "DATETIME"
    _ensure_column(eng, "option_rows", "instrument_key", "VARCHAR(64)")
    _ensure_column(eng, "stock_option_rows", "instrument_key", "VARCHAR(64)")
    _ensure_column(eng, "stock_option_rows", "oi", "INTEGER")
    _ensure_column(eng, "stock_option_rows", "volume", "INTEGER")
    _ensure_column(eng, "stock_option_rows", "last_trade_time", ts_type)
