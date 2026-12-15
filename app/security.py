"""Authentication, signed session cookies, CSRF, rate limiting, and Fernet encryption."""

from __future__ import annotations

import hmac
import logging
import secrets
import time
from typing import Optional

import bcrypt
from cryptography.fernet import Fernet, InvalidToken
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "nifty_admin_session"
SESSION_MAX_AGE_SECONDS = 12 * 3600  # 12 hours
LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 10 * 60  # 10 minutes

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


def _strip_wrapping_quotes(value: str) -> str:
    cleaned = value.strip()
    while len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    return cleaned


def normalize_password_hash(password_hash: str) -> str:
    """Normalize ADMIN_PASSWORD_HASH from env (strip quotes, prefix, and extra tokens)."""
    cleaned = _strip_wrapping_quotes(password_hash or "")
    if cleaned.startswith("ADMIN_PASSWORD_HASH="):
        cleaned = _strip_wrapping_quotes(cleaned[len("ADMIN_PASSWORD_HASH=") :])
    if any(ch.isspace() for ch in cleaned):
        bcrypt_tokens = [
            tok for tok in cleaned.split() if tok.startswith(("$2a$", "$2b$", "$2y$"))
        ]
        if bcrypt_tokens:
            cleaned = bcrypt_tokens[-1]
    return cleaned


def validate_admin_password_hash(password_hash: str) -> tuple[bool, Optional[str], Optional[str]]:
    """Validate ADMIN_PASSWORD_HASH format without ever logging the hash value itself."""
    cleaned = normalize_password_hash(password_hash)
    if not cleaned:
        logger.warning("ADMIN_PASSWORD_HASH is missing (len=0)")
        return False, "missing password hash", "Hash must be 60 characters starting with $2b$ (found 0 characters)"

    has_space = any(ch.isspace() for ch in cleaned)
    has_equals = "=" in cleaned
    if not cleaned.startswith(("$2a$", "$2b$", "$2y$")) or len(cleaned) != 60:
        logger.warning(
            "ADMIN_PASSWORD_HASH invalid: len=%d prefix=%r has_space=%s has_equals=%s",
            len(cleaned),
            cleaned[:4],
            has_space,
            has_equals,
        )
        return (
            False,
            "invalid hash format",
            f"Hash must be 60 characters starting with $2b$ (found {len(cleaned)} characters)",
        )
    return True, None, None


def verify_admin_credentials_with_reason(
    username: str,
    password: str,
    expected_username: str,
    password_hash: str,
) -> tuple[bool, Optional[str]]:
    """Verify admin username and bcrypt hash, returning (ok, failure_reason)."""
    clean_user = (username or "").strip()
    clean_expected = (expected_username or "").strip()

    if not clean_expected or not secrets.compare_digest(
        clean_user.encode("utf-8"), clean_expected.encode("utf-8")
    ):
        return False, "unknown user"

    ok_format, reason, _ = validate_admin_password_hash(password_hash)
    if not ok_format:
        return False, reason

    clean_hash = normalize_password_hash(password_hash)
    try:
        pw_ok = bcrypt.checkpw((password or "").encode("utf-8"), clean_hash.encode("utf-8"))
    except ValueError:
        logger.warning(
            "ADMIN_PASSWORD_HASH invalid: len=%d prefix=%r has_space=%s has_equals=%s",
            len(clean_hash),
            clean_hash[:4],
            any(ch.isspace() for ch in clean_hash),
            "=" in clean_hash,
        )
        return False, "invalid hash format"

    if not pw_ok:
        return False, "wrong password"
    return True, None


def verify_admin_credentials(
    username: str,
    password: str,
    expected_username: str,
    password_hash: str,
) -> bool:
    """Verify admin username and bcrypt password hash in constant time."""
    ok, _ = verify_admin_credentials_with_reason(
        username=username,
        password=password,
        expected_username=expected_username,
        password_hash=password_hash,
    )
    return ok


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


OAUTH_STATE_COOKIE_NAME = "upstox_oauth_state"


def create_oauth_state_token(secret: str) -> tuple[str, str]:
    """Return (raw_state, signed_state_cookie) for Upstox OAuth CSRF protection."""
    state = secrets.token_urlsafe(24)
    serializer = URLSafeTimedSerializer(secret, salt="upstox-oauth-state")
    return state, serializer.dumps({"s": state})


def verify_oauth_state_token(
    signed_cookie: Optional[str],
    state_param: Optional[str],
    secret: str,
    max_age: int = 600,
) -> bool:
    """Verify OAuth state query param matches the short-lived signed state cookie."""
    if not signed_cookie or not state_param or not secret:
        return False
    serializer = URLSafeTimedSerializer(secret, salt="upstox-oauth-state")
    try:
        data = serializer.loads(signed_cookie, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return False
    expected = data.get("s") if isinstance(data, dict) else None
    if not expected:
        return False
    return hmac.compare_digest(str(state_param), str(expected))


class LoginRateLimiter:
    """In-memory per-IP login failure limiter (5 failures per 10 minutes)."""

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
