"""
Lightweight SQLite storage layer.

Two responsibilities, deliberately kept in one small module rather than a
full ORM: (1) persist FHIR Bundles for downstream retrieval, and (2) act
as the LLM summary cache keyed by (patient_id, record_hash) so repeated
pipeline runs don't burn API calls re-summarizing unchanged data.

SQLite (not a full RDBMS) is the right level of complexity here: single
writer, small dataset, zero ops overhead, and it is explicitly what the
assessment asks for.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from app.config import settings

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bundles (
    patient_mrn TEXT PRIMARY KEY,
    bundle_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS summary_cache (
    cache_key TEXT PRIMARY KEY,
    patient_mrn TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS validation_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


class Database:
    def __init__(self, path: str | None = None) -> None:
        self.path = Path(path or settings.sqlite_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------ #
    # Bundles
    # ------------------------------------------------------------------ #
    def upsert_bundle(self, patient_mrn: str, bundle_json: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO bundles (patient_mrn, bundle_json, updated_at)
                   VALUES (?, ?, datetime('now'))
                   ON CONFLICT(patient_mrn) DO UPDATE SET
                     bundle_json = excluded.bundle_json,
                     updated_at = excluded.updated_at""",
                (patient_mrn, bundle_json),
            )

    def get_bundle(self, patient_mrn: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT bundle_json FROM bundles WHERE patient_mrn = ?", (patient_mrn,)
            ).fetchone()
        return json.loads(row["bundle_json"]) if row else None

    def list_bundle_mrns(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT patient_mrn FROM bundles").fetchall()
        return [r["patient_mrn"] for r in rows]

    # ------------------------------------------------------------------ #
    # LLM summary cache -- keyed by patient_id + record_hash, per the
    # assessment's "Cache summaries to avoid redundant API calls" requirement
    # ------------------------------------------------------------------ #
    def get_cached_summary(self, cache_key: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT summary_json FROM summary_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
        return json.loads(row["summary_json"]) if row else None

    def set_cached_summary(
        self, cache_key: str, patient_mrn: str, record_hash: str, summary: dict[str, Any]
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO summary_cache (cache_key, patient_mrn, record_hash, summary_json)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(cache_key) DO UPDATE SET
                     summary_json = excluded.summary_json,
                     record_hash = excluded.record_hash""",
                (cache_key, patient_mrn, record_hash, json.dumps(summary)),
            )

    # ------------------------------------------------------------------ #
    # Validation reports (kept for audit / GET /validation-report)
    # ------------------------------------------------------------------ #
    def save_validation_report(self, report_json: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO validation_reports (report_json) VALUES (?)", (report_json,)
            )

    def get_latest_validation_report(self) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT report_json FROM validation_reports ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return json.loads(row["report_json"]) if row else None


_db_instance: Optional[Database] = None


def get_db() -> Database:
    """Process-wide singleton, mirroring how this would be wired as a
    FastAPI dependency in a larger app."""
    global _db_instance
    if _db_instance is None:
        _db_instance = Database()
    return _db_instance
