"""Machine access: API keys, rate limits and signed webhooks.

API keys are shown once, stored as a SHA-256 hash and can be revoked; each key acts as one user, so the
same role checks apply to a script as to a person. Rate limits are a token bucket per caller. Webhooks
are signed with HMAC-SHA256 over "<timestamp>.<body>", must be fresh (5 minutes) and are accepted once
per event id, so a replayed or forged push does nothing."""
import hashlib
import hmac
import math
import secrets


def _h(key):
    return hashlib.sha256(key.encode()).hexdigest()


class ApiKeys:
    def __init__(self, store, roles):
        self.s, self.roles = store, roles

    def create(self, user_id, label, created_by):
        self.roles.user(user_id)  # unknown users can't get keys
        key = "dk_" + secrets.token_urlsafe(24)
        cur = self.s.x("INSERT INTO api_keys (prefix, hash, user_id, label, created_by, created_at) VALUES (?,?,?,?,?,?)",
                       (key[:7], _h(key), user_id, label, created_by, self.s.clock()))
        return {"id": cur.lastrowid, "key": key, "user": user_id, "label": label}

    def verify(self, key):
        r = self.s.x("SELECT id, user_id, revoked_at FROM api_keys WHERE hash=?", (_h(key or ""),)).fetchone()
        if r is None or r["revoked_at"]:
            return None
        self.s.x("UPDATE api_keys SET last_used_at=? WHERE id=?", (self.s.clock(), r["id"]))
        return r["user_id"]

    def revoke(self, key_id):
        return self.s.x("UPDATE api_keys SET revoked_at=? WHERE id=? AND revoked_at IS NULL", (self.s.clock(), key_id)).rowcount == 1

    def list(self):
        return [dict(r) for r in self.s.x("SELECT id, prefix, user_id, label, created_by, created_at, last_used_at, revoked_at FROM api_keys ORDER BY id")]


class RateLimit:
    """Token bucket: `per_minute` requests a minute per caller, with bursts up to the same number."""

    def __init__(self, clock, per_minute=120):
        self.clock, self.per_minute, self.buckets = clock, per_minute, {}

    def take(self, who):
        now = self.clock()
        if len(self.buckets) > 5000:  # callers idle for a minute have a full bucket again: forget them
            self.buckets = {k: v for k, v in self.buckets.items() if now - v[1] < 60}
        tokens, at = self.buckets.get(who, (float(self.per_minute), now))
        tokens = min(float(self.per_minute), tokens + (now - at) * self.per_minute / 60.0)
        if tokens < 1:
            self.buckets[who] = (tokens, now)
            return round((1 - tokens) * 60.0 / self.per_minute, 1)  # seconds to wait
        self.buckets[who] = (tokens - 1, now)
        return 0


def sign(secret, timestamp, body: bytes):
    return hmac.new(secret.encode(), str(timestamp).encode() + b"." + body, hashlib.sha256).hexdigest()


class Webhooks:
    WINDOW = 300

    def __init__(self, store, secret):
        self.s, self.secret = store, secret  # no secret: every push is refused

    def _log(self, source, event_id, outcome, reason=None):
        self.s.x("INSERT INTO webhook_events (at, source, event_id, outcome, reason) VALUES (?,?,?,?,?)", (self.s.clock(), source, event_id, outcome, reason))

    def check(self, source, timestamp, signature, body: bytes, event_id):
        """accepted, duplicate or rejected (with the reason). Only an accepted event should start work."""
        event_id = event_id[:200] if isinstance(event_id, str) else None
        if not self.secret:
            return "rejected", "webhooks aren't set up: set DOCINTAKE_WEBHOOK_SECRET"
        try:
            ts = float(timestamp)
            if not math.isfinite(ts):
                raise ValueError
        except (TypeError, ValueError):
            self._log(source, event_id, "rejected", "no timestamp")
            return "rejected", "no timestamp"
        if abs(self.s.clock() - ts) > self.WINDOW:
            self._log(source, event_id, "rejected", "stale timestamp")
            return "rejected", "stale timestamp"
        if not signature or not hmac.compare_digest(sign(self.secret, timestamp, body).encode(), str(signature).encode()):
            self._log(source, event_id, "rejected", "bad signature")
            return "rejected", "bad signature"
        if not event_id:
            self._log(source, event_id, "rejected", "no event id")
            return "rejected", "no event id"
        with self.s.tx():
            if self.s.x("SELECT 1 FROM webhook_events WHERE source=? AND event_id=? AND outcome='accepted'", (source, event_id)).fetchone():
                self._log(source, event_id, "duplicate")
                return "duplicate", None
            self._log(source, event_id, "accepted")
            return "accepted", None

    def recent(self, limit=50):
        return [dict(r) for r in self.s.x("SELECT * FROM webhook_events ORDER BY seq DESC LIMIT ?", (limit,))]
