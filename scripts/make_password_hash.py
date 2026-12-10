"""Generate a bcrypt password hash for ADMIN_PASSWORD_HASH in .env."""

from __future__ import annotations

import argparse
import getpass

import bcrypt


def make_password_hash(password: str) -> str:
    """Return a UTF-8 bcrypt hash for the given plaintext password."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate ADMIN_PASSWORD_HASH for .env")
    parser.add_argument("--password", help="Plaintext password (omit to prompt securely)")
    args = parser.parse_args()

    password = args.password or getpass.getpass("Enter admin password: ")
    if not password:
        raise SystemExit("Password cannot be empty.")
    print(f"ADMIN_PASSWORD_HASH={make_password_hash(password)}")


if __name__ == "__main__":
    main()
