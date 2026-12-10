"""Generate a bcrypt password hash for ADMIN_PASSWORD_HASH (hidden input)."""

from __future__ import annotations

from getpass import getpass

import bcrypt


def main() -> None:
    pw = getpass("Enter admin password: ")
    if not pw:
        raise SystemExit("Password cannot be empty.")
    pw2 = getpass("Confirm admin password: ")
    if pw != pw2:
        raise SystemExit("Passwords do not match.")

    hashed = bcrypt.hashpw(pw.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")
    print("\nPaste this into Render's ADMIN_PASSWORD_HASH environment variable:")
    print(hashed)
    print("\nIn a local .env file, wrap it in single quotes because it contains $ characters:")
    print(f"ADMIN_PASSWORD_HASH='{hashed}'")


if __name__ == "__main__":
    main()
