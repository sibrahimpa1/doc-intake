"""A vendor's statement against our books. Every line of the statement is looked up among the bills in the ledger
and on the review desk, and the difference between the two balances is split into the reasons for it:

    their balance = our balance + bills still in review + invoices we never got + wrong amounts - what they missed

reconcile() changes nothing. It also writes the message that asks the vendor for what is missing; a person sends it.
docintake/web/engine.js is the browser copy."""
from __future__ import annotations

from . import checks
from .parse import money, norm_number, squash

# in the order the bridge is read
LABELS = {"review": "Still in review", "missing": "Invoices we don't have", "credit": "Credits we don't have", "differs": "Different amounts", "short": "Debit notes they haven't booked",
          "paid": "Already paid", "rejected": "Rejected by us", "repeat": "Listed twice", "unread": "Not on the page", "later": "Newer than the statement", "extra": "Not on their statement", "sum": "Their lines don't add up"}

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def _payable(item) -> int:
    return (item.ex.get("short") or {}).get("payable", item.ex["fields"]["total"]["value"] or 0)


def _printed(line, ref, text) -> bool:
    """The number and the amount of a line are on the page."""
    quote = line.get("evidence")
    return bool(quote) and squash(ref) in text and squash(quote) in text and line["amount"] in [money(quote), *(money(w) for w in quote.split())]


def reconcile(item, queue, bills) -> dict:
    """{vendor, date, currency, theirs, ours, lines: [{ref, desc, theirs, ours, kind, id, note}], bridge: [{kind, label, cents}], message}"""
    f, master = item.ex["fields"], queue.master
    vid, cur, on, text = queue._vendor_of(item), f["currency"]["value"] or "USD", f["invoice_date"]["value"], checks.page_text(item.doc)
    theirs = f["total"]["value"] or 0
    booked, desk = {}, {}
    mine = sorted((b for b in bills.values() if vid and b["vendor"] == vid), key=lambda b: (b["currency"] != cur, b["status"] == "paid", b["id"]))
    for b in mine:  # of two with one number, the open one in the statement's currency
        if norm_number(b["number"]):
            booked.setdefault(norm_number(b["number"]), b)
    for i in queue.items.values() if vid else []:
        if i.ex["doc_type"] not in checks.NOT_BILLS and i.status != "posted" and queue._vendor_of(i) == vid:
            k = norm_number(i.ex["fields"]["invoice_number"]["value"])
            if k and (k not in desk or desk[k].status == "rejected"):  # a rejected copy steps aside for a live one
                desk[k] = i
    owed = [b for b in mine if b["status"] != "paid" and b["currency"] == cur]
    ours, lines, seen, used = sum(b["cents"] for b in owed), [], set(), set()
    for l in item.ex["lines"]:
        k, amount = norm_number(l.get("sku")), l["amount"]
        ref = l.get("sku") or l["description"]
        row = {"ref": ref, "desc": l["description"], "theirs": amount, "ours": 0, "kind": "missing" if amount >= 0 else "credit", "id": None, "note": ""}
        lines.append(row)
        if k and k in seen:
            row["kind"] = "repeat"
            continue
        seen.add(k)
        b, d = booked.get(k), desk.get(k)
        if not _printed(l, ref, text):
            row["kind"] = "unread"
            if b in owed:
                used.add(b["id"])
                row.update(id=b["id"], ours=b["cents"])
            continue
        if b and b["currency"] != cur:
            row.update(id=b["id"], kind="differs", note=f"In our books as {checks.fmt(b['cents'], b['currency'])}")
        elif b:
            used.add(b["id"])
            row["id"], paid = b["id"], b["status"] == "paid"
            row["ours"] = 0 if paid else b["cents"]
            i = queue.items.get(b["id"])
            short = i.ex.get("short") if i else None
            if paid:
                row.update(kind="paid", note=b["run"] or "")
            elif b["cents"] == amount:
                row["kind"] = "match"
            elif short and b["cents"] + short["claim"] == amount:
                row.update(kind="short", note=short["note"])
            else:
                row["kind"] = "differs"
        elif d:
            row.update(id=d.id, kind="rejected" if d.status == "rejected" else "review")
            if d.status == "rejected":
                row["note"] = next((e["detail"] for e in reversed(d.log) if e["action"] == "rejected"), "")
            elif (_payable(d), d.ex["fields"]["currency"]["value"] or cur) != (amount, cur):
                row["note"] = f"We read {checks.fmt(_payable(d), d.ex['fields']['currency']['value'] or cur)}"
    for b in owed:
        if b["id"] not in used:
            lines.append({"ref": b["number"], "desc": "", "theirs": 0, "ours": b["cents"], "kind": "later" if on and b["date"] > on else "extra", "id": b["id"], "note": ""})
    gaps = {k: sum(r["theirs"] - r["ours"] for r in lines if r["kind"] == k) for k in LABELS}
    gaps["sum"] = theirs - sum(r["theirs"] for r in lines)
    return {"vendor": vid, "date": on, "currency": cur, "theirs": theirs, "ours": ours, "lines": lines,
            "bridge": [{"kind": k, "label": LABELS[k], "cents": c} for k, c in gaps.items() if c], "message": _message(f["invoice_number"]["value"], on, theirs, ours, lines, cur, gaps["sum"]) if vid else None}


def _message(number, on, theirs, ours, lines, cur, off):
    """What only the vendor can settle, as a message a person can send. None when there is nothing to ask."""
    say = lambda c: checks.fmt(c, cur)  # noqa: E731
    asks = []
    for r in lines:
        ask = {"missing": f"Please send invoice {r['ref']} ({say(r['theirs'])}). We don't have it.",
               "credit": f"Please send credit note {r['ref']} ({say(r['theirs'])}). We don't have it.",
               "differs": f"Please check {r['ref']}. Your statement says {say(r['theirs'])}, " + (f"it is {r['note'][0].lower()}{r['note'][1:]}." if r["note"] else f"the invoice we have says {say(r['ours'])}."),
               "short": f"Please book our debit note {r['note']} for {say(r['theirs'] - r['ours'])} against {r['ref']}.",
               "paid": f"{r['ref']} ({say(r['theirs'])}) is paid on our side. Please match the payment.",
               "rejected": f"We rejected {r['ref']}: {r['note'].rstrip('.')}. Please cancel or correct it.",
               "repeat": f"{r['ref']} is listed twice."}.get(r["kind"])
        if ask:
            asks.append("- " + ask)
    if off:
        asks.append(f"- The lines add to {say(theirs - off)}, not {say(theirs)}.")
    if not asks:
        return None
    return "\n".join(["Hello,", "", f"Your statement {number or ''}".rstrip() + (f" of {MONTHS[int(on[5:7]) - 1]} {int(on[8:])}, {on[:4]}" if on else "") + f" shows {say(theirs)}. Our books show {say(ours)}.", "", *asks, "", "Thank you,", "Accounts Payable"])
