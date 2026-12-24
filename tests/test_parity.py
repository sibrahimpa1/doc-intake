"""The browser re-checks as you type, so its rules must agree with the Python rules exactly."""
import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from docintake import checks
from docintake.data import corpus, master, recording

ROOT = Path(__file__).resolve().parent.parent
RUNNER = """
const R = require(process.argv[2]), fs = require('fs');
const cases = JSON.parse(fs.readFileSync(process.argv[3]));
const out = cases.map(c => { const r = R.run(c.doc, c.ex, c.master, c.prior); return {checks: r, route: R.route(c.ex, r, c.master, [], false), usd: R.amountUsd(c.ex, c.master)}; });
fs.writeFileSync(process.argv[4], JSON.stringify(out));
"""


def cases():
    m, prior, out = master(), [], []
    for d in corpus():
        ex = recording(d["id"])
        out.append({"doc": d, "ex": ex, "master": m, "prior": copy.deepcopy(prior)})
        r = checks.route(ex, checks.run(d, ex, m, prior), m)
        f = ex["fields"]
        prior.append({"id": d["id"], "sha256": d["sha256"], "vendor": checks.match_vendor(f["vendor_name"]["value"], f["tax_id"]["value"], m)["id"],
                      "number": f["invoice_number"]["value"], "total": f["total"]["value"], "date": f["invoice_date"]["value"], "po": f["po_number"]["value"], "lines": ex["lines"], "status": r["status"]})
    # edited variants: wrong values typed by a reviewer
    for c in list(out)[:14]:
        e = copy.deepcopy(c)
        e["ex"]["fields"]["total"].update(value=(e["ex"]["fields"]["total"]["value"] or 0) + 1234, edited=True)
        e["ex"]["fields"]["due_date"].update(value="2026-01-01", edited=True)
        e["ex"]["lines"] = e["ex"]["lines"][:-1]
        out.append(e)
    return out


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_browser_rules_match_python(tmp_path):
    cs = cases()
    (tmp_path / "in.json").write_text(json.dumps(cs))
    (tmp_path / "run.js").write_text(RUNNER)
    subprocess.run(["node", str(tmp_path / "run.js"), str(ROOT / "docintake" / "web" / "rules.js"), str(tmp_path / "in.json"), str(tmp_path / "out.json")], check=True)
    js = json.loads((tmp_path / "out.json").read_text())
    for c, j in zip(cs, js):
        py = checks.run(c["doc"], c["ex"], c["master"], c["prior"])
        assert py == j["checks"], c["doc"]["id"]
        assert checks.route(c["ex"], py, c["master"]) == j["route"]
        assert checks.amount_usd(c["ex"], c["master"]) == j["usd"]


# ---------- a whole working day, in both engines ----------
PLAYER = """
const { Desk } = require(process.argv[2]), fs = require('fs');
const { world, ops } = JSON.parse(fs.readFileSync(process.argv[3]));
const d = new Desk(world), out = [];
const state = () => ({
  items: d.items.map(i => ({ id: i.id, status: i.status, approver: i.approver, approved_by: i.approved_by, checks: i.checks, overrides: Object.keys(i.overrides).sort(), editors: [...i.editors].sort(),
    waiting: i.waiting, short: i.ex.short || null, log: i.log.map(e => [e.who, e.action]) })),
  cases: d.s.cases, runs: d.s.runs, bills: d.s.bills, vendors: d.m.vendors, pos: d.m.pos, refused: d.m.refused_accounts });
for (const [name, ...args] of ops) {
  let error = null, value = null;
  try {
    if (name === "correct_line") d.correctLine(...args);
    else if (name === "release_run") d.releaseRun(...args);
    else if (name === "plan") value = d.plan(...args);
    else if (name === "fixes") value = d.fixes(...args);
    else if (name === "match") value = d.match(...args);
    else if (name === "statement") value = d.statement(...args);
    else if (name === "file") value = d.file(...args);
    else if (name === "payloads") value = [d.qbo(d.get(args[0])), d.xero(d.get(args[0]))];
    else d[name](...args);
  } catch (e) { if (e.constructor.name !== "Denied") throw e; error = e.message; }
  out.push(JSON.parse(JSON.stringify({ error, value, state: state() })));
}
fs.writeFileSync(process.argv[4], JSON.stringify(out));
"""


class Py:
    """The Python side of the same calls."""

    def __init__(self):
        from docintake.data import payables
        from docintake.evals import run_queue
        from docintake.payments import Payments

        self.q = run_queue()
        self.q.master.setdefault("refused_accounts", {})
        self.p = Payments(self.q, payables())

    def do(self, name, *a):
        from docintake.ledger import qbo_bill, xero_invoice

        q, p = self.q, self.p
        if name == "post":
            i = q._get(a[0], "approved")
            i.posted_ref, i.status, i.before = a[2], "posted", None
            i.record(a[1], "posted", a[2])
            p.sync()
        elif name == "correct_line":
            q.correct_line(*a[:3], **a[3])
        elif name in ("plan", "file", "statement"):
            return getattr(p, name)(*a)
        elif name == "release_run":
            p.release(*a)
            p.runs[a[1]]["file_sha"] = None
        elif name in ("prepare", "cancel", "confirm"):
            getattr(p, name)(*a)
        elif name == "payloads":
            return [qbo_bill(q.items[a[0]], q.master), xero_invoice(q.items[a[0]], q.master)]
        else:
            r = getattr(q, name)(*a)
            return r if name in ("fixes", "match") else None

    def state(self):
        q, p = self.q, self.p
        return {"items": [{"id": i.id, "status": i.status, "approver": i.approver, "approved_by": i.approved_by, "checks": i.checks, "overrides": sorted(i.overrides), "editors": sorted(i.editors),
                           "waiting": i.waiting, "short": i.ex.get("short"), "log": [[e["who"], e["action"]] for e in i.log]} for i in q.items.values()],
                "cases": q.cases, "runs": {k: {x: y for x, y in r.items() if x != "file_sha"} for k, r in p.runs.items()}, "bills": p.bills, "vendors": q.master["vendors"], "pos": q.master["pos"],
                "refused": q.master["refused_accounts"]}


DAY = [
    ("post", "D-1001", "system", "B1"), ("post", "D-1004", "system", "B2"), ("post", "D-1006", "system", "B3"), ("plan",), ("fixes", "D-1027"), ("match", "D-1027"),
    ("short", "D-1027", "maya"), ("payloads", "D-1027"), ("undo", "D-1027", "tom"), ("undo", "D-1027", "maya"), ("wait", "D-1027", "maya"),
    ("receive", "PO-5108", "maya", "LID-16", 6, "DN 4"), ("approve", "D-1027", "maya"), ("approve", "D-1027", "tom"), ("short", "D-1026", "maya"), ("approve", "D-1026", "tom"), ("payloads", "D-1026"),
    ("verify", "D-1018", "maya"), ("decide", "BC-1018", "tom", True, ""), ("call", "BC-1018", "maya", "no_answer", "", ""), ("call", "BC-1018", "maya", "confirmed", "", ""),
    ("prepare", "maya", "2026-11-24", ["B-2212"]), ("call", "BC-1018", "maya", "confirmed", "Marcus Bell", "C-9"), ("decide", "BC-1018", "maya", True, ""), ("decide", "BC-1018", "tom", True, ""),
    ("prepare", "maya", "2026-11-20", ["B-2212"]), ("prepare", "maya", "2026-11-24", ["B-2212", "B-2213"]), ("release_run", "maya", "PR-101"), ("release_run", "tom", "PR-101"), ("release_run", "dana", "PR-101"),
    ("file", "PR-101"), ("confirm", "maya", "PR-101", "BK1"), ("cancel", "maya", "PR-101"), ("approve", "D-1012", "tom"), ("post", "D-1012", "system", "B4"), ("prepare", "maya", "2026-11-20", ["B-2204", "D-1001"]),
    ("payloads", "D-1012"), ("payloads", "D-1005"), ("plan", 4000000), ("plan", 0, {"B-2203": "2026-11-27", "B-2215": "skip"}), ("plan", None, {}, False), ("plan", 20000000),
    ("override", "D-1038", "tom", "split", "Two visits"), ("override", "D-1024", "maya", "math", "x"), ("correct", "D-1035", "maya", "total", "1,183.00"), ("approve", "D-1035", "tom"),
    ("correct", "D-1035", "maya", "due_date", "soon"), ("reject", "D-1016", "maya", ""), ("reject", "D-1016", "maya", "Duplicate"), ("undo", "D-1016", "maya"),
]


ODD = [  # values people paste, bills the ledger already has, credits, currencies nobody set a rate for
    ("correct", "D-1026", "maya", "invoice_number", "bh 020377"), ("fixes", "D-1026"), ("correct", "D-1026", "maya", "invoice_number", "№ —"), ("correct", "D-1026", "maya", "currency", " jpy "), ("fixes", "D-1026"),
    ("override", "D-1026", "dana", "no_rate", "x"), ("correct", "D-1026", "maya", "currency", "usd"), ("correct", "D-1026", "maya", "total", "0"), ("fixes", "D-1026"), ("correct", "D-1026", "maya", "total", "−45.00"),
    ("correct", "D-1026", "maya", "total", "2 x 45.00"), ("correct", "D-1026", "maya", "po_number", "po-5108"), ("correct", "D-1012", "maya", "total", "92.40"), ("correct_line", "D-1012", "maya", 0, {"amount": "92.40"}),
    ("correct_line", "D-1012", "maya", 0, {"unit_price": "46.20"}), ("payloads", "D-1012"), ("correct_line", "D-1027", "maya", 0, {"qty": "1_0"}), ("correct_line", "D-1027", "maya", 0, {"qty": "٣"}),
    ("correct", "D-1018", "maya", "bank_account", "123006800"), ("verify", "D-1018", "maya"), ("call", "BC-1018", "maya", "confirmed", "M", "1"), ("decide", "BC-1018", "tom", True, ""), ("plan",),
    ("prepare", "maya", "2026-11-24", ["B-2212"]), ("correct", "D-1008", "maya", "due_date", ""), ("correct", "D-1021", "maya", "invoice_number", "D 1"), ("correct", "D-1036", "maya", "invoice_number", "MIT-4398"), ("plan", 0),
    ("correct", "D-1011", "maya", "bank_account", "CZ1"), ("verify", "D-1011", "maya"),
]


def walk(seed, n=140):
    """Random clicks, most of them allowed, some not."""
    import random

    r = random.Random(seed)
    docs, users, m = [d["id"] for d in corpus()], ["maya", "tom", "dana", "ivy"], master()
    clean = ["D-1001", "D-1002", "D-1003", "D-1004", "D-1005", "D-1006", "D-1007"]
    bills, days = [f"B-{i}" for i in range(2201, 2216)] + docs[:14], ["2026-11-20", "2026-11-24", "2026-11-27", "2026-12-01", "2026-11-25"]
    out = [("post", d, "system", f"R{d}") for d in clean]
    for _ in range(n):
        d, u = r.choice(docs), r.choice(users)
        out.append(r.choice([
            lambda: ("correct", d, u, r.choice(["total", "subtotal", "tax", "po_number", "bank_account", "due_date", "invoice_number"]), r.choice(["1,183.00", "", "PO-5108", "026009593-7719004412", "2026-12-20", "12.5", "0"])),
            lambda: ("correct_line", d, u, 0, r.choice([{"qty": "3"}, {"unit_price": "9.99"}, {"gl": "5000"}, {"gl": "1"}, {"qty": "x"}])),
            lambda: ("override", d, u, r.choice(["math", "split", "po_price", "po_qty", "tax_rate", "low_confidence", "dup_soft", "period_closed", "not_on_page"]), "ok"),
            lambda: ("approve", d, u), lambda: ("approve", d, "dana"), lambda: ("approve", d, "tom"), lambda: ("reject", d, u, "no"), lambda: ("hold", d, u, "later"), lambda: ("release", d, u),
            lambda: ("undo", d, u), lambda: ("undo", d, "maya"), lambda: ("post", d, "system", f"R{d}"), lambda: ("fixes", d), lambda: ("payloads", d), lambda: ("statement", "D-1013"),
            lambda: ("short", r.choice(["D-1026", "D-1027", d]), u), lambda: ("wait", r.choice(["D-1027", d]), u),
            lambda: (lambda po: ("receive", po, u, r.choice(m["pos"][po]["lines"])["sku"], r.choice([1, 2, 5, 40]), "DN"))(r.choice(list(m["pos"]))),
            lambda: ("verify", r.choice(["D-1018", d]), u), lambda: ("plan", r.choice([None, 0, 3000000]), {}),
            lambda: ("prepare", u, r.choice(days), r.sample(bills, r.choice([1, 2, 4])))])())
        if r.random() < 0.15:
            out.append(("call", "BC-1018", u, r.choice(["confirmed", "no_answer", "confirmed", "denied"]), "M", "1") if ("verify", "D-1018") in [x[:2] for x in out] else ("fixes", d))
        if r.random() < 0.1 and ("verify", "D-1018") in [x[:2] for x in out]:
            out.append(("decide", "BC-1018", u, r.random() < 0.7, "not theirs"))
        if r.random() < 0.3 and any(x[0] == "prepare" for x in out):
            out.append(r.choice([("release_run", u, "PR-101"), ("cancel", u, "PR-101"), ("confirm", u, "PR-101", "BK"), ("file", "PR-101")]))
    return out


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
@pytest.mark.parametrize("name,ops", [("day", DAY), ("odd", ODD)] + [(f"walk{s}", walk(s)) for s in range(12)])
def test_the_browser_engine_answers_like_python(tmp_path, name, ops):
    from docintake.data import payables
    from docintake.workflow import Denied

    py, want, ran = Py(), [], []
    for op in ops:
        error = value = None
        try:
            value = copy.deepcopy(py.do(*op))
        except Denied as e:
            error = str(e)
        except KeyError:
            continue  # a run or case that doesn't exist: the UI can't ask for it
        ran.append(op)
        want.append(json.loads(json.dumps({"error": error, "value": value, "state": py.state()})))
    if name == "day":
        assert sum(w["error"] is None for w in want) > 30
    docs = [{**d, "raw": checks.normalise(recording(d["id"]))} for d in corpus()]
    (tmp_path / "in.json").write_text(json.dumps({"world": {"master": master(), "docs": docs, "payables": payables()}, "ops": ran}))
    (tmp_path / "play.js").write_text(PLAYER)
    subprocess.run(["node", str(tmp_path / "play.js"), str(ROOT / "docintake" / "web" / "engine.js"), str(tmp_path / "in.json"), str(tmp_path / "out.json")], check=True)
    got = json.loads((tmp_path / "out.json").read_text())
    for op, w, g in zip(ran, want, got):
        assert w["error"] == g["error"], op
        assert w["value"] == g["value"], op
        for part in w["state"]:
            assert w["state"][part] == g["state"][part], (op, part)
