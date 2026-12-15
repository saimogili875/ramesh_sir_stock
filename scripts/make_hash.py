"""Generate a bcrypt password hash for ADMIN_PASSWORD_HASH (hidden input).

Instructions are written to stderr; ONLY the raw 60-character hash is printed to stdout.
"""

from __future__ import annotations

import sys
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
    print(
        "\nCopy ONLY the hash line below into Render's ADMIN_PASSWORD_HASH (no quotes, no variable name).",
        file=sys.stderr,
    )
    print(
        "In a local .env file, wrap it in single quotes because it contains $ characters.",
        file=sys.stderr,
    )
    print(hashed)


if __name__ == "__main__":
    main()
