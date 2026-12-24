"""Three-way matching with partial deliveries: what to do when a bill asks for more than arrived, or more than
the PO price. Two ways out besides a corrected invoice:

    short pay   pay for what arrived at the agreed price; a debit note asks the vendor for the difference
    wait        park the bill until purchasing records the missing goods, then check it again by itself

fixes() lists the ways out of each problem on a document. A fix that changes a field is offered only after
the checks have been run on the result and the problem is gone. docintake/web/engine.js is the browser copy."""
from __future__ import annotations

import copy

from . import checks
from .parse import money


def table(ex, master, prior) -> list:
    """One row per invoice line: ordered, received, billed before, billed now, both prices, and what's payable."""
    po_id = ex["fields"]["po_number"]["value"]
    po = master["pos"].get(po_id)
    if not po:
        return []
    out, tol, here = [], master["policy"]["price_tolerance_bps"], {}
    for i, l in enumerate(ex["lines"]):
        pl = next((x for x in po["lines"] if x["sku"] == l.get("sku")), None)
        if not pl:
            continue
        before = checks.billed_before(pl, po_id, prior) + here.get(pl["sku"], 0)
        here[pl["sku"]] = here.get(pl["sku"], 0) + l["qty"]
        over = l["unit_price"] * 10000 > pl["price"] * (10000 + tol)
        out.append({"index": i, "sku": pl["sku"], "desc": pl["desc"], "ordered": pl["qty"], "received": pl["received"], "before": before, "billed": l["qty"],
                    "po_price": pl["price"], "price": l["unit_price"], "pay_qty": max(0, min(l["qty"], pl["received"] - before)), "pay_price": pl["price"] if over else l["unit_price"]})
    return out


def short_pay(doc_id, ex, master, prior):
    """The bill cut down to what arrived at the agreed price, or None when that isn't what's wrong with it."""
    rows = table(ex, master, prior)
    if not rows or len(rows) != len(ex["lines"]):
        return None
    f, lines, claim = ex["fields"], {}, 0
    for r in rows:
        cut = ex["lines"][r["index"]]["amount"] - r["pay_qty"] * r["pay_price"]
        if cut > 0:
            lines[str(r["index"])] = {"qty": r["pay_qty"], "unit_price": r["pay_price"]}
            claim += cut
    sub, tax = f["subtotal"]["value"] or 0, f["tax"]["value"] or 0
    if not lines or sub <= 0:
        return None
    claim += (claim * tax * 2 + sub) // (sub * 2)  # the tax on that part, rounded to the nearest cent
    payable = (f["total"]["value"] or 0) - claim
    return {"lines": lines, "claim": claim, "payable": payable, "note": f"DN-{doc_id.split('-', 1)[1]}"} if payable > 0 else None


def missing(ex, master, prior) -> dict:
    """{sku: how many must have been received in total before this bill can be paid in full}"""
    return {r["sku"]: r["before"] + r["billed"] for r in table(ex, master, prior) if r["billed"] > r["received"] - r["before"]}


def _clears(item, master, prior, check_id, field, value):
    ex = copy.deepcopy(item.ex)
    ex["fields"][field].update(value=value, edited=True, confidence=1.0, evidence=None if value is None else str(value))
    left = {(c["id"], c["field"]) for c in checks.run(item.doc, ex, master, prior) if c["level"] != "info"}
    was = {(c["id"], c["field"]) for c in item.checks if c["level"] != "info"}
    return not (left - was) and not any(i == check_id and (check_id != "not_on_page" or fl == field) for i, fl in left)


def fixes(item, master, prior) -> dict:
    """{check id: [{"do", "args", "label"}]}, best first. Overriding with a reason always comes last."""
    f, out = item.ex["fields"], {}
    cur = f["currency"]["value"] or "USD"
    open_ = [c for c in item.checks if c["level"] != "info" and c["id"] not in item.overrides]
    for c in open_:
        cid, opts = c["id"], out.setdefault(c["id"], [])
        if any(o["do"] != "override" for o in opts):
            continue
        if cid in ("not_on_page", "math") and (cid == "math" or c["field"] == "total"):
            want = sum(f[k]["value"] or 0 for k in ("subtotal", "tax", "shipping"))
            printed = next((t["t"] for p in item.doc["pages"] for t in p["tokens"] if money(t["t"]) == want and any(ch.isdigit() for ch in t["t"]) and ("." in t["t"] or "," in t["t"])), None)
            if printed and want != f["total"]["value"] and _clears(item, master, prior, cid, "total", want):
                opts.append({"do": "correct", "args": ["total", printed], "label": f"Use {checks.fmt(want, cur)} from the page"})
        if cid in ("not_on_page", "po_unknown", "po_wrong_vendor", "po_missing", "po_closed") and (cid != "not_on_page" or c["field"] == "po_number"):
            vid = checks.match_vendor(f["vendor_name"]["value"], f["tax_id"]["value"], master)["id"]
            skus = {l.get("sku") for l in item.ex["lines"]}
            for pid, po in master["pos"].items():
                if pid != f["po_number"]["value"] and po["vendor"] == vid and po["status"] == "open" and skus and skus <= {x["sku"] for x in po["lines"]} and _clears(item, master, prior, cid, "po_number", pid):
                    opts.append({"do": "correct", "args": ["po_number", pid], "label": f"Match to {pid}"})
            if not opts and f["po_number"]["value"] and cid != "po_closed" and _clears(item, master, prior, cid, "po_number", None):
                opts.append({"do": "correct", "args": ["po_number", ""], "label": "Remove the PO number"})
        if cid in ("po_qty", "po_price"):
            s = short_pay(item.id, item.ex, master, prior)
            if s:
                opts.append({"do": "short", "args": [], "label": f"Pay {checks.fmt(s['payable'], cur)}, claim {checks.fmt(s['claim'], cur)}"})
            need = missing(item.ex, master, prior) if cid == "po_qty" else {}
            if need:
                have = {r["sku"]: r["received"] for r in table(item.ex, master, prior)}
                n = sum(want - have[sku] for sku, want in need.items())
                opts.append({"do": "wait", "args": [], "label": f"Wait for the missing {n}"})
        if cid == "bank_changed":
            opts.append({"do": "verify", "args": [], "label": "Verify the account"})
        why = {"dup_exact": "Duplicate", "dup_number": "Duplicate", "bank_refused": "The account on the invoice was refused by the vendor", "vendor_unknown": "We have no record of this vendor",
               "vendor_blocked": "Purchasing has this vendor on hold", "vendor_lookalike": "The sender isn't the vendor it looks like", "po_closed": "The purchase order is closed",
               "math": f"Please correct the invoice: {c['detail']}", "currency": f"Please correct the invoice: {c['detail']}", "date_order": f"Please correct the invoice: {c['detail']}",
               "no_rate": f"Please correct the invoice: {c['detail']}", "not_payable": f"Please correct the invoice: {c['detail']}", "po_line": f"Please correct the invoice: {c['detail']}"}.get(cid)
        if why:
            opts.append({"do": "reject", "args": [why], "label": "Reject as a duplicate" if why == "Duplicate" else "Ask for a corrected invoice" if why.startswith("Please") else "Reject"})
        if cid not in checks.NO_OVERRIDE and not any(o["do"] == "override" for o in opts):
            opts.append({"do": "override", "args": [cid], "label": "Accept with a reason"})
    return out
