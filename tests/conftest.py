"""Pytest configuration: add tests/ to sys.path and set test security env vars."""

from __future__ import annotations

import sys
from pathlib import Path

TESTS_DIR = str(Path(__file__).resolve().parent)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from helpers import ensure_test_env  # noqa: E402

ensure_test_env()
