"""A vendor's statement against our books: every kind of line, and a bridge that always closes to the cent."""
import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from docintake import checks
from docintake.data import corpus, master, payables, recording
from docintake.evals import run_queue
from docintake.payments import Payments
from docintake.service import demo_run
from docintake.workflow import Denied

WEB = Path(__file__).resolve().parent.parent / "docintake" / "web"
ID = "D-1013"


@pytest.fixture
def pay():
    q = run_queue()
    for i in q.items.values():
        if i.status == "approved":
            i.status = "posted"
    return Payments(q, payables())


def kinds(r):
    return {l["ref"]: l["kind"] for l in r["lines"]}


def closes(r):
    assert r["ours"] + sum(b["cents"] for b in r["bridge"]) == r["theirs"]
    return r


def test_each_line_is_explained_and_the_bridge_closes(pay):
    r = closes(pay.statement(ID))
    assert (r["theirs"], r["ours"]) == (1279000, 1009200)
    assert kinds(r) == {"SF-117990": "review", "SF-118204": "match", "SF-118052": "match", "SF-118290": "differs", "SF-118311": "missing", "SCN-2207": "credit", "SF-118377": "review"}
    assert next(l for l in r["lines"] if l["ref"] == "SF-118377")["note"] == "We read $1,188.00"
    assert "Please send invoice SF-118311 ($940.00)" in r["message"] and "of Nov 18, 2026 shows $12,790.00" in r["message"]
    assert "SF-117990" not in r["message"]  # ours to settle, not theirs


def test_checking_a_statement_changes_nothing_on_the_desk(pay):
    before = copy.deepcopy([i.__dict__ for i in pay.q.items.values()])
    pay.statement(ID)
    assert before == [i.__dict__ for i in pay.q.items.values()]


def test_only_a_statement_can_be_checked(pay):
    with pytest.raises(Denied):
        pay.statement("D-1003")


def test_a_paid_bill_is_no_longer_owed(pay):
    pay.bills["B-2209"].update(status="paid", run="R-01")
    r = closes(pay.statement(ID))
    assert kinds(r)["SF-118052"] == "paid" and "is paid on our side" in r["message"]


def test_a_line_that_is_not_on_the_page_is_not_trusted(pay):
    line = pay.q.items[ID].ex["lines"][1]
    line["amount"] += 100  # the quote still says the old amount
    assert kinds(closes(pay.statement(ID)))["SF-118204"] == "unread"
    line.update(amount=line["amount"] - 100, evidence=None)
    assert kinds(closes(pay.statement(ID)))["SF-118204"] == "unread"


def test_a_model_may_quote_the_whole_row(pay):
    line = pay.q.items[ID].ex["lines"][1]
    line["evidence"] = "SF-118204 Invoice, Nov 4, 2026 1 1,580.00 1,580.00"
    assert kinds(pay.statement(ID))["SF-118204"] == "match"


def test_a_number_listed_twice_counts_once(pay):
    ex = pay.q.items[ID].ex
    ex["lines"].append(copy.deepcopy(ex["lines"][1]))
    r = closes(pay.statement(ID))
    assert [l["kind"] for l in r["lines"]].count("repeat") == 1 and "The lines add to $14,370.00, not $12,790.00." in r["message"]


def test_two_open_bills_with_one_number_are_both_counted(pay):
    pay.bills["B-9"] = {**pay.bills["B-2209"], "id": "B-9"}
    r = closes(pay.statement(ID))
    assert r["ours"] == 1009200 + 396000 and [l["id"] for l in r["lines"] if l["kind"] == "extra"] == ["B-9"]


def test_our_bills_they_leave_out_show_as_newer_or_as_not_listed(pay):
    base = pay.bills["B-2209"]
    pay.bills["B-7"] = {**base, "id": "B-7", "number": "SF-7", "date": "2026-11-01"}
    pay.bills["B-8"] = {**base, "id": "B-8", "number": "SF-8", "date": "2026-11-19"}
    k = kinds(closes(pay.statement(ID)))
    assert (k["SF-7"], k["SF-8"]) == ("extra", "later")


def test_a_bill_in_another_currency_is_a_difference_not_a_missing_invoice(pay):
    pay.bills["B-2209"]["currency"] = "EUR"
    r = closes(pay.statement(ID))
    assert kinds(r)["SF-118052"] == "differs" and "in our books as €3,960.00" in r["message"]


def test_a_credit_we_have_agrees(pay):
    pay.bills["B-6"] = {**pay.bills["B-2209"], "id": "B-6", "number": "SCN-2207", "cents": -15000}
    assert kinds(closes(pay.statement(ID)))["SCN-2207"] == "match"


def test_a_rejected_bill_is_said_with_its_reason(pay):
    pay.q.reject("D-1031", "maya", "Closed period.")
    r = closes(pay.statement(ID))
    assert kinds(r)["SF-117990"] == "rejected" and "We rejected SF-117990: Closed period. Please" in r["message"]


def test_a_statement_that_agrees_asks_for_nothing(pay):
    ex = pay.q.items[ID].ex
    ex["lines"] = [l for l in ex["lines"] if l["sku"] in ("SF-118204", "SF-118052")]
    ex["fields"]["total"]["value"] = 554000
    del pay.bills["B-2210"]
    r = pay.statement(ID)
    assert (r["bridge"], r["message"]) == ([], None)


def test_an_unknown_vendor_gets_no_message(pay):
    for k in ("vendor_name", "tax_id", "bank_account"):
        pay.q.items[ID].ex["fields"][k]["value"] = None
    if pay.q._vendor_of(pay.q.items[ID]) is None:
        r = closes(pay.statement(ID))
        assert (r["vendor"], r["ours"], r["message"]) == (None, 0, None)
    else:
        pytest.fail("the vendor was still recognised")


def test_the_service_and_the_api_answer_for_a_reader():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from docintake.api import service_app
    c = TestClient(service_app(demo_run()), headers={"X-User": "ivy"})
    r = c.get(f"/api/documents/{ID}/statement")
    assert r.status_code == 200 and closes(r.json())["vendor"] == "V-04"
    assert c.get("/api/documents/D-1003/statement").status_code == 409
    assert c.get("/api/documents/D-9/statement").status_code == 404
    assert c.get(f"/api/documents/{ID}/statement", headers={"X-User": "nobody"}).status_code == 401


SCENARIOS = {
    "plain": "", "paid": "bills['B-2209'].status='paid'; bills['B-2209'].run='R-01'", "currency": "bills['B-2209'].currency='EUR'",
    "twice": "bills['B-9']={...bills['B-2209'],id:'B-9'}", "later": "bills['B-8']={...bills['B-2209'],id:'B-8',number:'SF-8',date:'2026-11-19'}",
    "unread": "ex.lines[1].evidence=null; ex.lines[2].amount+=1", "repeat": "ex.lines.push({...ex.lines[1]})", "unknown": "for (const k of ['vendor_name','tax_id','bank_account']) ex.fields[k].value=null",
    "off": "ex.fields.total.value-=500; ex.fields.invoice_date.value=null; ex.fields.invoice_number.value=null",
}


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_browser_gives_the_same_answer_for_odd_books():
    """The same odd books in both engines. The edits are JavaScript; Python reads the edited books back from it."""
    world = {"master": master(), "docs": [{**d, "raw": checks.normalise(recording(d["id"]))} for d in corpus()], "payables": payables()}
    code = """
const { Desk } = require(process.argv[1]), D = JSON.parse(require("fs").readFileSync(0, "utf8")), out = {};
for (const [name, edit] of Object.entries(D.edits)) {
  const d = new Desk(structuredClone(D.world)), ex = d.get("D-1013").ex, bills = d.s.bills;
  eval(edit);
  out[name] = structuredClone({ ex, bills, posted: d.items.filter(i => i.status === "posted").map(i => i.id) });
  out[name].r = d.statement("D-1013");
}
console.log(JSON.stringify(out));"""
    run = subprocess.run(["node", "-e", code, str(WEB / "engine.js")], input=json.dumps({"world": world, "edits": SCENARIOS}), capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    for name, g in json.loads(run.stdout).items():
        q = run_queue()
        q.items[ID].ex = g["ex"]
        p = Payments(q, payables())
        p.bills = g["bills"]
        assert [i.id for i in q.items.values() if i.status == "posted"] == g["posted"]
        assert closes(p.statement(ID)) == g["r"], name
