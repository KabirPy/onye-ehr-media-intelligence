from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Make `app` importable when pytest is run from the project root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.storage.db import Database  # noqa: E402


@pytest.fixture
def tmp_db(tmp_path) -> Database:
    """A fresh, isolated SQLite database per test -- never touches the
    real data/ directory."""
    return Database(path=tmp_path / "test.sqlite3")
