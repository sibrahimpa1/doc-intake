import pytest

from docintake.service import Service, demo_run
from docintake.platform.auth import Forbidden
from docintake.workflow import Denied


@pytest.fixture(scope="module")
def svc():
    return demo_run()


def test_every_document_lands_somewhere(svc):
    counts = svc.s.counts("documents")
    assert sum(counts.values()) == 46 and "needs_type" not in counts


def test_outage_retries_then_posts_once(svc):
    posts = [j for j in svc.jobs.list() if j["kind"] == "ledger.post" and j["status"] == "done"]
    assert any(j["attempts"] == 2 for j in posts)
    keys = [c["key"] for c in svc.adapters["quickbooks"].calls]
    assert len(svc.adapters["quickbooks"].posted) == len(set(keys))


def test_duplicate_webhook_is_ignored(svc):
    assert len([j for j in svc.jobs.list() if j["idempotency_key"] == "process:D-1001"]) == 1


def test_refused_posting_is_parked_dead(svc):
    dead = svc.jobs.list("dead")
    assert [j["payload"]["id"] for j in dead] == ["D-1013"] and "routed" in dead[0]["last_error"]


def test_audit_is_intact_and_records_denials(svc):
    assert svc.audit.verify()["ok"]
    actions = {(e["actor"], e["action"]) for e in svc.audit.entries(limit=1000)}
    assert ("maya", "denied") in actions and ("dana", "settings.changed") in actions and ("dana", "document.approve") in actions


def test_roles_are_enforced():
    s = Service()
    s.run_intake()
    with pytest.raises(Forbidden):
        s.act("maya", "approve", "D-1008")
    with pytest.raises(Forbidden):
        s.update_setting("tom", "ledger", "xero")
    with pytest.raises(Forbidden):
        s.act("ivy", "correct", "D-1035", "total", "1.00")


def test_contract_with_errors_cant_be_filed(svc):
    with pytest.raises(Denied):
        svc.file_other("dana", "C-202", "filed")


def test_xero_switch_posts_to_xero():
    s = Service()
    s.update_setting("dana", "ledger", "xero")
    s.run_intake()
    for _ in range(3):
        s.jobs.run_due()
    assert s.adapters["xero"].posted and not s.adapters["quickbooks"].posted


def test_api(svc):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from docintake.api import service_app

    c = TestClient(service_app(svc))
    assert c.get("/api/health").json() == {"ok": True} and c.get("/api/ready").status_code == 200
    assert c.get("/api/audit", headers={"X-User": "ivy"}).json()["verify"]["ok"]
    assert c.get("/api/jobs", headers={"X-User": "maya"}).status_code == 403
    assert c.get("/api/jobs", headers={"X-User": "ivy"}).json()["counts"]["dead"] == 1
    r = c.post("/api/documents/D-1009/approve", headers={"X-User": "maya"})
    assert r.status_code == 403
    assert c.put("/api/settings/auto_post", json={"value": False}, headers={"X-User": "dana"}).json() == {"auto_post": False}
    dead = c.get("/api/jobs?status=dead", headers={"X-User": "dana"}).json()["jobs"][0]
    assert c.post(f"/api/jobs/{dead['id']}/drop", headers={"X-User": "dana"}).json()["status"] == "dropped"
    assert c.post("/api/documents/C-202/filed", headers={"X-User": "dana"}).status_code == 409
