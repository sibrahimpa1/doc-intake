"""The document-type registry. Every type says how it is recognised, which fields it has, which
checks run on it and where it goes when it is clean. Accounts payable (invoices, credit notes,
statements, receipts) runs through the full AP checks in checks.py; contracts, tax forms and
purchase orders have their own checks here. Adding a type is one entry plus its check function."""
from __future__ import annotations

import re
from datetime import date

from .checks import match_vendor

TYPES = {
    "invoice": {"label": "Invoice", "family": "Accounts payable", "signals": ["invoice", "amount due", "bill to"], "route": "Ledger (QuickBooks or Xero)",
                "fields": ["vendor_name", "tax_id", "invoice_number", "invoice_date", "due_date", "po_number", "currency", "subtotal", "tax", "shipping", "total", "bank_account"]},
    "credit_note": {"label": "Credit note", "family": "Accounts payable", "signals": ["credit note", "credit memo"], "route": "Ledger, Controller approval", "fields": "invoice"},
    "statement": {"label": "Statement", "family": "Accounts payable", "signals": ["statement", "open balance"], "route": "Filed to the vendor, not paid", "fields": "invoice"},
    "order_confirmation": {"label": "Order confirmation", "family": "Accounts payable", "signals": ["order confirmation", "thank you for your order"], "route": "Filed to the PO", "fields": "invoice"},
    "receipt": {"label": "Card receipt", "family": "Expenses", "signals": ["receipt", "card ending", "paid"], "route": "Expenses", "fields": "invoice"},
    "purchase_order": {"label": "Purchase order", "family": "Procurement", "signals": ["purchase order", "ship to", "requested by"], "route": "PO register, approval by amount",
                       "fields": ["po_number", "vendor_name", "requested_by", "order_date", "currency", "lines", "total"]},
    "contract": {"label": "Contract", "family": "Legal", "signals": ["agreement", "term", "governing law", "liability"], "route": "Contract register, renewal calendar",
                 "fields": ["title", "counterparty", "effective_date", "term_months", "auto_renew", "notice_days", "liability_cap", "governing_law", "signed"]},
    "w9": {"label": "Tax form (W-9)", "family": "Vendor onboarding", "signals": ["form w-9", "taxpayer identification", "certification"], "route": "Vendor file",
           "fields": ["legal_name", "entity_type", "tin", "address", "signature_date"]},
}


def fields_of(t):
    f = TYPES[t]["fields"]
    return TYPES[f]["fields"] if isinstance(f, str) else f


def classify(text: str) -> dict:
    """Score each type by its signal phrases in the page text. Code decides; ties and weak scores go to a person."""
    low = text.lower()
    scores = {t: sum(low.count(s) for s in spec["signals"]) for t, spec in TYPES.items()}
    best = sorted(scores.items(), key=lambda kv: -kv[1])
    (top, s1), (_, s2) = best[0], best[1]
    sure = s1 >= 2 and s1 > s2
    return {"type": top if s1 else None, "scores": scores, "sure": sure}


def _v(doc, k):
    return doc["fields"].get(k, {}).get("value")


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    return date(d.year + y, m + 1, min(d.day, 28))


def check_contract(doc, master, today):
    out, pol = [], master["policy"].get("contracts", {})
    eff = date.fromisoformat(_v(doc, "effective_date"))
    end = _add_months(eff, int(_v(doc, "term_months")))
    if not _v(doc, "signed"):
        out.append({"id": "unsigned", "level": "error", "detail": "No signature from the counterparty on the signature page."})
    if _v(doc, "auto_renew"):
        deadline = date.fromordinal(end.toordinal() - int(_v(doc, "notice_days")))
        days = (deadline - today).days
        if days < 0 and end > today:
            out.append({"id": "renewal_missed", "level": "error", "detail": f"Notice deadline was {deadline}; it renews on {end} unless cancelled."})
        elif days <= pol.get("renewal_warn_days", 60):
            out.append({"id": "renewal_soon", "level": "warn", "detail": f"Cancel by {deadline} ({days} days) or it renews for another term on {end}."})
    cap, floor = _v(doc, "liability_cap"), pol.get("min_liability_cap_cents", 0)
    if cap is not None and cap < floor:
        out.append({"id": "liability_cap_low", "level": "error", "detail": f"Liability capped at ${cap / 100:,.0f}; policy needs at least ${floor / 100:,.0f}."})
    if _v(doc, "governing_law") not in pol.get("governing_law", []):
        out.append({"id": "governing_law", "level": "warn", "detail": f"Governed by {_v(doc, 'governing_law')} law; policy prefers {', '.join(pol.get('governing_law', []))}."})
    out.append({"id": "term", "level": "info", "detail": f"Runs {eff} to {end}" + (" and renews automatically." if _v(doc, "auto_renew") else ".")})
    return out


TIN = re.compile(r"^\d{2}-\d{7}$|^\d{3}-\d{2}-\d{4}$")


def check_w9(doc, master, today):
    out = []
    tin, name = _v(doc, "tin") or "", _v(doc, "legal_name") or ""
    if not TIN.match(tin):
        out.append({"id": "tin_format", "level": "error", "detail": f"{tin or 'No TIN'} isn't an EIN (12-3456789) or SSN (123-45-6789)."})
    v = match_vendor(name, tin, master)
    if v["how"] == "tax_id":
        out.append({"id": "name_mismatch", "level": "warn", "detail": f"Same TIN as {master['vendors'][v['id']]['name']} in the vendor file, under a different name."})
    elif v["how"] == "lookalike":
        out.append({"id": "vendor_lookalike", "level": "error", "detail": f"Looks like {master['vendors'][v['like']]['name']} but isn't it. Possible impersonation."})
    elif v["how"] == "name" and master["vendors"][v["id"]].get("tax_id") != tin and TIN.match(tin):
        out.append({"id": "tin_mismatch", "level": "error", "detail": f"TIN differs from the vendor file ({master['vendors'][v['id']]['tax_id']}). Call the vendor on the number on file."})
    elif v["how"] == "none":
        out.append({"id": "new_vendor", "level": "info", "detail": "New vendor: saving this starts onboarding."})
    if not _v(doc, "signature_date"):
        out.append({"id": "unsigned", "level": "error", "detail": "Part II certification isn't signed and dated."})
    if not _v(doc, "entity_type"):
        out.append({"id": "entity_missing", "level": "warn", "detail": "Federal tax classification box isn't ticked."})
    return out


def check_po(doc, master, today):
    out = []
    lines = _v(doc, "lines") or []
    s = sum(l["qty"] * l["unit_price"] for l in lines)
    if s != _v(doc, "total"):
        out.append({"id": "math", "level": "error", "detail": f"Lines add up to ${s / 100:,.2f}, the PO says ${_v(doc, 'total') / 100:,.2f}."})
    v = match_vendor(_v(doc, "vendor_name"), None, master)
    if not v["id"]:
        out.append({"id": "vendor_unknown", "level": "error", "detail": "Vendor isn't in the vendor file."})
    limit = master["policy"].get("po_self_approve_cents", 0)
    if _v(doc, "total") > limit:
        out.append({"id": "needs_approval", "level": "warn", "detail": f"Over ${limit / 100:,.0f}: needs the AP manager's approval before it goes to the vendor."})
    return out


CHECKS = {"contract": check_contract, "w9": check_w9, "purchase_order": check_po}


def run(doc, master, today: date) -> dict:
    """Classify, then run the type's checks and decide where it goes."""
    c = classify(doc["text"])
    t = c["type"] if c["sure"] else None
    found = CHECKS[t](doc, master, today) if t in CHECKS else []
    if t is None:
        status = "needs_type"
    elif any(x["level"] == "error" for x in found):
        status = "exception"
    elif any(x["level"] == "warn" for x in found):
        status = "needs_review"
    else:
        status = "filed"
    return {"type": t, "classified": c, "checks": found, "status": status, "route": TYPES[t]["route"] if t else "A person picks the type"}
