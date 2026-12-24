"""Background jobs. Enqueue with an idempotency key and the same work is never queued twice.
A worker claims a due job for a limited time (the lease). If it dies halfway, the lease runs out and the
job is picked up again, so handlers must be safe to run twice. A worker runs due jobs; a failure is retried with exponential backoff until max_attempts, then it
is parked as dead for a person to retry or drop from the admin view. Errors that can't succeed
on retry (bad input, permission) raise Permanent and go straight to dead."""
import json
import logging
import traceback

log = logging.getLogger("jobs")


class Permanent(Exception):
    """Retrying won't help."""


class Jobs:
    LEASE = 300.0

    def __init__(self, store, audit=None, base_delay=30.0):
        self.s, self.audit, self.base_delay, self.handlers = store, audit, base_delay, {}

    def handler(self, kind):
        def wrap(fn):
            self.handlers[kind] = fn
            return fn
        return wrap

    def enqueue(self, kind, payload, key=None, max_attempts=4, delay=0.0):
        now = self.s.clock()
        with self.s.tx():
            cur = self.s.x("INSERT INTO jobs (kind, payload, idempotency_key, status, max_attempts, run_after, created_at) VALUES (?,?,?,?,?,?,?)"
                           " ON CONFLICT(idempotency_key) DO NOTHING", (kind, json.dumps(payload), key, "queued", max_attempts, now + delay, now))
            if not cur.rowcount:
                row = self.s.x("SELECT id, status FROM jobs WHERE idempotency_key=?", (key,)).fetchone()
                return {"id": row["id"], "status": row["status"], "duplicate": True}
            return {"id": cur.lastrowid, "status": "queued", "duplicate": False}

    def get(self, job_id):
        r = self.s.x("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return None if r is None else self._row(r)

    def _row(self, r):
        d = dict(r)
        d["payload"] = json.loads(d["payload"])
        d["result"] = json.loads(d["result"]) if d["result"] else None
        return d

    def list(self, status=None, limit=200):
        q, a = "SELECT * FROM jobs", []
        if status:
            q, a = q + " WHERE status=?", [status]
        return [self._row(r) for r in self.s.x(q + " ORDER BY id DESC LIMIT ?", a + [limit]).fetchall()]

    def counts(self):
        return {r[0]: r[1] for r in self.s.x("SELECT status, COUNT(*) FROM jobs GROUP BY status")}

    def claim(self):
        """Take the next due job, or one whose worker died. Only one worker can win it."""
        now = self.s.clock()
        with self.s.tx():
            r = self.s.x("SELECT * FROM jobs WHERE (status IN ('queued','retry') AND run_after<=?) OR (status='running' AND lease_until<=?)"
                         " ORDER BY run_after, id LIMIT 1", (now, now)).fetchone()
            if not r:
                return None
            self.s.x("UPDATE jobs SET status='running', attempts=attempts+1, lease_until=? WHERE id=?", (now + self.LEASE, r["id"]))
        job = self._row(r)
        job["attempts"] += 1
        return job

    def run_due(self, limit=100, stop=None):
        """Run every job that is due now. Returns what happened, for logs and tests."""
        done = []
        for _ in range(limit):
            job = None if stop and stop() else self.claim()
            if job is None:
                break
            done.append(self._run(job))
        return done

    def _finish(self, job, sql, args):
        """Write the outcome only while this worker still holds the job (same attempt)."""
        return self.s.x(f"UPDATE jobs SET {sql}, lease_until=NULL WHERE id=? AND status='running' AND attempts=?", [*args, job["id"], job["attempts"]]).rowcount == 1

    def _run(self, job):
        fn = self.handlers.get(job["kind"])
        try:
            if job["attempts"] > job["max_attempts"]:
                raise Permanent("the worker stopped during every attempt")
            if fn is None:
                raise Permanent(f"no handler for {job['kind']}")
            result = fn(job["payload"], job)
            self._finish(job, "status='done', result=?, last_error=NULL, finished_at=?", (json.dumps(result), self.s.clock()))
            log.info("job done", extra={"ctx": {"job": job["id"], "kind": job["kind"], "attempt": job["attempts"]}})
            return {"id": job["id"], "status": "done"}
        except Exception as e:  # noqa: BLE001 - every failure is recorded on the job
            permanent = isinstance(e, Permanent) or job["attempts"] >= job["max_attempts"]
            status = "dead" if permanent else "retry"
            delay = self.base_delay * (2 ** (job["attempts"] - 1))
            self._finish(job, "status=?, last_error=?, run_after=?", (status, f"{type(e).__name__}: {e}"[:500], self.s.clock() + delay))
            log.warning("job failed", extra={"ctx": {"job": job["id"], "kind": job["kind"], "attempt": job["attempts"], "status": status, "error": str(e)}})
            if status == "dead" and self.audit:
                self.audit.record("system", "job.dead", f"job:{job['id']}", {"kind": job["kind"], "error": str(e)})
            if not isinstance(e, (Permanent, ConnectionError, TimeoutError, RuntimeError, ValueError, KeyError)):
                log.debug(traceback.format_exc())
            return {"id": job["id"], "status": status, "error": str(e)}

    def _by_hand(self, job_id, actor, what, sql, args):
        with self.s.tx():
            if not self.s.x("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
                raise KeyError(job_id)
            if self.s.x(sql, args).rowcount and self.audit:
                self.audit.record(actor, f"job.{what}", f"job:{job_id}")

    def retry(self, job_id, actor="system"):
        self._by_hand(job_id, actor, "retry", "UPDATE jobs SET status='queued', run_after=?, attempts=0 WHERE id=? AND status='dead'", (self.s.clock(), job_id))

    def drop(self, job_id, actor="system"):
        self._by_hand(job_id, actor, "drop", "UPDATE jobs SET status='dropped', finished_at=? WHERE id=? AND status IN ('dead','queued','retry')", (self.s.clock(), job_id))
