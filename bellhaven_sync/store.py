"""SQLite state: proposals, decisions, runs.

Idempotency contract
  * A proposal's key is a hash of (kind, target, intended field values).
  * A key that was ever approved / rejected / applied is never re-queued.
  * A pending proposal that a later run no longer produces (e.g. someone fixed
    the CRM by hand) is marked 'superseded' so reviewers don't act on stale info.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    key          TEXT PRIMARY KEY,
    kind         TEXT NOT NULL,
    status       TEXT NOT NULL,   -- pending|approved|rejected|applied|failed|stale|superseded
    title        TEXT NOT NULL,
    account_id   TEXT,
    slug         TEXT,
    payload      TEXT NOT NULL,   -- full Proposal json
    first_run    INTEGER,
    last_run     INTEGER,
    created_at   TEXT,
    decided_at   TEXT,
    decided_by   TEXT,
    comment      TEXT,
    result       TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at   TEXT,
    finished_at  TEXT,
    status       TEXT,
    stats        TEXT,
    matches      TEXT,
    error        TEXT
);
"""

DECIDED = ("approved", "rejected", "applied", "failed", "stale")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # ---- runs ---------------------------------------------------------------
    def start_run(self) -> int:
        cur = self.db.execute("INSERT INTO runs(started_at,status) VALUES(?, 'running')", (now(),))
        self.db.commit()
        return cur.lastrowid

    def finish_run(self, run_id: int, status: str, stats=None, matches=None, error=None):
        self.db.execute("UPDATE runs SET finished_at=?, status=?, stats=?, matches=?, error=? WHERE id=?",
                        (now(), status, json.dumps(stats or {}), json.dumps(matches or []), error, run_id))
        self.db.commit()

    def last_run(self, ok_only=True):
        q = "SELECT * FROM runs " + ("WHERE status='ok' " if ok_only else "") + "ORDER BY id DESC LIMIT 1"
        return self.db.execute(q).fetchone()

    # ---- proposals ----------------------------------------------------------
    def upsert_proposals(self, run_id: int, proposals: list[dict]) -> dict:
        counts = {"new": 0, "still_pending": 0, "already_decided": 0, "superseded": 0}
        seen = set()
        for p in proposals:
            seen.add(p["key"])
            row = self.db.execute("SELECT status FROM proposals WHERE key=?", (p["key"],)).fetchone()
            if row is None:
                self.db.execute(
                    "INSERT INTO proposals(key,kind,status,title,account_id,slug,payload,first_run,last_run,created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (p["key"], p["kind"], "pending", p["title"], p.get("account_id"), p.get("slug"),
                     json.dumps(p), run_id, run_id, now()))
                counts["new"] += 1
            elif row["status"] in ("pending", "superseded"):
                # refresh evidence; a superseded item that reappears is live again
                self.db.execute("UPDATE proposals SET payload=?, title=?, last_run=?, status='pending' WHERE key=?",
                                (json.dumps(p), p["title"], run_id, p["key"]))
                counts["still_pending"] += 1
            else:
                self.db.execute("UPDATE proposals SET last_run=? WHERE key=?", (run_id, p["key"]))
                counts["already_decided"] += 1
        for r in self.db.execute("SELECT key FROM proposals WHERE status='pending'").fetchall():
            if r["key"] not in seen:
                self.db.execute("UPDATE proposals SET status='superseded' WHERE key=?", (r["key"],))
                counts["superseded"] += 1
        self.db.commit()
        return counts

    def get(self, key: str):
        return self.db.execute("SELECT * FROM proposals WHERE key=?", (key,)).fetchone()

    def list(self, statuses: tuple[str, ...]):
        qs = ",".join("?" * len(statuses))
        return self.db.execute(
            f"SELECT * FROM proposals WHERE status IN ({qs}) ORDER BY "
            "CASE kind WHEN 'CHOW' THEN 0 WHEN 'CHOW_LINK' THEN 1 WHEN 'REPARENT' THEN 2 WHEN 'TRANSFER' THEN 3 "
            "WHEN 'DUPLICATE' THEN 4 WHEN 'CREATE' THEN 5 WHEN 'STALE' THEN 6 ELSE 7 END, title",
            statuses).fetchall()

    def decide(self, key: str, status: str, by: str, comment: str = ""):
        self.db.execute("UPDATE proposals SET status=?, decided_at=?, decided_by=?, comment=? WHERE key=?",
                        (status, now(), by, comment, key))
        self.db.commit()

    def set_result(self, key: str, status: str, result: dict):
        self.db.execute("UPDATE proposals SET status=?, result=? WHERE key=?", (status, json.dumps(result), key))
        self.db.commit()

    def counts(self) -> dict:
        return {r["status"]: r["n"] for r in
                self.db.execute("SELECT status, COUNT(*) n FROM proposals GROUP BY status")}
