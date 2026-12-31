"""Database engine and session management (PostgreSQL via DATABASE_URL, SQLite fallback for tests)."""

from __future__ import annotations

import logging
import re
from collections.abc import Generator
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

logger = logging.getLogger(__name__)


def _strip_wrapping_quotes(value: str) -> str:
    cleaned = value.strip()
    while len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    return cleaned


def mask_database_url(database_url: str) -> str:
    """Return DATABASE_URL masked as user:***@host:port/db (or scheme for SQLite)."""
    try:
        parts = urlsplit(database_url)
        if parts.scheme.startswith("sqlite"):
            return database_url
        user = parts.username or ""
        host = parts.hostname or ""
        port = f":{parts.port}" if parts.port else ""
        path = parts.path or ""
        if parts.password is not None:
            return f"{user}:***@{host}{port}{path}" if user else f"***@{host}{port}{path}"
        return f"{user}@{host}{port}{path}" if user else f"{host}{port}{path}"
    except Exception:
        return re.sub(r"://([^:@/\s]+):([^@\s]*)@", r"://\1:***@", database_url)


def normalize_database_url(database_url: str) -> str:
    """Clean DATABASE_URL, reject placeholders, and normalize Postgres URLs to psycopg (v3)."""
    url = _strip_wrapping_quotes(database_url or "")
    if url.startswith("DATABASE_URL="):
        url = _strip_wrapping_quotes(url[len("DATABASE_URL=") :])
    if not url:
        raise ValueError("DATABASE_URL is empty; set a valid PostgreSQL or SQLite connection URL.")
    if any(ch in url for ch in ("<", ">", "[", "]")):
        raise ValueError(
            "DATABASE_URL contains placeholder brackets (<, >, [, or ]); replace the placeholder with your actual database value."
        )
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def _make_engine(database_url: str):
    url = normalize_database_url(database_url)
    masked = mask_database_url(url)
    logger.info("Database configured: %s", masked)
    print(f"Database configured: {masked}", flush=True)
    if url.startswith("postgresql"):
        try:
            host = (urlsplit(url).hostname or "").lower()
        except Exception:
            host = ""
        if host.startswith("db.") and host.endswith(".supabase.co"):
            warn_msg = (
                "Direct Supabase host is IPv6-only and fails on Render; use the Session pooler URL "
                "(postgres.<project-ref>@...pooler.supabase.com:5432)."
            )
            logger.warning(warn_msg)
            print(f"WARNING: {warn_msg}", flush=True)
    try:
        if url.startswith("sqlite"):
            return create_engine(url, connect_args={"check_same_thread": False})
        if url.startswith("postgresql"):
            return create_engine(
                url,
                pool_pre_ping=True,
                pool_recycle=300,
                pool_size=5,
                max_overflow=5,
                connect_args={"sslmode": "require"},
            )
        return create_engine(url, pool_pre_ping=True)
    except Exception:
        raise ValueError(
            f"Invalid DATABASE_URL format ({masked}); check scheme, host, port, and URL-encode special characters in the password."
        ) from None


def classify_db_error(exc: Exception) -> str:
    """Classify a database connection exception into a safe, short error type."""
    if isinstance(exc, (ValueError, ArgumentError)):
        return "invalid_url"
    msg = str(exc).lower()
    if "tenant or user not found" in msg:
        return "tenant_or_user_not_found"
    if any(
        token in msg
        for token in (
            "password authentication failed",
            "authentication failed",
            "28p01",
            "28000",
            "role ",
            "no password supplied",
        )
    ):
        return "authentication_failed"
    if any(
        token in msg
        for token in (
            "network is unreachable",
            "could not connect",
            "connection refused",
            "name or service not known",
            "nodename nor servname",
            "temporary failure in name resolution",
            "timed out",
            "timeout",
            "could not translate host name",
            "server closed the connection unexpectedly",
        )
    ):
        return "network_unreachable"
    return "database_error"


def log_db_error(exc: Exception, context: str = "Database connection") -> str:
    """Log a short connection failure cause without ever printing passwords."""
    err_type = classify_db_error(exc)
    cause_labels = {
        "invalid_url": "invalid URL",
        "authentication_failed": "authentication failed",
        "tenant_or_user_not_found": "tenant or user not found",
        "network_unreachable": "network unreachable",
        "database_error": "database error",
    }
    label = cause_labels.get(err_type, "database error")
    logger.error("%s failed: %s (%s)", context, label, type(exc).__name__)
    print(f"{context} failed: {label} ({type(exc).__name__})", flush=True)
    return err_type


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


def _widen_to_bigint(target_engine, table: str, column: str) -> None:
    """Postgres only: upgrade an existing INTEGER column to BIGINT."""
    if target_engine.dialect.name != "postgresql":
        return
    insp = inspect(target_engine)
    if not insp.has_table(table):
        return
    for col in insp.get_columns(table):
        if col["name"] == column and str(col["type"]).upper() == "INTEGER":
            with target_engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ALTER COLUMN {column} TYPE BIGINT"))


def init_db(target_engine=None) -> None:
    """Create all database tables if they do not exist and run safe migrations."""
    from app import models  # noqa: F401

    eng = target_engine or engine
    try:
        Base.metadata.create_all(bind=eng)
        ts_type = "TIMESTAMP WITH TIME ZONE" if eng.dialect.name == "postgresql" else "DATETIME"
        _ensure_column(eng, "option_rows", "instrument_key", "VARCHAR(64)")
        _ensure_column(eng, "stock_option_rows", "instrument_key", "VARCHAR(64)")
        _ensure_column(eng, "stock_option_rows", "oi", "INTEGER")
        _ensure_column(eng, "stock_option_rows", "volume", "INTEGER")
        _ensure_column(eng, "stock_option_rows", "last_trade_time", ts_type)
        _ensure_column(eng, "stock_option_rows", "ltp_updated_at", ts_type)
        for table, column in (
            ("option_rows", "oi"),
            ("option_rows", "volume"),
            ("stock_option_rows", "oi"),
            ("stock_option_rows", "volume"),
            ("historical_option_bars", "volume"),
        ):
            _widen_to_bigint(eng, table, column)
    except Exception as exc:
        log_db_error(exc, "Startup database initialization")
        raise
