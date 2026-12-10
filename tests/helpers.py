"""Shared authenticated TestClient helper for pytest."""

from __future__ import annotations

import os
import re

import bcrypt
from cryptography.fernet import Fernet

TEST_ADMIN_USER = "admin"
TEST_ADMIN_PASS = "test-admin-password-123"
TEST_SESSION_SECRET = "test-session-secret-0123456789abcdef"
TEST_ENCRYPTION_KEY = Fernet.generate_key().decode("utf-8")


def ensure_test_env() -> None:
    os.environ["ADMIN_USERNAME"] = TEST_ADMIN_USER
    os.environ["ADMIN_PASSWORD_HASH"] = bcrypt.hashpw(
        TEST_ADMIN_PASS.encode("utf-8"), bcrypt.gensalt()
    ).decode("utf-8")
    os.environ["SESSION_SECRET"] = TEST_SESSION_SECRET
    os.environ["ENCRYPTION_KEY"] = TEST_ENCRYPTION_KEY
    os.environ["HOST"] = "127.0.0.1"
    os.environ["DEBUG"] = "false"
    os.environ["LEGACY_PAGES_ENABLED"] = "false"
    os.environ["TRADING_ENABLED"] = "false"


def authenticate_client(client) -> str:
    """Log into TestClient as admin and attach X-CSRF-Token header."""
    resp = client.post(
        "/login",
        data={"username": TEST_ADMIN_USER, "password": TEST_ADMIN_PASS},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    page = client.get("/stocks")
    match = re.search(r'<meta name="csrf-token" content="([^"]+)"', page.text)
    csrf = match.group(1) if match else ""
    client.headers.update({"X-CSRF-Token": csrf})
    return csrf
