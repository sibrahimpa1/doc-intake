"""Bills that would have been paid twice, for the wrong amount or on the wrong day, and people working around the
rules. Each case went wrong before its fix."""
import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from docintake import checks
from docintake.bankcase import routing_ok
from docintake.data import corpus, master, payables, recording
from docintake.evals import run_queue
from docintake.ledger import xero_invoice
from docintake.parse import day, money, norm_number
from docintake.payments import Payments
from docintake.platform.store import Store
from docintake.service import Service
from docintake.workflow import Denied

ROOT = Path(__file__).resolve().parent.parent


def reading(doc_id="D-1004", doc=None, **fields):
    """A clean bill with some fields typed over, and its document under a new name."""
    d = {**copy.deepcopy(next(x for x in corpus() if x["id"] == doc_id)), "id": doc or "D-2001", "sha256": f"sha-{doc or 'D-2001'}"}
    ex = copy.deepcopy(recording(doc_id))
    for k, v in fields.items():
        ex["fields"][k].update(value=v, edited=True)
    return d, ex


@pytest.fixture
def q():
    return run_queue()


@pytest.fixture
def pay(q):
    for i in q.items.values():
        if i.status == "approved":
            i.status = "posted"
    p = Payments(q, payables())
    p.sync()
    return p


def ids(item):
    return {c["id"] for c in item.checks if c["level"] != "info"}


# ---------- paying twice ----------
def test_a_bill_already_open_in_the_ledger_is_a_duplicate(pay, q):
    d, ex = reading(invoice_number="CJ 3377", total=112500, subtotal=112500)
    i = q.ingest(d, ex)
    assert "dup_number" in ids(i) and "B-2212" in next(c["detail"] for c in i.checks if c["id"] == "dup_number")


def test_the_first_copy_is_a_duplicate_once_the_second_was_approved(q):
    d, ex = reading(doc="D-2001", invoice_number="CJ-9O01", total=50000)
    first = q.ingest(d, ex)  # misread, stuck on its total
    d2, ex2 = reading(doc="D-2002", invoice_number="CJ-9001", invoice_date="2026-11-18", due_date="2026-12-03")
    second = q.ingest(d2, ex2)
    second.status = "posted"
    q.correct(first.id, "maya", "total", "1,245.00")
    q.correct(first.id, "maya", "invoice_number", "CJ-9001")
    assert "dup_number" in ids(first)


def test_a_statement_with_the_same_number_doesnt_block_the_bill(q):
    d, ex = reading(doc="D-2001", invoice_number="CJ-9001")
    ex["doc_type"] = "order_confirmation"
    assert q.ingest(d, ex).status == "routed"
    d, ex = reading(doc="D-2002", invoice_number="CJ-9001", invoice_date="2026-11-18", due_date="2026-12-03")
    assert not ids(q.ingest(d, ex)) & {"dup_number", "dup_soft"}


@pytest.mark.parametrize("a,b,same", [("00418", "418", True), ("INV-00418", "inv418", True), ("１２３", "123", True), ("ФА-12", "ИН-12", False), ("請求書7", "納品書7", False), ("1000", "1", False)])
def test_invoice_numbers_in_any_script(a, b, same):
    assert (norm_number(a) == norm_number(b)) is same


def test_two_unreadable_numbers_are_not_the_same_number(q):
    for n, doc in (("№ —", "D-2001"), ("***", "D-2002")):
        d, ex = reading(doc=doc, invoice_number=n)
        assert "dup_number" not in ids(q.ingest(d, ex))


def test_the_same_goods_twice_on_one_bill(q):
    i = next(x for x in q.items.values() if x.ex["fields"]["po_number"]["value"] and x.status == "approved" and len(x.ex["lines"]) == 1 or x.id == "D-1001")
    d, ex = {**i.doc, "id": "D-2001", "sha256": "x"}, copy.deepcopy(i.raw)
    ex["lines"] = [ex["lines"][0], copy.deepcopy(ex["lines"][0])]
    m = master()
    pl = next(x for x in m["pos"][ex["fields"]["po_number"]["value"]]["lines"] if x["sku"] == ex["lines"][0]["sku"])
    pl["received"], pl["billed"] = ex["lines"][0]["qty"], 0  # enough for one of them
    over = [c for c in checks.run(d, ex, m, []) if c["id"] == "po_qty"]
    assert [c["field"] for c in over] == ["line:1"]


def test_returned_goods_dont_use_up_the_order(q):
    line = {"sku": "BAG-12", "qty": 2}
    note = {"id": "D-1012", "po": "PO-1", "status": "posted", "lines": [line], "credit": True}
    assert checks.billed_before({"sku": "BAG-12", "billed": 5}, "PO-1", [note]) == 5
    assert q.items["D-1012"].summary(q.master)["credit"] is True


# ---------- amounts, currencies and dates ----------
@pytest.mark.parametrize("text,cents", [("$0.125", 13), ("0,125", 13), ("1.2345", 123), ("1,234.567", 123457), ("45.00CR", -4500), ("−45.00", -4500), ("$-45.00", -4500), ("$(45.00)", -4500),
                                        ("1e5", None), ("2 x 45.00", None), ("٤٥", None), ("1,234", 123400), ("12.345", 1234500), ("1.234.567", 123456700), ("Total due $45.00", 4500), ("45", 4500)])
def test_amounts_as_people_and_pages_write_them(text, cents):
    assert money(text) == cents


def test_a_year_out_of_this_world_is_no_date():
    assert day("0026-11-20") is None and day("٢٠٢٦-11-20") is None and day("2026-11-20") == "2026-11-20"


def test_a_currency_without_a_rate_never_counts_as_dollars(q):
    d, ex = reading(currency="JPY", total=124500)
    i = q.ingest(d, ex)
    assert "no_rate" in ids(i)
    with pytest.raises(Denied, match="can't be overridden"):
        q.override(i.id, "dana", "no_rate", "fine")


@pytest.mark.parametrize("total", [0, -124500])
def test_a_bill_for_nothing_or_less_isnt_posted_by_itself(q, total):
    d, ex = reading(total=total, subtotal=total)
    for x in ex["lines"]:
        x["unit_price"] = x["amount"] = 0
    ex["lines"][0].update(qty=1, unit_price=total, amount=total)
    i = q.ingest(d, ex)
    assert i.status == "exception" and "not_payable" in ids(i)


def test_a_credit_note_printed_without_a_minus_still_lowers_what_we_owe(q):
    q.reject("D-1012", "maya", "Sent again")  # or it would be a possible duplicate
    d, ex = {**q.items["D-1012"].doc, "id": "D-2001", "sha256": "x"}, copy.deepcopy(recording("D-1012"))
    d["pages"] = json.loads(json.dumps(d["pages"]).replace("-92.40", "92.40").replace("-46.20", "46.20"))
    ex["fields"]["invoice_number"].update(value="CN-7720", edited=True)
    for k in ("subtotal", "total"):
        ex["fields"][k].update(value=9240, evidence="92.40")
    ex["lines"][0].update(unit_price=4620, amount=9240)
    i = q.ingest(d, ex)
    assert i.ex["fields"]["total"]["value"] == -9240 and i.ex["lines"][0]["amount"] == -9240
    assert i.status == "needs_approval"
    q.correct(i.id, "maya", "total", "92.40")
    assert i.ex["fields"]["total"]["value"] == -9240


def test_a_bill_without_a_due_date_gets_the_vendors_terms(pay, q):
    i = q.items["D-1004"]
    i.ex["fields"]["due_date"]["value"] = None
    del pay.bills["D-1004"]
    pay.sync()
    assert pay.bills["D-1004"]["date"] == "2026-11-05" and pay.bills["D-1004"]["due"] == "2026-11-20"


def test_xero_credits_are_positive(q):
    note = xero_invoice(q.items["D-1012"], q.master)["Invoices"][0]
    assert note["Type"] == "ACCPAYCREDIT" and [x["UnitAmount"] for x in note["LineItems"]] == [46.2]


def test_quickbooks_gets_a_credit_as_a_vendor_credit(q, monkeypatch):
    from docintake import ledger

    monkeypatch.setenv("QBO_ACCESS_TOKEN", "t")
    monkeypatch.setenv("QBO_REALM_ID", "1")
    sent = []

    class Answer:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, *a): return b'{"VendorCredit": {"Id": "77"}}'

    monkeypatch.setattr(ledger.urllib.request, "urlopen", lambda req, timeout: sent.append(req.full_url) or Answer())
    assert ledger.LiveLedger().post(q.items["D-1012"], q.master) == "77" and "/vendorcredit?" in sent[0]


# ---------- what the model says against what the page says ----------
@pytest.mark.parametrize("field,value", [("invoice_number", "CJ-3392"), ("bank_account", "123006800-6612088"), ("tax_id", "93-4471121"), ("invoice_number", "3391")])
def test_a_value_has_to_match_its_own_quote(field, value, q):
    d, ex = reading()
    if value == "3391":
        ex["fields"][field].update(value="339")
    else:
        ex["fields"][field].update(value=value)
    assert ("not_on_page", field) in {(c["id"], c["field"]) for c in q.ingest(d, ex).checks}


# ---------- the bank file ----------
def test_routing_numbers_that_cant_exist():
    assert routing_ok("125000024-7730118") and not routing_ok("000000000-1") and not routing_ok("990000006-1")


@pytest.mark.parametrize("account", ["123006800", "123006800-123456789012345678"])
def test_an_account_the_bank_file_cant_hold_is_held(pay, q, account):
    q.master["vendors"]["V-09"]["bank"] = account
    assert "ccount" in pay.hold({"vendor": "V-09"})
    with pytest.raises(Denied, match="held"):
        pay.prepare("maya", "2026-11-24", ["B-2212"])


def test_a_run_whose_day_has_passed_isnt_released(pay, q):
    pay.prepare("maya", "2026-11-20", ["B-2212"])
    q.master["policy"]["today"] = "2026-11-23"
    with pytest.raises(Denied, match="payment day has passed"):
        pay.release("dana", "PR-101")


# ---------- people ----------
def test_whoever_uploaded_a_bill_doesnt_approve_it(q):
    i = q.items["D-1009"]
    i.doc["uploaded_by"] = "tom"
    with pytest.raises(Denied, match="uploaded"):
        q.approve(i.id, "tom")


def test_uploads_carry_the_person(tmp_path):
    pytest.importorskip("pypdf")
    s = Service(Store(str(tmp_path / "a.db")))
    r = s.upload("tom", "bill.pdf", (ROOT / "samples" / "D-1009.pdf").read_bytes())
    assert s.s.get("uploads", r["id"])["uploaded_by"] == "tom"


@pytest.fixture
def svc(tmp_path):
    s = Service(Store(str(tmp_path / "s.db")))
    s.run_intake("maya")
    s.jobs.run_due()
    return s


def test_a_bank_decision_is_saved_on_every_bill_it_touches(svc, tmp_path):
    svc.act("maya", "correct", "D-1032", "bank_account", "026009593-7719004412 x")
    svc.act("maya", "correct", "D-1018", "bank_account", "026009593-7719004412 X")
    c = svc.bank_case("maya", "verify", "D-1018")
    svc.bank_case("maya", "call", c["id"], "denied", "Marcus Bell", "C-1")
    assert "bank_refused" in ids(svc.queue.items["D-1032"])
    again = Service(Store(str(tmp_path / "s.db")))
    assert "bank_refused" in ids(again.queue.items["D-1032"])


def test_the_digest_adds_dollars_to_dollars(svc):
    d = svc.digest("maya")
    want = sum(abs(checks.amount_usd(i.ex, svc.m)) for i in svc.queue.items.values() if i.status == "needs_approval" and i.approver == "tom")
    assert svc.queue.items["D-1011"].ex["fields"]["currency"]["value"] == "EUR"
    assert d["waiting"]["tom"]["cents"] == want


def test_money_owed_to_a_foreign_vendor_is_in_its_currency(svc):
    svc.act("maya", "correct", "D-1011", "bank_account", "CZ0000000000000000000000")
    svc.pay.bills["B-X"] = {"id": "B-X", "vendor": "V-08", "number": "1", "date": "2026-11-01", "due": "2026-12-01", "cents": 50000, "currency": "EUR", "status": "open", "run": None}
    c = svc.queue.verify("D-1011", "maya")
    assert "€500.00 owed" in next(e["text"] for e in c["evidence"] if e["id"] == "owed")


def test_a_number_typed_as_a_number_doesnt_break_the_bank_case(svc):
    svc.act("maya", "correct", "D-1018", "bank_account", 5)
    assert svc.bank_case("maya", "verify", "D-1018")["account"] == "5"


def test_broken_text_and_endless_ids_are_the_callers_mistake(svc):
    client = pytest.importorskip("fastapi.testclient").TestClient
    from docintake.api import service_app

    c, h = client(service_app(svc)), {"X-User": "dana", "content-type": "application/json"}
    assert c.post("/api/documents/D-1021/hold", content='{"reason": "\\ud800"}', headers=h).status_code == 422
    assert c.post("/api/payments/runs", content='{"date": "\\ud800", "bills": []}', headers=h).status_code == 422
    assert c.delete(f"/api/keys/{10 ** 30}", headers=h).status_code == 404
    assert svc.s.get("documents", "D-1021")["_status"] == "exception"


# ---------- the browser gives the same answers ----------
@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_the_browser_finds_the_same_problems(tmp_path, pay, q):
    from test_parity import RUNNER

    cases = []
    base = [(i.doc, i.raw) for i in q.items.values() if i.ex["doc_type"] not in checks.NOT_BILLS]
    for d, raw in base:
        for change in ("twice", "quote", "number", "ledger", "credit"):
            ex = copy.deepcopy(raw)
            if change == "twice":
                ex["lines"] = ex["lines"] * 2
            if change == "quote":
                for k in ("vendor_name", "tax_id", "bank_account", "invoice_number"):
                    ex["fields"][k]["value"] = str(ex["fields"][k]["value"])[:-1]
            if change == "number":
                ex["fields"]["invoice_number"]["value"] = "請求書 007"
            if change == "ledger":
                ex["fields"]["invoice_number"].update(value="sf118052", edited=True)
            if change == "credit":
                ex["doc_type"] = "credit_note"
                ex = checks.normalise(ex)
            cases.append({"doc": d, "ex": ex, "master": q.master, "prior": q._prior(q.items[d["id"]])})
    (tmp_path / "in.json").write_text(json.dumps(cases))
    (tmp_path / "run.js").write_text(RUNNER)
    subprocess.run(["node", str(tmp_path / "run.js"), str(ROOT / "docintake" / "web" / "rules.js"), str(tmp_path / "in.json"), str(tmp_path / "out.json")], check=True)
    for c, j in zip(cases, json.loads((tmp_path / "out.json").read_text())):
        assert checks.run(c["doc"], c["ex"], c["master"], c["prior"]) == j["checks"], c["doc"]["id"]


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_the_browser_reads_the_same_values(tmp_path):
    texts = ["$0.125", "0,125", "1.2345", "1,234.567", "45.00CR", "−45.00", "$-45.00", "$(45.00)", "1e5", "2 x 45.00", "٤٥", "1.234.567", "45.", ".5", "", "Total - 45.00", "(5)", "1,23,456.7", "0.005", "0026-11-20", "2026-02-30",
             "11/03/2026", "00418", "ФА-0012", "請求書7", "１２３", "A0B00", "№ —", "İ-01", "125000024-7730118", "000000000-1", "123006800", "990000006-1"]
    (tmp_path / "in.json").write_text(json.dumps(texts))
    js = "const R=require(process.argv[1]),E=require(process.argv[2]);console.log(JSON.stringify(JSON.parse(require('fs').readFileSync(process.argv[3])).map(t=>[R.money(t),R.day(t),R.normNumber(t),E.routingOk(t)])))"
    web = ROOT / "docintake" / "web"
    out = subprocess.run(["node", "-e", js, str(web / "rules.js"), str(web / "engine.js"), str(tmp_path / "in.json")], check=True, capture_output=True, text=True).stdout
    assert json.loads(out) == [[money(t), day(t), norm_number(t), routing_ok(t)] for t in texts]
