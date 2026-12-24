"""SQLite store. One schema file, applied in order; the same SQL runs on Postgres with the
types noted in schema comments. Records are JSON documents in typed collections, so each product
keeps its own domain model and still gets history, search by status and a single backup file."""
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

MIGRATIONS = [
    # (version, statements). Append new versions; never edit an applied one. Each version runs in one transaction.
    (1, [
        """CREATE TABLE IF NOT EXISTS records (
            collection TEXT NOT NULL, id TEXT NOT NULL, status TEXT, data TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, updated_at REAL NOT NULL,
            PRIMARY KEY (collection, id))""",
        "CREATE INDEX IF NOT EXISTS records_status ON records (collection, status)",
        """CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, payload TEXT NOT NULL,
            idempotency_key TEXT UNIQUE, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 4, run_after REAL NOT NULL, last_error TEXT,
            result TEXT, created_at REAL NOT NULL, finished_at REAL)""",
        "CREATE INDEX IF NOT EXISTS jobs_due ON jobs (status, run_after)",
        """CREATE TABLE IF NOT EXISTS audit (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, actor TEXT NOT NULL, role TEXT,
            action TEXT NOT NULL, target TEXT, detail TEXT, prev_hash TEXT NOT NULL, hash TEXT NOT NULL)""",
        "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL NOT NULL)",
    ]),
    (2, [  # machine access and push intake
        """CREATE TABLE IF NOT EXISTS api_keys (
            id INTEGER PRIMARY KEY AUTOINCREMENT, prefix TEXT NOT NULL, hash TEXT NOT NULL UNIQUE, user_id TEXT NOT NULL,
            label TEXT NOT NULL, created_by TEXT NOT NULL, created_at REAL NOT NULL, last_used_at REAL, revoked_at REAL)""",
        """CREATE TABLE IF NOT EXISTS webhook_events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, source TEXT NOT NULL, event_id TEXT,
            outcome TEXT NOT NULL, reason TEXT)""",
        "CREATE UNIQUE INDEX IF NOT EXISTS webhook_once ON webhook_events (source, event_id) WHERE outcome='accepted'",
    ]),
    (3, [  # what the service learns from reviewers
        """CREATE TABLE IF NOT EXISTS gl_memory (
            vendor TEXT NOT NULL, token TEXT NOT NULL, gl TEXT NOT NULL, weight INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (vendor, token, gl))""",
    ]),
    (4, [  # a job belongs to one worker until its lease runs out, so a crash can't strand it
        "ALTER TABLE jobs ADD COLUMN lease_until REAL",
        "UPDATE jobs SET lease_until=0 WHERE status='running'",
    ]),
]
SCHEMA_VERSION = MIGRATIONS[-1][0]


class Conflict(Exception):
    """Someone else saved the record first."""


class Rows:
    """A finished result. Read while the lock is held, so no other thread's transaction shows through."""

    def __init__(self, cur):
        self.rowcount, self.lastrowid = cur.rowcount, cur.lastrowid
        self.rows = cur.fetchall() if cur.description else []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def __iter__(self):
        return iter(self.rows)


class Store:
    def __init__(self, path=":memory:", clock=time.time):
        self.path, self.clock = path, clock
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        if path != ":memory:":
            self.db.execute("PRAGMA busy_timeout=5000")
            self.db.execute("PRAGMA journal_mode=WAL")  # the API and the worker share one file
        self.lock, self._depth = threading.RLock(), 0
        self.migrate()

    @contextmanager
    def tx(self):
        """All or nothing. The outer level takes SQLite's write lock at once, so what is read inside can't be
        changed by the other process before it is written back. Nested levels are savepoints."""
        with self.lock:
            name = f"s{self._depth}"
            self.db.execute(f"SAVEPOINT {name}" if self._depth else "BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self
            except BaseException:
                self._depth -= 1
                self.db.execute(f"ROLLBACK TO {name}" if self._depth else "ROLLBACK")
                raise
            self._depth -= 1
            self.db.execute(f"RELEASE {name}" if self._depth else "COMMIT")

    def migrate(self):
        """Apply every migration newer than the database, in order, each in its own transaction."""
        with self.lock:
            self.db.execute("CREATE TABLE IF NOT EXISTS migrations (version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)")
            applied = []
            for version, statements in MIGRATIONS:
                with self.tx():  # the API and the worker may start together: whoever is second finds it done
                    if self.db.execute("SELECT 1 FROM migrations WHERE version=?", (version,)).fetchone():
                        continue
                    for sql in statements:
                        self.db.execute(sql)
                    self.db.execute("INSERT INTO migrations VALUES (?,?)", (version, self.clock()))
                applied.append(version)
            return applied

    def schema_version(self):
        return self.x("SELECT MAX(version) FROM migrations").fetchone()[0]

    def x(self, sql, args=()):
        with self.lock:
            return Rows(self.db.execute(sql, args))

    # records
    def put(self, collection, id, data, status=None, expect_version=None):
        now = self.clock()
        with self.tx():
            row = self.db.execute("SELECT version FROM records WHERE collection=? AND id=?", (collection, id)).fetchone()
            if row is None:
                self.db.execute("INSERT INTO records VALUES (?,?,?,?,1,?,?)", (collection, id, status, json.dumps(data), now, now))
                return 1
            if expect_version is not None and row["version"] != expect_version:
                raise Conflict(f"{collection}/{id} changed (version {row['version']}, you had {expect_version})")
            self.db.execute("UPDATE records SET data=?, status=?, version=version+1, updated_at=? WHERE collection=? AND id=?",
                            (json.dumps(data), status, now, collection, id))
            return row["version"] + 1

    def get(self, collection, id):
        row = self.x("SELECT * FROM records WHERE collection=? AND id=?", (collection, id)).fetchone()
        return None if row is None else dict(json.loads(row["data"]), _status=row["status"], _version=row["version"])

    def list(self, collection, status=None, limit=500):
        q, a = "SELECT * FROM records WHERE collection=?", [collection]
        if status:
            q, a = q + " AND status=?", a + [status]
        rows = self.x(q + " ORDER BY created_at, rowid LIMIT ?", a + [limit]).fetchall()
        return [dict(json.loads(r["data"]), _status=r["status"], _version=r["version"]) for r in rows]

    def versions(self, collection):
        """{id: version} in arrival order: what a second process needs to see what the first one changed."""
        return {r[0]: r[1] for r in self.x("SELECT id, version FROM records WHERE collection=? ORDER BY created_at, rowid", (collection,))}

    def counts(self, collection):
        return {r[0] or "none": r[1] for r in self.x("SELECT status, COUNT(*) FROM records WHERE collection=? GROUP BY status", (collection,))}

    # settings
    def setting(self, key, default=None):
        row = self.x("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return default if row is None else json.loads(row[0])

    def set_setting(self, key, value):
        self.x("INSERT INTO settings VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
               (key, json.dumps(value), self.clock()))
