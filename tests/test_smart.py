"""Spend watch, GL memory and the morning digest."""
import pytest

from docintake.platform.store import Store
from docintake.service import Service
from docintake.smart import SpendWatch, tokens
from docintake.workflow import Denied


@pytest.fixture
def svc():
    s = Service()
    s.run_intake()
    for _ in range(3):
        s.jobs.run_due()
    return s


def test_spend_watch_needs_history_and_a_real_gap():
    w = SpendWatch([{"vendor": "V", "total": t} for t in (60000, 62000, 65000, 70000)])
    assert w.look("V", 175000)["unusual"] and not w.look("V", 120000)["unusual"]
    assert w.look("V", 90000)["why"].startswith("within")
    assert w.look("other", 999999) is None  # no history, no opinion
    small = SpendWatch([{"vendor": "S", "total": t} for t in (1000, 1000, 1000, 1000)])
    assert not small.look("S", 5000)["unusual"]  # 5x, but only $40 more: not worth a person's time


def test_unusual_electric_bill_is_held_not_auto_posted(svc):
    it = svc.queue.items["D-1005"]
    assert it.status == "needs_approval" and it.approver == "tom" and it.posted_ref is None
    assert any(e["action"] == "held for a second look" for e in it.log)
    assert not any(c.get("key") == "bill:D-1005" for c in svc.adapters["quickbooks"].calls)
    assert svc.s.get("documents", "D-1005")["signals"]["ratio"] > 2.5
    # a manager approves it and it posts once
    svc.act("tom", "approve", "D-1005")
    svc.jobs.run_due()
    assert svc.queue.items["D-1005"].status == "posted"


def test_clean_bills_inside_the_usual_range_still_post(svc):
    assert all(svc.queue.items[d].status == "posted" for d in ("D-1001", "D-1002", "D-1003", "D-1004", "D-1006", "D-1007"))


def test_gl_memory_suggests_from_the_most_telling_word(svc):
    (s,) = svc.gl_suggestions()
    assert (s["doc"], s["from"], s["gl"], s["words"]) == ("D-1024", "6800", "1500", ["compressor"])
    assert tokens("Walk-in cooler compressor, installed") == ["compressor", "cooler", "walk"]


def test_bulk_apply_previews_then_applies_and_undoes(svc):
    pre = svc.apply_gl("maya", preview=True)
    assert pre["preview"] and svc.queue.items["D-1024"].ex["lines"][0].get("gl") is None
    done = svc.apply_gl("maya", preview=False)
    assert svc.queue.items["D-1024"].ex["lines"][0]["gl"] == "1500" and not svc.gl_suggestions()
    svc.undo_gl("maya", done["batch"])
    assert svc.queue.items["D-1024"].ex["lines"][0]["gl"] == "6800"
    with pytest.raises(Denied):
        svc.undo_gl("maya", done["batch"])
    from docintake.platform.auth import Forbidden
    with pytest.raises(Forbidden):
        svc.apply_gl("ivy", preview=False)


def test_a_reviewers_correction_teaches_the_memory(svc):
    assert not [x for x in svc.gl_suggestions() if x["doc"] == "D-1036"]
    for _ in range(2):  # two corrections of the same kind
        svc.gl.learn("V-07", "Laptop setup, 3 units", "1500")
    svc.act("tom", "correct_line", "D-1031", 0, {"gl": "6900"})  # a correction through the service is learned too
    assert any(r["token"] == "seattle" and r["gl"] == "6900" for r in svc.gl.rules("V-04", 50))
    svc.act("tom", "correct_line", "D-1019", 0, {"gl": "6900"})  # a look-alike vendor teaches nothing
    assert [x["gl"] for x in svc.gl_suggestions() if x["doc"] == "D-1036"] == ["1500"]


def test_memory_survives_a_restart(tmp_path):
    a = Service(Store(str(tmp_path / "m.db")))
    a.gl.learn("V-09", "Window washing, exterior", "6800", 5)
    b = Service(Store(str(tmp_path / "m.db")))
    assert b.gl.suggest("V-09", "Window washing", "6500")["gl"] == "6800"


def test_digest_goes_out_once_a_day(svc):
    assert svc.schedule_digest()["duplicate"] is False and svc.schedule_digest()["duplicate"] is True
    svc.jobs.run_due()
    text = svc.adapters["slack"].calls[-1]["text"]
    assert text.startswith("*AP morning summary") and "D-1005" in text and "C-201" in text
    d = svc.s.get("digests", svc.today.isoformat())
    assert d["waiting"]["tom"]["count"] >= 1 and "D-1005" in d["unusual"]


def test_smart_endpoints():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from docintake.api import service_app

    s = Service()
    s.run_intake()
    c = TestClient(service_app(s))
    assert c.get("/api/gl/suggestions", headers={"X-User": "ivy"}).json()[0]["doc"] == "D-1024"
    assert c.post("/api/gl/apply", json={"preview": False}, headers={"X-User": "ivy"}).status_code == 403
    r = c.post("/api/gl/apply", json={"preview": False}, headers={"X-User": "maya"}).json()
    assert c.post(f"/api/gl/undo/{r['batch']}", headers={"X-User": "maya"}).json()["undone"] == 1
    assert "AP morning summary" in c.get("/api/digest", headers={"X-User": "maya"}).json()["text"]
