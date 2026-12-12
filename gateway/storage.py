import json
import sqlite3
from contextlib import closing
from time import time

from . import policy
from .metering import summarize


class Store:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS routes(
                    version INTEGER PRIMARY KEY,
                    channel TEXT NOT NULL,
                    config_id TEXT NOT NULL,
                    published_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS calls(
                    id TEXT PRIMARY KEY,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    system TEXT, module TEXT, user TEXT,
                    event TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS calls_source ON calls(system, module, user);
                CREATE INDEX IF NOT EXISTS calls_created ON calls(created_at);
                CREATE TABLE IF NOT EXISTS trace_claims(
                    fingerprint TEXT NOT NULL,
                    trace_id TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    request_id TEXT UNIQUE NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY(fingerprint, trace_id)
                );
                CREATE TABLE IF NOT EXISTS bills(
                    channel TEXT NOT NULL,
                    period TEXT NOT NULL,
                    statement TEXT NOT NULL,
                    imported_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    settlement TEXT,
                    PRIMARY KEY(channel, period)
                );
                CREATE TABLE IF NOT EXISTS model_keys(
                    fingerprint TEXT PRIMARY KEY,
                    digest TEXT UNIQUE NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL,
                    allowed_ips TEXT NOT NULL,
                    revoked_at REAL,
                    rotated_from TEXT
                );
            """)
            policy.initialize(db)

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def issue(self, digest, expires_at, allowed_ips, *, rotate=None):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            now = time()
            if rotate:
                old = db.execute(
                    """
                    SELECT expires_at, allowed_ips FROM model_keys
                    WHERE fingerprint=? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?)
                """,
                    (rotate, now),
                ).fetchone()
                if not old:
                    return None
                expires_at, allowed_ips = old
                db.execute("UPDATE model_keys SET revoked_at=? WHERE fingerprint=?", (now, rotate))
            db.execute(
                """
                INSERT INTO model_keys(fingerprint, digest, created_at, expires_at, allowed_ips, rotated_from)
                VALUES (?, ?, ?, ?, ?, ?)
            """,
                (digest[:16], digest, now, expires_at, allowed_ips, rotate),
            )
            return digest[:16]

    def revoke(self, fingerprint):
        with closing(self.connect()) as db, db:
            return db.execute(
                """
                UPDATE model_keys SET revoked_at=? WHERE fingerprint=? AND revoked_at IS NULL
            """,
                (time(), fingerprint),
            ).rowcount

    def model_keys(self):
        with closing(self.connect()) as db:
            return [
                dict(row)
                for row in db.execute("""
                SELECT fingerprint, created_at, expires_at, allowed_ips, revoked_at, rotated_from
                FROM model_keys ORDER BY created_at DESC
            """)
            ]

    def active_key(self, digest):
        with closing(self.connect()) as db:
            return db.execute(
                """
                SELECT fingerprint, allowed_ips FROM model_keys
                WHERE digest=? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?)
            """,
                (digest, time()),
            ).fetchone()

    def publish(self, channel, config_id, *, initialize=False):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            last = db.execute("SELECT * FROM routes ORDER BY version DESC LIMIT 1").fetchone()
            if last and (initialize or (last["channel"] == channel and last["config_id"] == config_id)):
                return last["version"]
            return db.execute(
                "INSERT INTO routes(channel, config_id) VALUES (?, ?)", (channel, config_id)
            ).lastrowid

    def history(self, limit=50):
        with closing(self.connect()) as db:
            return [
                dict(row)
                for row in db.execute("SELECT * FROM routes ORDER BY version DESC LIMIT ?", (limit,))
            ]

    def admit(self, event, digest):
        """Claim the trace and a quota slot together, before sending any upstream request."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if digest is not None:
                key = event["key_fingerprint"], event["trace_id"]
                previous = db.execute(
                    """
                    SELECT t.digest, t.request_id, c.id IS NOT NULL AS completed
                    FROM trace_claims t LEFT JOIN calls c ON c.id=t.request_id
                    WHERE t.fingerprint=? AND t.trace_id=?
                    """,
                    key,
                ).fetchone()
                if previous:
                    if previous["digest"] != digest:
                        code = "TRACE_PAYLOAD_MISMATCH"
                    else:
                        code = "TRACE_ALREADY_PROCESSED" if previous["completed"] else "TRACE_IN_PROGRESS"
                    return code, previous["request_id"]
                db.execute(
                    "INSERT INTO trace_claims(fingerprint, trace_id, digest, request_id) VALUES (?, ?, ?, ?)",
                    (*key, digest, event["request_id"]),
                )
            policy.admit(db, event)

    def record(self, event):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            policy.settle(db, event)
            if not event.get("attempts"):
                # No upstream request was sent, so a later retry is safe.
                db.execute("DELETE FROM trace_claims WHERE request_id=?", (event["request_id"],))
            db.execute(
                "INSERT INTO calls(id, system, module, user, event) VALUES (?, ?, ?, ?, ?)",
                (
                    event["request_id"],
                    event.get("system"),
                    event.get("module"),
                    event.get("user"),
                    json.dumps(event),
                ),
            )

    def usage(self, system, module, user, limit, fingerprint=None, *, request_id=None, trace_id=None):
        fields = {"system": system, "module": module, "user": user, "id": request_id}
        filters = {k: v for k, v in fields.items() if v is not None}
        if fingerprint is not None:
            filters["json_extract(event, '$.key_fingerprint')"] = fingerprint
        if trace_id is not None:
            filters["json_extract(event, '$.trace_id')"] = trace_id
        where = " AND ".join(f"{k} = ?" for k in filters) or "1"
        with closing(self.connect()) as db:
            if limit is None:
                rows = db.execute(f"SELECT event FROM calls WHERE {where}", tuple(filters.values()))
                return summarize(json.loads(row["event"]) for row in rows)
            rows = db.execute(
                f"SELECT created_at, event FROM calls WHERE {where} ORDER BY rowid DESC LIMIT ?",
                (*filters.values(), limit),
            )
            return [dict(json.loads(row["event"]), created_at=row["created_at"]) for row in rows]
