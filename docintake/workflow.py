"""The AP queue: every document's state, who did what, and the rules on who may do it.

    exception ──fix or override──▶ needs_approval ──approve──▶ approved ──post──▶ posted
    any open state ──hold──▶ on_hold ──release──▶ back through the checks
    any open state ──reject──▶ rejected        not a bill ──▶ routed

A bill for goods that haven't all arrived can be paid short or can wait for the delivery (matching.py). A
changed bank account goes through a case (bankcase.py).

Separation of duties: whoever changed a document, or recorded the delivery it relies on, can't approve it, and
approvals respect each person's limit. The last step on a document can be undone by the person who took it,
until the bill is posted. The audit log is a hash chain, so an edited history is detectable.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re

from . import bankcase, checks, matching
from .parse import day, money


class Denied(Exception):
    """The action isn't allowed. The message is written for the person who tried it."""


OPEN = ("exception", "needs_approval", "on_hold")
MAX_CENTS = 10 ** 12  # above this it is an account number typed into the wrong field, not an amount


class Item:
    def __init__(self, doc, extraction):
        self.doc, self.ex = doc, extraction
        self.raw = copy.deepcopy(extraction)
        self.status, self.approver, self.checks = "received", None, []
        self.overrides, self.editors, self.log = {}, set(), []
        self.posted_ref, self.approved_by = None, None
        self.waiting, self.before = None, None  # goods we wait for; the state before the last person's step

    @property
    def id(self):
        return self.doc["id"]

    def summary(self, master) -> dict:
        f = self.ex["fields"]
        return {"id": self.id, "sha256": self.doc["sha256"], "vendor": checks.match_vendor(f["vendor_name"]["value"], f["tax_id"]["value"], master)["id"],
                "number": f["invoice_number"]["value"], "total": f["total"]["value"], "date": f["invoice_date"]["value"], "po": f["po_number"]["value"],
                "lines": [{**l, **(self.ex.get("short") or {"lines": {}})["lines"].get(str(i), {})} for i, l in enumerate(self.ex["lines"])], "status": self.status, "credit": self.ex["doc_type"] == "credit_note"}

    def record(self, who, action, detail=""):
        prev = self.log[-1]["hash"] if self.log else "0" * 16
        entry = {"seq": len(self.log) + 1, "who": who, "action": action, "detail": detail, "prev": prev}
        entry["hash"] = hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()[:16]
        self.log.append(entry)

    def log_intact(self) -> bool:
        prev = "0" * 16
        for e in self.log:
            body = {k: v for k, v in e.items() if k != "hash"}
            if e["prev"] != prev or hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16] != e["hash"]:
                return False
            prev = e["hash"]
        return True


    KEEP = ("ex", "status", "approver", "approved_by", "overrides", "waiting", "checks")

    def remember(self, who):
        self.before = {"by": who, "editors": sorted(self.editors), **copy.deepcopy({k: getattr(self, k) for k in self.KEEP})}


class Queue:
    def __init__(self, master, extractor, ledger=None):
        self.master, self.extractor, self.ledger = master, extractor, ledger
        self.items: dict = {}
        self.cases: dict = {}
        self.owed = lambda vendor: 0  # what the ledger owes a vendor; payments.py fills this in, and
        self.booked = lambda: []  # the bills that reached the ledger some other way
        self.watch = None  # a last look at each checked bill (spend watch in service.py)

    # ---------- intake ----------
    def ingest(self, doc, extraction=None) -> Item:
        item = Item(doc, checks.normalise(extraction or self.extractor.extract(doc)))
        self.items[doc["id"]] = item
        item.record("system", "received", f"{doc['source']} from {doc['sender']}")
        item.record("model", "extracted", self.extractor.name)
        self._evaluate(item)
        return item

    def _prior(self, item):
        """What came in before this one. Later bills count too once approved, but only against PO receipts."""
        out, later = [{**b, "sha256": None, "total": b["cents"], "po": None, "lines": [], "status": "posted", "booked": True} for b in self.booked()], False
        for other in self.items.values():
            if other is item:
                later = True
            elif not later:
                out.append(other.summary(self.master))
            elif other.status in ("approved", "posted"):
                out.append({**other.summary(self.master), "later": True})
        return out

    def _evaluate(self, item):
        item.checks = checks.run(item.doc, item.ex, self.master, self._prior(item))
        # an override covers the problem the person saw, not the next one of the same kind
        live = {}
        for c in item.checks:
            live.setdefault(c["id"], []).append(c["detail"])
        item.overrides = {k: v for k, v in item.overrides.items() if k in live and set(live[k]) <= set(v.get("covers", live[k]))}
        r = checks.route(item.ex, item.checks, self.master, tuple(item.overrides), bool(item.editors))
        item.status, item.approver = r["status"], r["approver"]
        if r["approver"] == "auto":
            item.approved_by = "auto"
        item.waiting = None
        item.record("system", "checked", f"{item.status}; open: " + (", ".join(c["id"] for c in item.checks if c["level"] != "info" and c["id"] not in item.overrides) or "none"))
        if self.watch:
            self.watch(item)

    def _user(self, who):
        if who not in self.master["users"]:
            raise Denied(f"Unknown user {who}.")
        return self.master["users"][who]

    def _get(self, doc_id, *allowed):
        item = self.items[doc_id]
        if allowed and item.status not in allowed:
            raise Denied(f"{doc_id} is {item.status.replace('_', ' ')}, so this action isn't available.")
        return item

    # ---------- review ----------
    def correct(self, doc_id, who, field, value) -> Item:
        self._user(who)
        item = self._get(doc_id, "exception", "needs_approval")
        f = item.ex["fields"].get(field) if isinstance(field, str) else None
        if f is None:
            raise Denied(f"No field called {str(field)[:40]}.")
        if isinstance(value, (bool, float, list, dict)) or len(str(value)) > 200:
            raise Denied("Send the value as short text.")
        value = value.strip() if isinstance(value, str) else value if field in checks.MONEY or value is None else str(value)
        if field in checks.MONEY:
            parsed = money(value) if not isinstance(value, int) else value
            if parsed is None or abs(parsed) > MAX_CENTS:
                raise Denied("That isn't an amount.")
            value = -abs(parsed) if item.ex["doc_type"] == "credit_note" else parsed
        elif field in checks.DATES:
            value = day(value)
            if value is None:
                raise Denied("That isn't a date.")
        elif field in checks.CODES and isinstance(value, str):
            value = value.upper()
        item.remember(who)
        self._unsettle(item, who)
        old = f["value"]
        value = None if value == "" else value
        f.update({"value": value, "edited": True, "confidence": 1.0, "evidence": None if value is None else str(value)})
        item.editors.add(who)
        item.record(who, "corrected", f"{field}: {old} → {value}")
        self._evaluate(item)
        return item

    def correct_line(self, doc_id, who, index, **changes) -> Item:
        """Change a line's quantity, unit price, amount or GL account."""
        self._user(who)
        item = self._get(doc_id, "exception", "needs_approval")
        if not 0 <= index < len(item.ex["lines"]):
            raise Denied("No such line.")
        line, clean = item.ex["lines"][index], {}
        for k, v in changes.items():  # check every value before changing any
            if k not in ("qty", "unit_price", "amount", "gl"):
                raise Denied(f"Line field {k} can't be edited.")
            if k == "gl" and v not in self.master["gl"]:
                raise Denied("That GL account doesn't exist.")
            if k == "qty":
                if not re.fullmatch(r"\s*[+-]?[0-9]{1,9}\s*", str(v)) or abs(int(str(v))) > 1_000_000:
                    raise Denied("That isn't a quantity.")
                v = int(str(v))
            if k in ("unit_price", "amount") and (not isinstance(v, int) or isinstance(v, bool)):
                v = money(v)
            if k in ("unit_price", "amount") and (v is None or abs(v) > MAX_CENTS):
                raise Denied("That isn't an amount.")
            if k in ("unit_price", "amount") and item.ex["doc_type"] == "credit_note":
                v = -abs(v)
            clean[k] = v
        if not clean:
            raise Denied("Nothing to change.")
        item.remember(who)
        if set(clean) != {"gl"}:
            self._unsettle(item, who)
        for k, v in clean.items():
            item.record(who, "corrected", f"line {index + 1} {k}: {line.get(k)} → {v}")
            line[k] = v
        item.editors.add(who)
        self._evaluate(item)
        return item

    def override(self, doc_id, who, check_id, reason, callback_ref=None) -> Item:
        user = self._user(who)
        item = self._get(doc_id, "exception")
        if check_id not in {c["id"] for c in item.checks}:
            raise Denied(f"{check_id} isn't open on {doc_id}.")
        if check_id == "bank_changed":
            raise Denied("Verify the new account with the vendor first.")
        if check_id in checks.NO_OVERRIDE:
            raise Denied("This can't be overridden. Fix the document or reject it.")
        if check_id not in user["can_override"]:
            raise Denied(f"{user['role']} can't override this. It needs a Controller.")
        if not (reason or "").strip():
            raise Denied("Say why you're overriding this.")
        item.remember(who)
        item.overrides[check_id] = {"by": who, "reason": reason, "callback_ref": callback_ref, "covers": [c["detail"] for c in item.checks if c["id"] == check_id]}
        item.editors.add(who)
        item.record(who, "overrode", f"{check_id}: {reason}" + (f" (call ref {callback_ref})" if callback_ref else ""))
        self._evaluate(item)
        return item

    def approve(self, doc_id, who) -> Item:
        user = self._user(who)
        item = self._get(doc_id, "needs_approval")
        if who in item.editors:
            raise Denied("You changed this document, so someone else has to approve it.")
        if item.doc.get("uploaded_by") == who:
            raise Denied("You uploaded this bill, so someone else has to approve it.")
        po = self.master["pos"].get(item.ex["fields"]["po_number"]["value"]) or {}
        if who in po.get("received_by", []):
            raise Denied("You recorded the delivery for this order, so someone else has to approve the bill.")
        usd = abs(checks.amount_usd(item.ex, self.master))
        if usd > user["limit_cents"]:
            raise Denied(f"Above your approval limit of {checks.fmt(user['limit_cents'])}.")
        # the world may have moved since this was checked: another bill took the receipts, the vendor was put on hold
        now = [c for c in checks.run(item.doc, item.ex, self.master, self._prior(item)) if c["level"] != "info" and c["id"] not in item.overrides]
        if now:
            item.record(who, "approval stopped", ", ".join(c["title"] for c in now))
            self._evaluate(item)
            return item
        item.remember(who)
        item.status, item.approved_by = "approved", who
        item.record(who, "approved", checks.fmt(usd))
        return item

    def reject(self, doc_id, who, reason) -> Item:
        self._user(who)
        item = self._get(doc_id, *OPEN)
        if not (reason or "").strip():
            raise Denied("Say why you're rejecting it; the vendor will be told.")
        item.remember(who)
        item.status, item.waiting = "rejected", None
        item.record(who, "rejected", reason)
        return item

    def hold(self, doc_id, who, reason) -> Item:
        self._user(who)
        item = self._get(doc_id, "exception", "needs_approval")
        item.remember(who)
        item.status = "on_hold"
        item.record(who, "held", reason or "")
        return item

    def release(self, doc_id, who) -> Item:
        self._user(who)
        item = self._get(doc_id, "on_hold")
        item.remember(who)
        item.record(who, "released")
        self._evaluate(item)
        return item

    def undo(self, doc_id, who) -> Item:
        """Take back the last step, by the person who took it, as long as nothing has been posted since."""
        self._user(who)
        item = self._get(doc_id)
        b = item.before
        if not b or item.status == "posted":
            raise Denied("Nothing to undo here.")
        if b["by"] != who:
            raise Denied(f"Only {self.master['users'][b['by']]['name']} can undo that step.")
        for k in Item.KEEP:
            setattr(item, k, b[k])
        item.editors, item.before = set(b["editors"]), None
        item.record(who, "undid the last step", item.status)
        return item

    # ---------- partial deliveries ----------
    def fixes(self, doc_id) -> dict:
        item = self.items[doc_id]
        return matching.fixes(item, self.master, self._prior(item)) if item.status == "exception" else {}

    def match(self, doc_id) -> list:
        item = self.items[doc_id]
        return matching.table(item.ex, self.master, self._prior(item))

    def _unsettle(self, item, who):
        if item.ex.pop("short", None):
            item.record(who, "dropped the short payment", "the bill changed")

    def short(self, doc_id, who) -> Item:
        """Pay for what arrived at the agreed price, and claim the rest from the vendor."""
        self._user(who)
        item = self._get(doc_id, "exception")
        s = matching.short_pay(item.id, item.ex, self.master, self._prior(item))
        if not s:
            raise Denied("This bill can't be cut down to what arrived.")
        item.remember(who)
        item.ex["short"] = s
        item.editors.add(who)
        cur = item.ex["fields"]["currency"]["value"]
        item.record(who, "short paid", f"{checks.fmt(s['payable'], cur)}; {s['note']} claims {checks.fmt(s['claim'], cur)}")
        self._evaluate(item)
        return item

    def wait(self, doc_id, who) -> Item:
        """Park the bill until the missing goods are recorded."""
        self._user(who)
        item = self._get(doc_id, "exception")
        need = matching.missing(item.ex, self.master, self._prior(item))
        if not need:
            raise Denied("Nothing is missing on this order.")
        item.remember(who)
        po = item.ex["fields"]["po_number"]["value"]
        item.status, item.waiting = "on_hold", {"po": po, "need": need}
        item.record(who, "waiting for delivery", ", ".join(f"{k}: {n} received" for k, n in need.items()) + f" on {po}")
        return item

    def receive(self, po_id, who, sku, qty, ref) -> list:
        """Record a delivery. Bills waiting for it go back through the checks. Returns the documents that moved."""
        self._user(who)
        po = self.master["pos"].get(po_id)
        line = next((x for x in po["lines"] if x["sku"] == sku), None) if po else None
        if not line:
            raise Denied("No such line on that order.")
        if isinstance(qty, bool) or not isinstance(qty, int) or qty < 1:
            raise Denied("Enter how many arrived.")
        if po["status"] != "open":
            raise Denied(f"{po_id} is closed.")
        if line["received"] + qty > line["qty"]:
            raise Denied(f"Only {line['qty'] - line['received']} of {sku} are still due on {po_id}.")
        if not (ref or "").strip():
            raise Denied("Enter the delivery note number.")
        line["received"] += qty
        po["received_by"] = sorted({*po.get("received_by", []), who})
        po.setdefault("deliveries", []).append({"sku": sku, "qty": qty, "ref": ref.strip(), "by": who})
        moved = []
        for item in self.items.values():
            w = item.waiting
            if item.status == "on_hold" and w and w["po"] == po_id and all(x["received"] >= w["need"].get(x["sku"], 0) for x in po["lines"]):
                item.record("system", "delivery recorded", f"{ref.strip()} on {po_id}")
                item.editors.add(who)
                item.before = None
                self._evaluate(item)
                moved.append(item)
        return moved

    # ---------- bank changes ----------
    def _vendor_of(self, item):
        f = item.ex["fields"]
        return checks.match_vendor(f["vendor_name"]["value"], f["tax_id"]["value"], self.master)["id"]

    def verify(self, doc_id, who) -> dict:
        """Open the case for the account on this document, or join the one already open for it."""
        self._user(who)
        item = self._get(doc_id, "exception", "on_hold")
        if "bank_changed" not in {c["id"] for c in item.checks}:
            raise Denied("The account on this bill is the one on file.")
        vid, account = self._vendor_of(item), item.ex["fields"]["bank_account"]["value"]
        for c in self.cases.values():
            if c["vendor"] == vid and c["status"] in ("open", "called"):
                if checks.squash(c["account"]) != checks.squash(account):
                    raise Denied(f"{c['id']} is already open for this vendor with another account. Close it first.")
                if doc_id not in c["docs"]:
                    c["docs"].append(doc_id)
                    bankcase.note(c, who, "added", doc_id)
                return c
        c = bankcase.open_case(item, vid, self.master, self.items.values(), who, self.owed(vid))
        while c["id"] in self.cases:  # the same document asked again after a refusal
            c["id"] += "b"
        self.cases[c["id"]] = c
        item.record(who, "opened a bank case", c["id"])
        return c

    def _case(self, case_id, *allowed):
        c = self.cases[case_id]
        if c["status"] not in allowed:
            raise Denied(f"{case_id} is already {c['status']}." if c["status"] in ("verified", "refused") else "Call the vendor first." if c["status"] == "open" else "The call is already recorded.")
        return c

    def call(self, case_id, who, outcome, spoke_to="", ref="") -> dict:
        """Someone phoned the vendor on the number in the vendor file, not the one on the invoice."""
        self._user(who)
        c = self._case(case_id, "open")
        if outcome not in bankcase.OUTCOMES:
            raise Denied("Pick what the vendor said.")
        if outcome != "no_answer" and not ((spoke_to or "").strip() and (ref or "").strip()):
            raise Denied("Enter who you spoke to and the call reference.")
        c["calls"].append({"by": who, "outcome": outcome, "spoke_to": (spoke_to or "").strip(), "ref": (ref or "").strip(), "phone": self.master["vendors"][c["vendor"]]["phone"]})
        bankcase.note(c, who, bankcase.OUTCOMES[outcome], " ".join(x for x in ((spoke_to or "").strip(), (ref or "").strip()) if x))
        if outcome == "denied":  # refusing is the safe side, so one person is enough
            self._refuse(c, who)
        elif outcome == "confirmed":
            c["status"] = "called"
        return c

    def _refuse(self, c, who):
        c["status"], c["decided_by"] = "refused", who
        self.master.setdefault("refused_accounts", {})[checks.squash(c["account"])] = {"vendor": c["vendor"], "case": c["id"]}
        self._recheck_account(c)

    def _recheck_account(self, c, editor=None):
        for item in self.items.values():
            if item.status in ("exception", "needs_approval") and item.ex["doc_type"] not in checks.NOT_BILLS and checks.squash(item.ex["fields"]["bank_account"]["value"]) == checks.squash(c["account"]):
                item.record("system", f"bank case {c['status']}", c["id"])
                item.before = None
                if editor:
                    item.editors.add(editor)
                self._evaluate(item)

    def decide(self, case_id, who, agree, reason="") -> dict:
        """The second person. Agreeing changes the vendor file; the caller can't also be the one who agrees."""
        user = self._user(who)
        c = self._case(case_id, "called")
        caller = c["calls"][-1]["by"]
        if not user["limit_cents"]:
            raise Denied(f"{user['role']} can't decide this. It needs a manager or the Controller.")
        if who == caller:
            raise Denied("You made the call, so someone else has to decide.")
        if not agree:
            if not (reason or "").strip():
                raise Denied("Say why you're refusing it.")
            bankcase.note(c, who, "refused", reason.strip())
            self._refuse(c, who)
            return c
        c["status"], c["decided_by"] = "verified", who
        bankcase.verified(self.master["vendors"][c["vendor"]], c, who, self.master["policy"]["today"], self.master["policy"]["bank_cooloff_days"])
        bankcase.note(c, who, "verified", f"first payment from {self.master['vendors'][c['vendor']]['bank_from']}")
        self._recheck_account(c, caller)
        return c

    def post(self, doc_id, who="system") -> Item:
        item = self._get(doc_id, "approved")
        if not self.ledger:
            raise Denied("No ledger is connected.")
        item.posted_ref = self.ledger.post(item, self.master)
        item.status = "posted"
        item.record(who, "posted", f"{self.ledger.name} {item.posted_ref}")
        return item
