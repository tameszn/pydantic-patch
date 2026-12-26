"""Run history in one SQLite file."""

import json
import os
import sqlite3
import statistics
import time
from collections import Counter
from contextlib import closing
from typing import Any

DB_PATH = os.getenv("RUNS_DB", "runs.db")
KEEP = 2000


def _connect() -> sqlite3.Connection:
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute(
        "CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT,"
        " created REAL, replay_of INTEGER, request TEXT, result TEXT)"
    )
    return db


def save(session: str, request: dict, result: dict, replay_of: int | None = None) -> int:
    if not session:
        return 0  # anonymous calls are never kept, so nobody else can read them
    with closing(_connect()) as db, db:
        cursor = db.execute(
            "INSERT INTO runs (session, created, replay_of, request, result) VALUES (?,?,?,?,?)",
            (session, time.time(), replay_of, json.dumps(request), json.dumps(result, default=str)),
        )
        db.execute("DELETE FROM runs WHERE id <= ?", (cursor.lastrowid - KEEP,))
        return cursor.lastrowid


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "created": row["created"],
        "replay_of": row["replay_of"],
        "request": json.loads(row["request"]),
        "result": json.loads(row["result"]),
    }


def recent(session: str, limit: int = 50) -> list[dict[str, Any]]:
    with closing(_connect()) as db:
        rows = db.execute(
            "SELECT * FROM runs WHERE session=? ORDER BY id DESC LIMIT ?", (session, limit)
        ).fetchall()
    return [_row(r) for r in rows]


def get(session: str, run_id: int) -> dict[str, Any] | None:
    with closing(_connect()) as db:
        row = db.execute("SELECT * FROM runs WHERE id=? AND session=?", (run_id, session)).fetchone()
    return _row(row) if row else None


def clear(session: str) -> int:
    with closing(_connect()) as db, db:
        return db.execute("DELETE FROM runs WHERE session=?", (session,)).rowcount


def stats(session: str) -> dict[str, Any]:
    with closing(_connect()) as db:
        rows = db.execute("SELECT result FROM runs WHERE session=?", (session,)).fetchall()
    results = [json.loads(r["result"]) for r in rows]
    total = len(results)
    resolution = Counter(r["resolution"] for r in results)
    needed_work = total - resolution["untouched"]
    values = sum(r["input_values"] for r in results)
    locs = Counter(loc for r in results for loc in {e["loc"] for e in r["errors"]} | set(r["lost"]))
    passed = sum(r["status"] == "passed" for r in results)
    return {
        "total": total,
        "pass_rate": round(100 * passed / total, 1) if total else 0,
        "untouched_pct": round(100 * sum(r["untouched_values"] for r in results) / values, 1) if values else 0,
        "tier1_catch_pct": round(100 * resolution["tier1"] / needed_work, 1) if needed_work else 0,
        "median_ms": round(statistics.median(r["latency_ms"] for r in results), 2) if total else 0,
        "resolution": dict(resolution),
        "top_locs": locs.most_common(8),
    }
