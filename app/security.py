"""Authentication, signed session cookies, CSRF, rate limiting, and Fernet encryption."""

from __future__ import annotations

import hmac
import secrets
import time
from typing import Optional

import bcrypt
from cryptography.fernet import Fernet, InvalidToken
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

SESSION_COOKIE_NAME = "nifty_admin_session"
SESSION_MAX_AGE_SECONDS = 12 * 3600  # 12 hours
LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 15 * 60  # 15 minutes

_INSECURE_SECRETS = {
    "",
    "change-me",
    "changeme",
    "secret",
    "default",
    "your-secret-here",
    "dev-secret",
}


def validate_session_secret(secret: str) -> None:
    """Refuse to start if SESSION_SECRET is missing, default, or too short."""
    cleaned = (secret or "").strip()
    if cleaned.lower() in _INSECURE_SECRETS or len(cleaned) < 16:
        raise RuntimeError(
            "SESSION_SECRET must be set in .env to a strong random string (>= 16 chars)."
        )


def verify_admin_credentials(
    username: str,
    password: str,
    expected_username: str,
    password_hash: str,
) -> bool:
    """Verify admin username and bcrypt password hash in constant time."""
    if not password_hash or not expected_username:
        return False
    user_ok = hmac.compare_digest(username.encode("utf-8"), expected_username.encode("utf-8"))
    try:
        pw_ok = bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        pw_ok = False
    return bool(user_ok and pw_ok)


def create_session_token(username: str, secret: str) -> tuple[str, str]:
    """Return (signed_session_cookie, csrf_token) for the authenticated admin."""
    csrf_token = secrets.token_urlsafe(24)
    serializer = URLSafeTimedSerializer(secret, salt="admin-session")
    signed = serializer.dumps({"u": username, "csrf": csrf_token})
    return signed, csrf_token


def verify_session_token(
    token: Optional[str],
    secret: str,
    max_age: int = SESSION_MAX_AGE_SECONDS,
) -> Optional[dict[str, str]]:
    """Verify signed session cookie and return payload dict, or None if invalid/expired."""
    if not token or not secret:
        return None
    serializer = URLSafeTimedSerializer(secret, salt="admin-session")
    try:
        data = serializer.loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(data, dict) or "u" not in data or "csrf" not in data:
        return None
    return {"u": str(data["u"]), "csrf": str(data["csrf"])}


class LoginRateLimiter:
    """In-memory per-IP login failure limiter (5 failures per 15 minutes)."""

    def __init__(
        self,
        max_attempts: int = LOGIN_MAX_ATTEMPTS,
        window_seconds: int = LOGIN_WINDOW_SECONDS,
    ) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._failures: dict[str, list[float]] = {}

    def _prune(self, ip: str, now: float) -> list[float]:
        cutoff = now - self.window_seconds
        recent = [ts for ts in self._failures.get(ip, []) if ts >= cutoff]
        if recent:
            self._failures[ip] = recent
        else:
            self._failures.pop(ip, None)
        return recent

    def is_locked(self, ip: str) -> tuple[bool, int]:
        now = time.monotonic()
        recent = self._prune(ip, now)
        if len(recent) >= self.max_attempts:
            retry_after = max(1, int(recent[0] + self.window_seconds - now))
            return True, retry_after
        return False, 0

    def record_failure(self, ip: str) -> None:
        now = time.monotonic()
        recent = self._prune(ip, now)
        recent.append(now)
        self._failures[ip] = recent

    def reset(self, ip: str) -> None:
        self._failures.pop(ip, None)

    def clear_all(self) -> None:
        self._failures.clear()


def _build_fernet(encryption_key: str) -> Fernet:
    key = (encryption_key or "").strip()
    if not key:
        raise RuntimeError(
            "ENCRYPTION_KEY must be set in .env (generate with Fernet.generate_key())."
        )
    return Fernet(key.encode("utf-8"))


def encrypt_secret(plaintext: str, encryption_key: str) -> str:
    """Encrypt a secret token using Fernet symmetric encryption."""
    return _build_fernet(encryption_key).encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: Optional[str], encryption_key: str) -> Optional[str]:
    """Decrypt a stored Fernet ciphertext; returns None if missing or invalid."""
    if not ciphertext:
        return None
    try:
        return _build_fernet(encryption_key).decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except (InvalidToken, RuntimeError, ValueError):
        return None


def mask_last4(value: Optional[str]) -> Optional[str]:
    """Return a masked representation showing only the last 4 characters."""
    if not value:
        return None
    if len(value) <= 4:
        return "•" * len(value)
    return f"••••{value[-4:]}"
