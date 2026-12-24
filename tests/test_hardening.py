"""Each test here stands for a hole or a race that was found in the service and closed."""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from docintake.data import corpus, recording
from docintake.ledger import qbo_bill, xero_invoice
from docintake.evals import run_queue
from docintake.platform.access import sign
from docintake.platform.audit import Audit
from docintake.platform.jobs import Jobs
from docintake.platform.store import Store
from docintake.service import Service, cell
from docintake.workflow import Denied

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


class Clock:
    t = 1_800_000_000.0

    def __call__(self):
        return self.t


def client(svc):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from docintake.api import service_app

    return TestClient(service_app(svc))


def running(path=None):
    s = Service(Store(str(path))) if path else Service()
    s.run_intake()
    return s


# ---------- two processes on one database ----------
def test_the_worker_posts_what_the_api_approved(tmp_path):
    api = running(tmp_path / "d.db")
    worker = Service(Store(str(tmp_path / "d.db")))
    api.act("tom", "approve", "D-1009")
    worker.jobs.run_due()  # the worker had this bill in memory as "needs approval"
    assert worker.queue.items["D-1009"].status == "posted"
    with pytest.raises(Denied):  # and the API sees the posting before it acts again
        api.act("tom", "reject", "D-1009", "too late")
    assert api.queue.items["D-1009"].posted_ref == worker.queue.items["D-1009"].posted_ref


def test_two_reviewers_in_two_processes_dont_lose_an_update(tmp_path):
    a = running(tmp_path / "d.db")
    b = Service(Store(str(tmp_path / "d.db")))
    a.act("maya", "correct", "D-1035", "due_date", "2026-12-20")
    b.act("tom", "correct_line", "D-1035", 0, {"gl": "6900"})
    c = Service(Store(str(tmp_path / "d.db"))).queue.items["D-1035"]
    assert c.ex["fields"]["due_date"]["value"] == "2026-12-20" and c.ex["lines"][0]["gl"] == "6900" and c.editors == {"maya", "tom"}


def test_a_failed_action_leaves_no_trace_in_memory_or_on_disk(monkeypatch):
    s = running()
    entries = len(s.audit.entries(limit=1000))
    monkeypatch.setattr(s, "_enqueue_post", lambda *a: 1 / 0)  # dies after the approval was saved
    with pytest.raises(ZeroDivisionError):
        s.act("tom", "approve", "D-1009")
    monkeypatch.undo()
    assert s.s.get("documents", "D-1009")["_status"] == "needs_approval" and len(s.audit.entries(limit=1000)) == entries
    assert s.act("tom", "approve", "D-1009").status == "approved"


def test_the_audit_chain_holds_with_writers_in_two_connections(tmp_path):
    logs = [Audit(Store(str(tmp_path / "a.db"))) for _ in range(2)]
    ts = [threading.Thread(target=lambda a=a: [a.record("u", "x", str(i)) for i in range(40)]) for a in logs]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert logs[0].verify()["ok"] and logs[0].head()["seq"] == 80


# ---------- jobs ----------
def test_a_job_whose_worker_died_is_picked_up_when_the_lease_ends():
    c = Clock()
    j = Jobs(Store(clock=c))
    ran = []
    j.handler("work")(lambda p, job: ran.append(job["attempts"]))
    j.enqueue("work", {})
    lost = j.claim()  # this worker never comes back
    assert j.run_due() == []
    c.t += j.LEASE + 1
    assert j.run_due()[0]["status"] == "done" and ran == [2]
    assert j._run(lost) and j.get(lost["id"])["status"] == "done"  # the late finisher doesn't overwrite the result


def test_only_one_worker_wins_a_job(tmp_path):
    a, b = (Jobs(Store(str(tmp_path / "j.db"))) for _ in range(2))
    a.enqueue("work", {})
    assert [bool(a.claim()), bool(b.claim())] == [True, False]
    assert b.enqueue("x", {}, key="k")["duplicate"] is False and a.enqueue("x", {}, key="k")["duplicate"] is True


def test_reading_a_document_twice_keeps_what_people_did():
    s = running()
    s.act("maya", "correct", "D-1035", "total", "1,183.00")
    s.jobs.enqueue("document.process", {"id": "D-1035", "source": "gmail"})
    s.jobs.run_due()
    assert s.queue.items["D-1035"].ex["fields"]["total"]["value"] == 118300


# ---------- review rules ----------
def test_an_override_covers_only_the_problem_that_was_seen():
    q = run_queue()
    q.override("D-1024", "tom", "math", "Vendor confirmed the total")
    assert q.items["D-1024"].status == "needs_approval"
    q.correct("D-1024", "maya", "total", "9,380.30")
    assert q.items["D-1024"].status == "exception" and not q.items["D-1024"].overrides


def test_a_line_change_is_all_or_nothing():
    q = run_queue()
    with pytest.raises(Denied):
        q.correct_line("D-1026", "maya", 0, unit_price="396.00", gl="9999")
    line = q.items["D-1026"].ex["lines"][0]
    assert line["unit_price"] == 42100 and "maya" not in q.items["D-1026"].editors


def test_approval_checks_again_against_receipts_taken_meanwhile():
    q = run_queue()
    early, late = q.items["D-1008"], q.items["D-1030"]  # the same dairy; both ask for milk
    late.ex["fields"]["po_number"].update(value="PO-5104", evidence="PO-5104", edited=True)
    q._evaluate(late)
    late.status = "posted"
    assert early.status == "needs_approval"
    q.approve(early.id, "tom")
    assert "po_qty" in {c["id"] for c in early.checks} and early.status == "exception"


def test_zero_is_a_value():
    q = run_queue()
    q.correct("D-1025", "maya", "tax", "0.00")
    assert q.items["D-1025"].ex["fields"]["tax"]["value"] == 0


# ---------- what leaves the building ----------
def test_ledger_payloads_add_up_to_the_bill():
    q = run_queue()
    for i in q.items.values():
        if i.status == "approved" and i.ex["doc_type"] == "invoice":
            total = i.ex["fields"]["total"]["value"]
            assert round(sum(x["Amount"] for x in qbo_bill(i, q.master)["Line"]) * 100) == total
            assert round(sum(x["Quantity"] * x["UnitAmount"] for x in xero_invoice(i, q.master)["Invoices"][0]["LineItems"]) * 100) == total


def test_exports_cant_carry_formulas():
    assert cell("=HYPERLINK(1)") == "'=HYPERLINK(1)" and cell("@x")[0] == "'" and cell("Old Mill") == "Old Mill" and cell(None) == ""
    s = running()
    s.act("maya", "correct", "D-1020", "vendor_name", "=cmd|'/c calc'!A1")
    row = next(r for r in s.export_csv("documents").splitlines() if r.startswith("D-1020"))
    assert "'=cmd" in row


# ---------- the HTTP surface ----------
def test_header_sign_in_is_off_unless_asked_for(monkeypatch, tmp_path):
    from docintake.api import open_service

    monkeypatch.setenv("DOCINTAKE_DB", str(tmp_path / "d.db"))
    monkeypatch.delenv("DOCINTAKE_AUTH", raising=False)
    monkeypatch.delenv("DOCINTAKE_WEBHOOK_SECRET", raising=False)
    s = open_service()
    c = client(s)
    assert c.get("/api/documents", headers={"X-User": "dana"}).status_code == 401
    assert c.get("/api/types").status_code == 401
    # the development webhook secret is public, so it opens nothing here
    body = b'{"id": "e1"}'
    now = s.s.clock()
    h = {"X-Docket-Timestamp": str(now), "X-Docket-Signature": sign("dev-webhook-secret", now, body)}
    assert c.post("/api/webhooks/gmail", content=body, headers=h).status_code == 401
    monkeypatch.setenv("DOCINTAKE_WEBHOOK_SECRET", "dev-webhook-secret")
    assert open_service().webhooks.secret == ""


def test_every_route_needs_a_caller():
    c = client(running())
    open_routes = {"/api/health", "/api/ready", "/api/openapi.json", "/api/webhooks/{source}"}
    checked = 0
    for r in c.app.routes:
        if r.path in open_routes and r.path != "/api/webhooks/{source}":
            continue
        for m in r.methods - {"HEAD", "OPTIONS"}:
            if (r.path, m) == ("/api/webhooks/{source}", "POST"):
                continue
            url = r.path.replace("{job_id}", "1").replace("{key_id}", "1").replace("{", "").replace("}", "")
            assert c.request(m, url, json={} if m in ("POST", "PUT") else None).status_code in (401, 429), (m, r.path)
            checked += 1
    assert checked > 20


def test_guessing_keys_is_slowed_down():
    c = client(running())
    codes = [c.get("/api/audit", headers={"X-API-Key": f"dk_{i}"}).status_code for i in range(40)]
    assert codes[0] == 401 and codes[-1] == 429
    assert c.get("/api/documents", headers={"X-User": "maya"}).status_code == 200  # people who signed in aren't affected


def test_bodies_are_capped_and_answers_carry_security_headers():
    c = client(running())
    r = c.post("/api/documents/D-1035/correct", content=b'{"field":"total","value":"' + b"9" * 300_000 + b'"}', headers={"X-User": "maya", "Content-Type": "application/json"})
    assert r.status_code == 413 and r.headers["x-content-type-options"] == "nosniff"
    ok = c.get("/api/health")
    assert "default-src 'none'" in ok.headers["content-security-policy"] and ok.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("body", [{"field": "total", "value": {"a": 1}}, {"field": ["total"], "value": "1"}, {"field": "nope", "value": "1"}, {"field": "vendor_name", "value": "x" * 500}, {}])
def test_odd_input_is_refused_not_a_crash(body):
    c = client(running())
    assert c.post("/api/documents/D-1035/correct", json=body, headers={"X-User": "maya"}).status_code in (409, 422)


def test_settings_are_checked():
    c = client(running())
    for key, bad in (("auto_post", "yes"), ("notify_channel", "javascript:1"), ("retention_days", 1), ("intake_sources", "x"), ("ledger", "sage"), ("nope", 1)):
        assert c.put(f"/api/settings/{key}", json={"value": bad}, headers={"X-User": "dana"}).status_code == 409, key
    assert c.post("/api/jobs/99999/retry", headers={"X-User": "dana"}).status_code == 404


# ---------- uploads ----------
def test_upload_reads_a_pdf_once_and_checks_it():
    pytest.importorskip("pypdf")
    s = running()
    c, h = client(s), {"X-User": "maya"}
    blob = (SAMPLES / "D-1009.pdf").read_bytes()
    r = c.post("/api/documents", files={"file": ("../../etc/Bill 9.pdf", blob, "application/pdf")}, headers=h)
    assert r.status_code == 202 and r.json()["duplicate"] is False
    assert c.post("/api/documents", files={"file": ("again.pdf", blob, "application/pdf")}, headers=h).json()["duplicate"] is True
    s.jobs.run_due()
    d = c.get(f"/api/documents/{r.json()['id']}", headers=h).json()
    assert d["_status"] == "exception" and "dup_exact" in d["checks"]  # it came by email before
    assert d["state"]["doc"]["file"] == "Bill 9.pdf" and "_bytes" not in d["state"]["doc"]
    assert c.post("/api/documents", files={"file": ("a.pdf", blob, "application/pdf")}, headers={"X-User": "ivy"}).status_code == 403


def test_upload_refuses_what_isnt_a_readable_pdf(monkeypatch):
    pytest.importorskip("pypdf")
    from docintake import extract

    c, h = client(running()), {"X-User": "maya"}
    for blob in (b"MZ not a pdf", b"%PDF-1.4 garbage"):
        assert c.post("/api/documents", files={"file": ("a.pdf", blob, "application/pdf")}, headers=h).status_code == 422
    monkeypatch.setattr(extract, "MAX_PAGES", 1)
    two_pages = (SAMPLES / "D-1008.pdf").read_bytes()
    assert "pages" in c.post("/api/documents", files={"file": ("a.pdf", two_pages, "application/pdf")}, headers=h).json()["detail"]


def test_a_document_the_model_cant_read_goes_to_manual_entry():
    pytest.importorskip("pypdf")
    s = running()
    r = s.upload("maya", "unknown.pdf", (SAMPLES / "D-1009.pdf").read_bytes() + b"\n%changed")
    s.jobs.run_due()
    it = s.queue.items[r["id"]]
    assert it.status == "exception" and "missing_field" in {c["id"] for c in it.checks}


def test_model_output_of_the_wrong_type_becomes_a_missing_value():
    from docintake import checks

    ex = recording("D-1009")
    ex["fields"]["total"]["value"], ex["fields"]["invoice_date"]["value"] = "seven thousand", "someday"
    checks.normalise(ex)
    assert ex["fields"]["total"]["value"] is None and ex["fields"]["invoice_date"]["value"] is None


def test_every_recording_is_already_normal():
    from docintake import checks

    for d in corpus():
        ex = recording(d["id"])
        assert checks.normalise(json.loads(json.dumps(ex))) == ex


def test_the_first_key_comes_from_the_console(monkeypatch, tmp_path, capsys):
    from docintake.__main__ import main

    monkeypatch.setenv("DOCINTAKE_DB", str(tmp_path / "d.db"))
    assert main(["key", "dana"]) == 0
    key = capsys.readouterr().out.strip().splitlines()[-1]
    assert Service(Store(str(tmp_path / "d.db"))).keys.verify(key) == "dana"
    assert main(["key", "nobody"]) == 1


def test_an_account_number_typed_as_an_amount_is_refused():
    q = run_queue()
    for call in (lambda: q.correct("D-1035", "maya", "total", "026009593-7719004412"), lambda: q.correct_line("D-1035", "maya", 0, amount="7719004412000"), lambda: q.correct_line("D-1035", "maya", 0, unit_price=10 ** 13)):
        with pytest.raises(Denied, match="amount"):
            call()
    assert not q.items["D-1035"].editors


def test_importing_the_api_builds_no_service_and_logs_are_written_once(tmp_path):
    """The worker imports the API module; a second service there wrote every log line twice."""
    code = ("import io, os, logging; from docintake.platform import logs; import docintake.api as a; assert 'service' not in vars(a);"
            "s = io.StringIO(); logs.setup(stream=s); logs.setup(stream=s); logging.getLogger('worker').info('once'); assert s.getvalue().count('once') == 1, s.getvalue()")
    subprocess.run([sys.executable, "-c", code], check=True, env={**os.environ, "DOCINTAKE_DB": str(tmp_path / "x.db")}, cwd=str(Path(__file__).parent.parent))


def test_the_page_runs_only_its_own_script(tmp_path):
    """The content policy names the hash of the one script; there is no inline handler a document's text could become."""
    import base64
    import hashlib
    import re

    from docintake.evals import score
    from docintake.site import build
    from docintake.service import demo_run

    q = run_queue()
    q.items["D-1001"].raw["fields"]["vendor_name"]["value"] = "</script><script>alert(1)</script>"
    page = build(q, score(q), tmp_path / "index.html", demo_run()).read_text(encoding="utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", page, re.S)
    assert len(scripts) == 1 and "sha256-" + base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode() in page
    assert "alert(1)</script>" not in page and "default-src 'none'" in page and "unsafe-eval" not in page
    assert not re.search(r"\son(click|load|error|change)\s*=", scripts[0])
