"""Persist fixture source observations and immutable run snapshots across runs."""

import json
import sqlite3
from contextlib import closing

from .canonical_discovery import validate_record


def save_run(database, run):
    """Commit a complete run atomically. Replaying identical input is harmless."""
    summary = validate_record("daily_run_summary", run["daily_run_summary"])
    sources = [validate_record("source", source) for source in run["sources"]]
    payload = json.dumps(run, ensure_ascii=False, sort_keys=True, allow_nan=False)
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS discovery_runs "
                     "(run_id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS source_observations "
                     "(source_id TEXT, run_id TEXT, observation TEXT NOT NULL, "
                     "PRIMARY KEY(source_id, run_id))")
        old = conn.execute("SELECT payload FROM discovery_runs WHERE run_id=?",
                           (summary["run_id"],)).fetchone()
        if old:
            if old[0] != payload:
                raise ValueError("run_id already refers to another snapshot")
            return False
        conn.execute("INSERT INTO discovery_runs VALUES (?, ?)", (summary["run_id"], payload))
        conn.executemany("INSERT INTO source_observations VALUES (?, ?, ?)", [
            (row["source_id"], summary["run_id"], json.dumps(row, ensure_ascii=False))
            for row in sources
        ])
    return True


def source_history(database, source_id):
    with closing(sqlite3.connect(database)) as conn:
        rows = conn.execute("SELECT run_id, observation FROM source_observations "
                            "WHERE source_id=? ORDER BY rowid", (source_id,))
        return [(run_id, json.loads(observation)) for run_id, observation in rows]
