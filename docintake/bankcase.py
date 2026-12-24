"""Changing where a vendor is paid. An invoice never does it; a case does, and it takes two people:

    open ──no answer──▶ open
    open ──the vendor denies it──▶ refused      the account is refused on every document from then on
    open ──the vendor confirms──▶ called ──a second person agrees──▶ verified
                                         └─a second person refuses──▶ refused

While a case is open the vendor isn't paid. A verified account is first paid after a few days' wait."""
from __future__ import annotations

import re
from datetime import date, timedelta

from . import checks
from .parse import squash

ASKS = re.compile(r"bank details have changed|new (bank )?account|updated? (bank|payment) details|changed our bank", re.I)
OUTCOMES = {"confirmed": "Vendor confirmed the change", "denied": "Vendor denied the change", "no_answer": "No answer"}


def routing_ok(account) -> bool:
    """ABA routing numbers carry a check digit."""
    d = str(account or "").split("-")[0]
    return bool(re.fullmatch(r"(0[1-9]|1[0-2]|2[1-9]|3[0-2]|6[1-9]|7[0-2]|80)[0-9]{7}", d)) and sum(int(c) * w for c, w in zip(d, (3, 7, 1) * 3)) % 10 == 0


def account_ok(account) -> bool:
    """The part after the routing number has to fit the bank file, which holds 17 characters."""
    return bool(re.fullmatch(r"[0-9]{9}-[0-9A-Za-z-]{4,17}", str(account or "")))


def evidence(item, vid, master, items, owed=0) -> list:
    """What speaks for and against the change. Facts from the page, the mail and the vendor file, no score."""
    v, new, out = master["vendors"][vid], item.ex["fields"]["bank_account"]["value"], []
    dom = item.doc["sender"].split("@")[-1].lower() if "@" in item.doc["sender"] else ""
    if dom:
        out.append({"id": "sender", "bad": dom != v["domain"], "text": f"Sent from {dom}" + (f", not {v['domain']}" if dom != v["domain"] else ", as usual")})
    hit = ASKS.search(checks.page_text(item.doc))
    if hit:
        out.append({"id": "asks", "bad": True, "text": f"The page says “{hit.group(0)}”"})
    if v["currency"] == "USD":
        ok = routing_ok(new)
        out.append({"id": "routing", "bad": not ok, "text": "Routing number is valid" if ok else "Routing number fails its check digit"})
        if ok and not account_ok(new):
            out.append({"id": "number", "bad": True, "text": "The account number isn't complete"})
        if new.split("-")[0] != v["bank"].split("-")[0]:
            out.append({"id": "bank", "bad": True, "text": "A different bank from the one on file"})
    others = sorted({o.ex["fields"]["vendor_name"]["value"] or o.id for o in items if o is not item and squash(o.ex["fields"]["bank_account"]["value"]) == squash(new)
                     and checks.match_vendor(o.ex["fields"]["vendor_name"]["value"], o.ex["fields"]["tax_id"]["value"], master)["id"] != vid}
                    | {x["name"] for k, x in master["vendors"].items() if k != vid and squash(x["bank"]) == squash(new)})
    if others:
        out.append({"id": "shared", "bad": True, "text": f"The same account is used by {', '.join(others)}"})
    if owed:
        out.append({"id": "owed", "bad": False, "text": f"{checks.fmt(owed, v['currency'])} owed to this vendor waits on this"})
    return out


def open_case(item, vid, master, items, who, owed=0) -> dict:
    new = item.ex["fields"]["bank_account"]["value"]
    c = {"id": f"BC-{item.id.split('-', 1)[1]}", "vendor": vid, "account": new, "old": master["vendors"][vid]["bank"], "docs": [item.id], "status": "open",
         "evidence": evidence(item, vid, master, items, owed), "calls": [], "opened_by": who, "decided_by": None, "log": []}
    note(c, who, "opened", item.id)
    return c


def note(case, who, action, detail=""):
    case["log"].append({"seq": len(case["log"]) + 1, "who": who, "action": action, "detail": detail})


def verified(vendor, case, who, today, wait_days):
    """Move the vendor to the new account. The caller has checked that this is a second person."""
    first = (date.fromisoformat(today) + timedelta(days=wait_days)).isoformat()
    vendor.update(bank=case["account"], bank_was=case["old"], bank_from=first, bank_by=[case["calls"][-1]["by"], who])
