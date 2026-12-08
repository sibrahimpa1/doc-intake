"""The review state lives in the database: a restart (every deploy) loses nothing."""
import pytest

from docintake.platform.store import Conflict, Store
from docintake.service import Service
from docintake.workflow import Denied


def fresh(path):
    return Service(Store(str(path)))


def test_restart_keeps_corrections_overrides_and_approvals(tmp_path):
    db = tmp_path / "d.db"
    a = fresh(db)
    a.update_setting("dana", "auto_post", False)
    a.run_intake()
    a.act("tom", "override", "D-1025", "tax_rate", "Vendor confirmed the new county rate", None)
    a.act("dana", "approve", "D-1025")
    a.act("maya", "correct", "D-1035", "total", "1,188.00")
    before = {k: (i.status, len(i.log)) for k, i in a.queue.items.items()}

    b = fresh(db)
    assert {k: (i.status, len(i.log)) for k, i in b.queue.items.items()} == before
    assert "maya" in b.queue.items["D-1035"].editors
    assert b.queue.items["D-1025"].overrides["tax_rate"]["by"] == "tom"
    assert set(b.other) == set(a.other)
    # the approved bill still posts after the restart, once
    job = b.post("dana", "D-1025")
    assert b.post("tom", "D-1025")["duplicate"] is True
    b.jobs.run_due()
    assert b.queue.items["D-1025"].status == "posted" and b.jobs.get(job["id"])["status"] == "done"
    # a second intake after the restart doesn't read the same mail again
    b.run_intake()
    assert len(b.queue.items) == len(a.queue.items)


def test_post_needs_an_approved_bill_and_the_right_role(tmp_path):
    s = fresh(tmp_path / "d.db")
    s.run_intake()
    with pytest.raises(Denied):
        s.post("dana", "D-1035")
    from docintake.platform.auth import Forbidden
    with pytest.raises(Forbidden):
        s.post("maya", "D-1011")


def test_stale_version_is_refused(tmp_path):
    s = fresh(tmp_path / "d.db")
    s.run_intake()
    v = s.version("D-1035")
    s.act("maya", "correct", "D-1035", "total", "1,188.00", expect_version=v)
    with pytest.raises(Conflict):
        s.act("tom", "correct", "D-1035", "total", "1,100.00", expect_version=v)


def test_api_post_line_and_if_match(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from docintake.api import service_app

    s = fresh(tmp_path / "d.db")
    s.update_setting("dana", "auto_post", False)
    s.run_intake()
    c = TestClient(service_app(s))
    h = {"X-User": "dana"}
    assert c.post("/api/documents/D-1009/post", headers=h).status_code == 409
    c.post("/api/documents/D-1009/approve", headers={"X-User": "tom"})
    r = c.post("/api/documents/D-1009/post", headers=h).json()
    assert r["duplicate"] is True  # approving already queued the posting; asking again adds nothing
    v = s.version("D-1035")
    r = c.post("/api/documents/D-1035/correct_line", json={"index": 0, "changes": {"gl": "6100"}}, headers={"X-User": "maya", "If-Match": str(v)})
    assert r.status_code == 200
    r = c.post("/api/documents/D-1035/correct", json={"field": "total", "value": "1.00"}, headers={"X-User": "maya", "If-Match": str(v)})
    assert r.status_code == 409 and "changed" in r.json()["detail"]


def test_worker_pass_runs_intake_and_jobs(tmp_path, monkeypatch, capsys):
    import json as _json
    from docintake.__main__ import main

    monkeypatch.setenv("DOCINTAKE_DB", str(tmp_path / "w.db"))
    monkeypatch.setenv("DOCINTAKE_DIGEST_HOUR", "0")
    assert main(["worker", "--once"]) == 0
    out = _json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["ran"] >= 3
    assert main(["worker", "--once"]) == 0  # the second pass doesn't queue the digest again
    s = fresh(tmp_path / "w.db")
    assert len([j for j in s.jobs.list() if j["kind"] == "digest.daily"]) == 1
