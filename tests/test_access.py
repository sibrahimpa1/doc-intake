"""API keys, rate limits, signed webhooks and ordered migrations."""
import json
import sqlite3

import pytest

from docintake.platform.access import RateLimit, sign
from docintake.platform.store import MIGRATIONS, SCHEMA_VERSION, Store
from docintake.service import Service
from docintake.workflow import Denied


class Clock:
    t = 1_800_000_000.0

    def __call__(self):
        return self.t


def svc():
    c = Clock()
    return Service(Store(clock=c)), c


def test_migrations_run_in_order_once_and_upgrade_an_old_database(tmp_path):
    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)
    for sql in MIGRATIONS[0][1]:  # a database from before migrations existed
        db.execute(sql)
    db.execute("INSERT INTO settings VALUES ('ledger', '\"xero\"', 0)")
    db.commit()
    db.close()
    s = Store(path)
    assert s.schema_version() == SCHEMA_VERSION and s.setting("ledger") == "xero"
    assert s.migrate() == []  # nothing left to apply
    assert s.x("SELECT COUNT(*) FROM migrations").fetchone()[0] == len(MIGRATIONS)


def test_keys_are_hashed_act_as_one_user_and_can_be_revoked():
    s, _ = svc()
    k = s.create_key("dana", "tom", "ERP sync")
    assert s.keys.verify(k["key"]) == "tom"
    assert k["key"] not in json.dumps(s.keys.list())
    s.revoke_key("dana", k["id"])
    assert s.keys.verify(k["key"]) is None
    from docintake.platform.auth import Forbidden
    with pytest.raises(Forbidden):
        s.create_key("tom", "tom", "my own key")
    with pytest.raises(Denied):
        s.create_key("dana", "tom", " ")
    assert [e["action"] for e in s.audit.entries()][:2] == ["apikey.revoked", "apikey.created"]


def test_rate_limit_refills_over_time():
    c = Clock()
    r = RateLimit(c, per_minute=60)
    assert all(r.take("a") == 0 for _ in range(60))
    assert r.take("a") > 0 and r.take("b") == 0
    c.t += 2
    assert r.take("a") == 0


def test_webhooks_need_a_fresh_signature_and_run_once():
    s, c = svc()
    body = json.dumps({"id": "evt-1", "history": 812}).encode()
    good = sign("dev-webhook-secret", c.t, body)
    assert s.push("gmail", c.t, good, body, "evt-1")["outcome"] == "accepted"
    assert s.push("gmail", c.t, good, body, "evt-1")["outcome"] == "duplicate"
    assert s.push("gmail", c.t, "0" * 64, body, "evt-2") == {"outcome": "rejected", "reason": "bad signature"}
    assert s.push("gmail", c.t - 900, sign("dev-webhook-secret", c.t - 900, body), body, "evt-3")["reason"] == "stale timestamp"
    assert len([j for j in s.jobs.list() if j["kind"] == "intake.poll"]) == 1
    assert {e["outcome"] for e in s.webhooks.recent()} == {"accepted", "duplicate", "rejected"}


def test_api_keys_limits_and_webhooks_over_http(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from docintake.api import service_app

    s, c = svc()
    s.run_intake()
    app = TestClient(service_app(s))
    assert app.get("/api/documents").status_code == 401
    key = app.post("/api/keys", json={"user": "ivy", "label": "Audit export"}, headers={"X-User": "dana"}).json()["key"]
    assert app.get("/api/audit", headers={"X-API-Key": key}).status_code == 200
    assert app.post("/api/documents/D-1009/approve", headers={"X-API-Key": key}).status_code == 403  # an auditor's key can't approve
    assert app.get("/api/audit", headers={"X-API-Key": "dk_wrong"}).status_code == 401
    s.allow_user_header = False
    assert app.get("/api/audit", headers={"X-User": "dana"}).status_code == 401
    s.limits.per_minute = 3
    s.limits.buckets.clear()
    codes = [app.get("/api/audit", headers={"X-API-Key": key}).status_code for _ in range(4)]
    assert codes[-1] == 429
    body = json.dumps({"id": "evt-9"}).encode()
    h = {"X-Docket-Timestamp": str(c.t), "X-Docket-Signature": sign("dev-webhook-secret", c.t, body)}
    assert app.post("/api/webhooks/drive", content=body, headers=h).json()["outcome"] == "accepted"
    assert app.post("/api/webhooks/drive", content=body, headers={**h, "X-Docket-Signature": "x"}).status_code == 401
