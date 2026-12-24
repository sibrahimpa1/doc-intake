"""Partial deliveries, bank changes and payment runs, on the queue and through the service."""
import itertools
import json

import pytest

from docintake import checks
from docintake.data import payables
from docintake.evals import run_queue
from docintake.ledger import qbo_bill, xero_invoice
from docintake.payments import Payments, carry, cut, nacha, plan, run_dates
from docintake.platform.store import Store
from docintake.service import Service
from docintake.workflow import Denied


@pytest.fixture
def q():
    q = run_queue()
    for i in q.items.values():
        if i.status == "approved":
            q.post(i.id)
    return q


@pytest.fixture
def pay(q):
    return Payments(q, payables())


# ---------- partial deliveries ----------
def test_a_bill_can_be_paid_for_what_arrived(q):
    i = q.items["D-1027"]  # 20 billed, 14 received
    assert [o["do"] for o in q.fixes("D-1027")["po_qty"]] == ["short", "wait", "override"]
    q.short("D-1027", "maya")
    assert i.ex["short"] == {"lines": {"0": {"qty": 14, "unit_price": 3980}}, "claim": 23880, "payable": 55720, "note": "DN-1027"}
    assert i.status == "needs_approval" and "short_paid" in {c["id"] for c in i.checks}
    with pytest.raises(Denied):
        q.approve("D-1027", "maya")
    q.approve("D-1027", "tom")
    assert round(sum(x["Amount"] for x in qbo_bill(i, q.master)["Line"]) * 100) == 55720
    assert round(sum(x["Quantity"] * x["UnitAmount"] for x in xero_invoice(i, q.master)["Invoices"][0]["LineItems"]) * 100) == 55720


def test_a_price_above_the_order_is_cut_to_the_agreed_price(q):
    q.short("D-1026", "maya")
    s = q.items["D-1026"].ex["short"]
    assert (s["claim"], s["payable"]) == (12500, 198000)


def test_changing_the_bill_drops_the_short_payment(q):
    q.short("D-1027", "maya")
    q.correct_line("D-1027", "maya", 0, qty=19)
    assert "short" not in q.items["D-1027"].ex and q.items["D-1027"].status == "exception"


def test_short_pay_is_only_for_goods_and_prices(q):
    for d in ("D-1023", "D-1028", "D-1029"):
        with pytest.raises(Denied):
            q.short(d, "maya")


def test_a_waiting_bill_moves_when_the_goods_arrive(q):
    q.wait("D-1027", "maya")
    assert q.items["D-1027"].status == "on_hold"
    assert q.receive("PO-5108", "tom", "LID-16", 2, "DN 88") == []
    assert [i.id for i in q.receive("PO-5108", "tom", "LID-16", 4, "DN 91")] == ["D-1027"]
    assert q.items["D-1027"].status == "needs_approval"
    with pytest.raises(Denied, match="recorded the delivery"):
        q.items["D-1027"].editors.clear()
        q.approve("D-1027", "tom")
    for bad in ((1, "x"), (0, "x"), (-3, "x"), (True, "x"), (1, " ")):
        with pytest.raises(Denied):
            q.receive("PO-5108", "maya", "LID-16", *bad)


def test_a_fix_is_offered_only_when_the_checks_agree(q):
    assert q.fixes("D-1035")["not_on_page"][0] == {"do": "correct", "args": ["total", "$1,183.00"], "label": "Use $1,183.00 from the page"} or q.fixes("D-1035")["not_on_page"][0]["args"][0] == "total"
    for i in list(q.items.values()):
        for cid, opts in q.fixes(i.id).items():
            for o in opts:
                if o["do"] == "correct":
                    before = {c["id"] for c in i.checks}
                    q.correct(i.id, "maya", *o["args"])
                    after = {c["id"] for c in i.checks}
                    assert cid not in after or cid == "not_on_page", (i.id, o)
                    assert not (after - before - {"credit_note"}), (i.id, o)
                    q.undo(i.id, "maya")
    assert q.fixes("D-1029")["po_wrong_vendor"][0]["args"] == ["po_number", "PO-5107"]
    assert not any(o["do"] == "correct" for o in q.fixes("D-1024")["math"])  # the page doesn't print the right sum


# ---------- undo ----------
def test_undo_takes_back_the_last_step_of_the_same_person(q):
    q.correct("D-1035", "maya", "total", "1,183.00")
    with pytest.raises(Denied, match="Only Maya"):
        q.undo("D-1035", "tom")
    q.undo("D-1035", "maya")
    i = q.items["D-1035"]
    assert i.status == "exception" and i.ex["fields"]["total"]["value"] == 118800 and not i.editors and i.log_intact()
    with pytest.raises(Denied, match="Nothing to undo"):
        q.undo("D-1035", "maya")


def test_undoing_an_approval_stops_the_posting():
    s = Service()
    s.run_intake()
    s.act("tom", "approve", "D-1009")
    s.act("tom", "undo", "D-1009")
    s.jobs.run_due()
    assert s.queue.items["D-1009"].status == "needs_approval" and not s.jobs.list("dead")
    s.act("tom", "approve", "D-1009")  # and approving again posts it
    s.jobs.run_due()
    assert s.queue.items["D-1009"].status == "posted"
    with pytest.raises(Denied):
        s.act("tom", "undo", "D-1009")


def test_undo_waits_for_a_posting_in_flight():
    s = Service()
    s.run_intake()
    s.act("tom", "approve", "D-1009")
    while s.jobs.claim()["kind"] != "ledger.post":
        pass
    with pytest.raises(Denied, match="right now"):
        s.act("tom", "undo", "D-1009")


def test_approving_many_reports_each_one():
    s = Service()
    s.run_intake()
    got = {r["id"]: r for r in s.approve_many("tom", ["D-1008", "D-1009", "D-1010", "D-1035", "nope"])}
    assert got["D-1008"]["ok"] and got["D-1009"]["ok"]
    assert "limit" in got["D-1010"]["why"] and not got["D-1035"]["ok"] and not got["nope"]["ok"]


# ---------- bank changes ----------
def test_the_evidence_names_what_is_odd(q, pay):
    c = q.verify("D-1018", "maya")
    e = {x["id"]: x for x in c["evidence"]}
    assert e["sender"]["bad"] and "clearview-janitorial.example" in e["sender"]["text"]
    assert e["asks"]["bad"] and e["bank"]["bad"] and not e["routing"]["bad"]
    assert "owed" in e["owed"]["text"]


def test_a_denied_change_refuses_the_account_everywhere(q):
    c = q.verify("D-1018", "maya")
    q.call(c["id"], "maya", "no_answer")
    assert q.cases[c["id"]]["status"] == "open"
    q.call(c["id"], "maya", "denied", "Marcus Bell", "CALL-7")
    assert c["status"] == "refused" and q.master["vendors"]["V-09"]["bank"] == "123006800-6612087"
    assert "bank_refused" in {x["id"] for x in q.items["D-1018"].checks}
    q.items["D-1020"].ex["fields"]["bank_account"].update(value="026009593-7719004412", evidence=None, edited=True)
    q._evaluate(q.items["D-1020"])  # another sender with the same account
    assert "bank_refused" in {x["id"] for x in q.items["D-1020"].checks}
    with pytest.raises(Denied):
        q.verify("D-1018", "maya")


def test_a_vendor_isnt_paid_while_its_account_is_in_question(q, pay):
    before = {b["id"]: b["hold"] for b in pay.open_bills()}
    assert before["B-2212"] is None
    c = q.verify("D-1018", "maya")
    assert {b["hold"] for b in pay.open_bills() if b["vendor"] == "V-09"} == {"Bank change BC-1018"}
    with pytest.raises(Denied, match="held"):
        pay.prepare("maya", "2026-11-24", ["B-2212"])
    q.call(c["id"], "maya", "confirmed", "Marcus Bell", "CALL-7")
    q.decide(c["id"], "tom", True)
    with pytest.raises(Denied, match="can't be paid before 2026-11-23"):
        pay.prepare("maya", "2026-11-20", ["B-2212"])
    r = pay.prepare("dana", "2026-11-24", ["B-2212"])
    assert r["payments"][0]["account"].startswith("026009593")
    with pytest.raises(Denied, match="new account"):  # Tom agreed to the account, so he doesn't release its first payment
        pay.release("tom", r["id"])


# ---------- the plan ----------
def cash_of(p):
    return {c["date"]: c["cents"] for c in p["curve"]}


def test_the_plan_keeps_the_reserve_and_pays_on_time(pay):
    p = pay.plan()
    assert min(cash_of(p).values()) >= p["buffer"] and p["short"] == 0 and p["saved"] > 0
    for r in p["rows"]:
        if r["why"] in ("due", "discount"):
            assert r["date"] <= r["due"] and r["date"] in p["runs"]
        if r["why"] == "discount":
            assert r["date"] <= r["disc_by"] and r["pay"] == r["cents"] - r["discount"]
    assert pay.plan(buffer=0)["saved"] > p["saved"] > pay.plan(buffer=4000000)["saved"]


def test_the_chosen_discounts_are_the_best_possible():
    """Against every subset, on worlds small enough to try them all."""
    import random

    rnd = random.Random(7)
    pol = {"today": "2026-11-20", "pay_weekdays": [1, 4], "bank_holidays": [], "cash_buffer_cents": 0, "capital_bps": 900, "late_bps_month": 150}
    for _ in range(60):
        bills = [{"id": f"b{i}", "vendor": "v", "cents": rnd.randrange(10000, 900000), "due": f"2026-12-{rnd.randrange(5, 19):02d}", "disc_bps": rnd.choice([100, 200, 300]),
                  "disc_by": f"2026-11-{rnd.randrange(20, 30)}", "not_before": None, "hold": None} for i in range(8)]
        cash = {"as_of": "2026-11-20", "balance_cents": rnd.randrange(500000, 3000000), "flows": [{"date": "2026-12-02", "label": "in", "cents": 5000000}]}
        p = plan(bills, cash, pol)
        rows = [r for r in p["rows"] if "offer" in r and r["offer"]["gain"] > 0]
        plain = {r["id"]: r["date"] for r in plan(bills, cash, pol, discounts=False)["rows"]}
        best = 0
        for n in range(len(rows) + 1):
            for sub in itertools.combinations(rows, n):
                left, ok = cash["balance_cents"], True
                for d in ("2026-11-20", "2026-11-24", "2026-11-27", "2026-12-01"):
                    left -= sum(r["cents"] - r["offer"]["saves"] for r in sub if r["offer"]["date"] == d)
                    ok = ok and left >= 0
                if ok:
                    best = max(best, sum(r["offer"]["gain"] for r in sub))
        got = sum(r["offer"]["gain"] for r in rows if r["discount"])
        assert got == best and p["exact"] and all(plain[r["id"]] >= "2026-12-01" for r in rows)


def test_a_discount_that_costs_more_than_it_saves_is_left(q):
    pol = {**q.master["policy"], "capital_bps": 9000}
    b = {"id": "x", "vendor": "v", "cents": 100000, "due": "2026-12-18", "disc_bps": 100, "disc_by": "2026-11-24", "not_before": None, "hold": None}
    cash = {"as_of": "2026-11-20", "balance_cents": 10**8, "flows": []}
    assert plan([b], cash, pol)["rows"][0]["why"] == "costs"
    assert plan([b], cash, q.master["policy"])["rows"][0]["why"] == "discount"
    assert cut(100000, 200) == 2000 and carry(98000, 24, 900) == 579


def test_when_cash_is_short_the_plan_says_so(pay):
    p = pay.plan(buffer=20000000)
    assert p["short"] > 0 and all(r["date"] for r in p["rows"] if r["why"] not in ("held", "credit"))


def test_pins_and_skips(pay):
    p = {r["id"]: r for r in pay.plan(pins={"B-2203": "2026-11-27", "B-2215": "skip", "B-2201": "2026-01-01"})["rows"]}
    assert (p["B-2203"]["date"], p["B-2203"]["discount"]) == ("2026-11-27", 14850)
    assert p["B-2215"]["date"] is None and p["B-2201"]["why"] == "due"


def test_payment_days_skip_holidays(q):
    d = run_dates({**q.master["policy"], "bank_holidays": ["2026-11-24"]})
    assert d[:2] == ["2026-11-20", "2026-11-27"]


# ---------- payment runs ----------
def test_one_person_prepares_and_another_releases(pay):
    r = pay.prepare("maya", "2026-11-20", ["B-2215", "B-2204", "D-1007"])
    assert [p["vendor"] for p in r["payments"]] == ["V-02", "V-13"] and r["total"] == 318400 + 87400 + 98193
    with pytest.raises(Denied, match="isn't open"):
        pay.prepare("maya", "2026-11-20", ["B-2204"])
    for who, why in (("maya", "someone else"),):
        with pytest.raises(Denied, match=why):
            pay.release(who, r["id"])
    with pytest.raises(Denied):
        pay.file(r["id"])
    pay.release("tom", r["id"])
    pay.confirm("maya", r["id"], "BANK-1")
    assert pay.bills["B-2204"]["status"] == "paid" and pay.file(r["id"]) == pay.file(r["id"])
    with pytest.raises(Denied):
        pay.cancel("maya", r["id"])


def test_release_respects_the_limit_and_a_changed_account(q, pay):
    r = pay.prepare("maya", "2026-11-20", ["B-2202"])
    with pytest.raises(Denied, match="limit"):
        pay.release("tom", r["id"])
    q.master["vendors"]["V-01"]["bank"] = "021000021-9999"
    with pytest.raises(Denied, match="changed after"):
        pay.release("dana", r["id"])
    pay.cancel("maya", r["id"])
    assert pay.bills["B-2202"]["status"] == "open"


def test_a_credit_comes_off_the_next_payment(q, pay):
    q.approve("D-1012", "tom")
    q.post("D-1012")
    r = pay.prepare("maya", "2026-11-20", ["B-2204"])
    assert r["total"] == 318400 - 9240 and {b["id"] for b in r["payments"][0]["bills"]} == {"B-2204", "D-1012"}
    assert qbo_bill(q.items["D-1012"], q.master)["Line"][0]["Amount"] == 92.4


def test_prepared_money_counts_against_the_forecast(pay):
    before = pay.cash_now()["balance_cents"]
    r = pay.prepare("maya", "2026-11-20", ["B-2204"])
    assert pay.cash_now()["balance_cents"] == before - r["total"]
    pay.release("tom", r["id"])
    pay.confirm("maya", r["id"], "BK-1")  # paid, but the balance is from this morning
    assert pay.cash_now()["balance_cents"] == before - r["total"]
    pay.cash["as_of"] = "2026-11-23"  # a newer balance already includes it
    assert pay.cash_now()["balance_cents"] == before


def test_the_bank_file_is_a_valid_ach_file(q, pay):
    r = pay.prepare("maya", "2026-11-20", ["B-2215", "B-2204", "B-2202"])
    pay.release("dana", r["id"])
    lines = pay.file(r["id"]).splitlines()
    assert all(len(x) == 94 for x in lines) and len(lines) % 10 == 0
    entries = [x for x in lines if x[0] == "6"]
    batch, end = next(x for x in lines if x[0] == "8"), next(x for x in lines if x.startswith("9") and x[1:6] == "00000")
    assert len(entries) == 3 and sum(int(x[29:39]) for x in entries) == int(batch[32:44]) == int(end[43:55]) == r["total"]
    assert sum(int(x[3:11]) for x in entries) % 10**10 == int(batch[10:20]) == int(end[21:31])
    assert all(checks.squash(x[3:12]) in q.master["vendors"][p["vendor"]]["bank"] for x, p in zip(entries, r["payments"]))
    wire = {**r, "payments": [{**r["payments"][0], "method": "wire"}]}
    assert not [x for x in nacha(wire, q.master["vendors"], q.master["policy"]["ach"]).splitlines() if x[0] == "6"]


# ---------- through the service ----------
def test_cases_deliveries_and_runs_survive_a_restart_and_two_processes(tmp_path):
    a = Service(Store(str(tmp_path / "d.db")))
    a.run_intake()
    b = Service(Store(str(tmp_path / "d.db")))
    c = a.bank_case("maya", "verify", "D-1018")
    b.bank_case("maya", "call", c["id"], "confirmed", "Marcus Bell", "CALL-1")
    a.bank_case("tom", "decide", c["id"], True)
    assert b.payment_plan("ivy") and b.m["vendors"]["V-09"]["bank_from"] == "2026-11-23"
    a.act("maya", "wait", "D-1027")
    assert b.receive("tom", "PO-5108", "LID-16", 6, "DN 9")["released"] == [{"id": "D-1027", "status": "needs_approval"}]
    r = a.payment_run("maya", "prepare", "2026-11-20", ["B-2204"])
    with pytest.raises(Denied):
        b.payment_run("maya", "prepare", "2026-11-20", ["B-2204"])
    b.payment_run("tom", "release", r["id"])
    n = Service(Store(str(tmp_path / "d.db")))
    assert n.pay.runs[r["id"]]["status"] == "released" and n.queue.items["D-1027"].status == "needs_approval"
    assert n.m["pos"]["PO-5108"]["lines"][0]["received"] == 20 and n.audit.verify()["ok"]


def test_a_failed_payment_step_leaves_the_bills_open(monkeypatch):
    s = Service()
    s.run_intake()
    monkeypatch.setattr(s.audit, "record", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        s.payment_run("maya", "prepare", "2026-11-20", ["B-2204"])
    monkeypatch.undo()
    s.payment_plan("maya")
    assert s.pay.bills["B-2204"]["status"] == "open" and not s.pay.runs


def test_the_same_over_http():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from docintake.api import service_app

    s = Service()
    s.run_intake()
    s.jobs.run_due()
    c = TestClient(service_app(s))
    maya, tom, ivy = ({"X-User": u} for u in ("maya", "tom", "ivy"))
    assert c.get("/api/documents/D-1027/fixes", headers=maya).json()["fixes"]["po_qty"][0]["do"] == "short"
    assert c.post("/api/documents/D-1027/short", headers=maya).json()["status"] == "needs_approval"
    assert c.post("/api/documents/D-1027/undo", headers=maya).json()["status"] == "exception"
    assert c.post("/api/approvals", json={"ids": ["D-1008", "D-1010"]}, headers=tom).json()[1]["ok"] is False
    assert c.post("/api/approvals", json={"ids": ["D-1008"]}, headers=maya).status_code == 403
    case = c.post("/api/documents/D-1018/verify", headers=maya).json()["id"]
    assert c.post(f"/api/bank-cases/{case}/call", json={"outcome": "confirmed", "spoke_to": "M", "ref": "1"}, headers=ivy).status_code == 403
    assert c.post(f"/api/bank-cases/{case}/call", json={"outcome": "maybe"}, headers=maya).status_code == 409
    p = c.post("/api/payments/plan", json={"buffer": 4000000}, headers=ivy).json()
    assert p["buffer"] == 4000000 and c.post("/api/payments/plan", json={"buffer": -1}, headers=ivy).status_code == 422
    r = c.post("/api/payments/runs", json={"date": "2026-11-20", "bills": ["B-2204"]}, headers=maya).json()
    assert c.get(f"/api/payments/runs/{r['id']}/file", headers=tom).status_code == 409
    assert c.post(f"/api/payments/runs/{r['id']}/release", headers=maya).status_code == 403
    assert c.post(f"/api/payments/runs/{r['id']}/release", headers=tom).json()["status"] == "released"
    assert c.get(f"/api/payments/runs/{r['id']}/file", headers=tom).text.startswith("101")
    assert c.post(f"/api/payments/runs/{r['id']}/confirm", json={"ref": "B1"}, headers=maya).json()["status"] == "paid"
    assert c.post("/api/orders/PO-5108/deliveries", json={"sku": "LID-16", "qty": 6, "ref": "DN 1"}, headers=ivy).status_code == 403
    assert json.dumps(c.get("/api/bank-cases", headers=ivy).json()).count("BC-1018") >= 1


def test_split_bills_are_caught(q):
    i = q.items["D-1038"]
    assert [c["id"] for c in i.checks] == ["split"] and "D-1024" in i.checks[0]["detail"]
    q.override("D-1038", "tom", "split", "Two visits, confirmed with the kitchen")
    assert i.status == "needs_approval"


def test_a_live_service_follows_the_calendar():
    from datetime import date

    day = [date(2026, 11, 20)]
    s = Service(today=lambda: day[0])
    s.run_intake()
    assert s.payment_plan("maya")["runs"][0] == "2026-11-20"
    day[0] = date(2026, 11, 28)
    assert s.payment_plan("maya")["runs"][0] == "2026-12-01" and s.m["policy"]["today"] == "2026-11-28"
