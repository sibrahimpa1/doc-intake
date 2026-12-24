"""What to pay, when, and from which cash. Money is integer cents and every step is deterministic, so the browser
copy in docintake/web/engine.js gives the same plan and the same bank file (tests/test_parity.py).

plan()     gives every open bill a payment date. A bill waits for the last run before it is due, unless paying
           early for a discount is worth more than the cash costs. The set of discounts is the best one that keeps
           cash above the reserve on every day of the forecast, found by branch and bound.
Payments   turns one date of the plan into a payment run: one person prepares it, another releases it, and
           release checks again that nothing changed since. The result is a NACHA file for the bank."""
from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta

from . import checks
from .bankcase import account_ok, routing_ok
from .parse import days_between, squash
from .statement import reconcile
from .workflow import Denied

HORIZON = 32  # days
MAX_NODES = 50000


def shift(d, n) -> str:
    return (date.fromisoformat(d) + timedelta(days=n)).isoformat()


def run_dates(policy) -> list:
    days = [shift(policy["today"], i) for i in range(HORIZON)]
    return [d for d in days if date.fromisoformat(d).weekday() in policy["pay_weekdays"] and d not in policy["bank_holidays"]]


def cut(cents, bps) -> int:
    return cents * bps // 10000


def carry(cents, days, bps) -> int:
    """What it costs to have the money gone this many days earlier."""
    return cents * bps * max(0, days) // (10000 * 365)


def plan(bills, cash, policy, buffer=None, pins=None, discounts=True) -> dict:
    """`bills`: [{id, vendor, cents (USD), due, disc_bps, disc_by, not_before, hold}]. `pins`: {bill id: date or "skip"}."""
    buffer = policy["cash_buffer_cents"] if buffer is None else buffer
    pins, runs, today = pins or {}, run_dates(policy), policy["today"]
    rows, free = [], []
    for b in sorted(bills, key=lambda b: (b["due"], b["id"])):
        r = {"id": b["id"], "vendor": b["vendor"], "cents": b["cents"], "due": b["due"], "date": None, "pay": b["cents"], "discount": 0, "late": 0, "why": "", "disc_by": b["disc_by"], "disc_bps": b["disc_bps"]}
        rows.append(r)
        if b["hold"]:
            r["why"] = "held"
            continue
        if b["cents"] <= 0:
            r["why"] = "credit"
            continue
        ok = [d for d in runs if not b["not_before"] or d >= b["not_before"]]
        pin = pins.get(b["id"])
        if pin == "skip" or not ok:
            r["why"] = "skipped" if pin == "skip" else "later"
            continue
        r["ok"] = ok
        if pin in ok:
            r["date"], r["why"] = pin, "pinned"
            if discounts and b["disc_bps"] and pin <= b["disc_by"]:
                r["discount"] = cut(b["cents"], b["disc_bps"])
        else:
            on_time = [d for d in ok if d <= b["due"]]
            r["date"], r["why"] = (on_time[-1], "due") if on_time else (ok[0], "late")
            free.append(r)
    events = sorted({*runs, *(f["date"] for f in cash["flows"] if f["date"] >= today), today})

    def balance(paid) -> list:
        """Cash after each event date, given {bill: (date, cents)}."""
        out, bal = [], cash["balance_cents"] + sum(f["cents"] for f in cash["flows"] if cash["as_of"] < f["date"] < today)
        for d in events:
            bal += sum(f["cents"] for f in cash["flows"] if f["date"] == d and d > cash["as_of"]) - sum(c for on, c in paid if on == d)
            out.append(bal)
        return out

    def paid():
        return [(r["date"], r["cents"] - r["discount"]) for r in rows if r["date"]]

    # not enough cash to pay everything on time: the bills due last wait for the next run
    hopeless = set()  # days that stay under the reserve whatever waits; delaying bills for them helps nobody
    for _ in range(len(rows) * len(runs)):
        bal = balance(paid())
        low = next((i for i, c in enumerate(bal) if c < buffer and i not in hopeless), None)
        if low is None:
            break
        movable = [r for r in free if r["date"] <= events[low] and any(d > events[low] for d in r["ok"])]
        if bal[low] + sum(r["cents"] for r in movable) < buffer:
            hopeless.add(low)
            continue
        r = max(movable, key=lambda r: (r["due"], r["cents"], r["id"]))
        r["date"] = next(d for d in r["ok"] if d > r["date"])
        r["why"] = "cash" if r["date"] > r["due"] else r["why"]
    base = balance(paid())

    # which discounts to take
    picks = []
    for r in free:
        early = [d for d in r["ok"] if r["disc_by"] and d <= r["disc_by"]]
        if not (discounts and r["disc_bps"] and early):
            continue
        on, saves = min(early[-1], r["date"]), cut(r["cents"], r["disc_bps"])
        gain = saves - carry(r["cents"] - saves, days_between(on, r["date"]), policy["capital_bps"])
        r["offer"] = {"date": on, "saves": saves, "gain": gain}
        if gain > 0:
            picks.append(r)
    picks.sort(key=lambda r: (-r["offer"]["gain"], r["id"]))
    floor = [min(buffer, c) for c in base]
    best, nodes, chosen = [0, []], [0], []
    rest = [0] * (len(picks) + 1)
    for i in range(len(picks) - 1, -1, -1):
        rest[i] = rest[i + 1] + picks[i]["offer"]["gain"]

    def search(i, bal, gain):
        nodes[0] += 1
        if gain > best[0]:
            best[0], best[1] = gain, list(chosen)
        if i == len(picks) or gain + rest[i] <= best[0] or nodes[0] > MAX_NODES:
            return
        r, o = picks[i], picks[i]["offer"]
        early = [c - (r["cents"] - o["saves"] if o["date"] <= d < r["date"] else 0) + (o["saves"] if d >= r["date"] else 0) for c, d in zip(bal, events)]
        if all(c >= f for c, f in zip(early, floor)):
            chosen.append(i)
            search(i + 1, early, gain + o["gain"])
            chosen.pop()
        search(i + 1, bal, gain)

    search(0, base, 0)
    for r in free:
        if "offer" in r and r["why"] != "cash":
            r["why"] = "costs" if r["offer"]["gain"] <= 0 else "no_cash"
    for i in best[1]:
        r = picks[i]
        r.update(date=r["offer"]["date"], discount=r["offer"]["saves"], why="discount")
    for r in rows:
        if r["date"]:
            r["pay"] = r["cents"] - r["discount"]
            r["late"] = r["cents"] * policy["late_bps_month"] * max(0, days_between(r["due"], r["date"])) // (10000 * 30)
        r.pop("ok", None)
    bal = balance(paid())
    low = min(range(len(bal)), key=lambda i: (bal[i], i))
    return {"rows": rows, "runs": runs, "buffer": buffer, "curve": [{"date": d, "cents": c} for d, c in zip(events, bal)], "lowest": {"date": events[low], "cents": bal[low]},
            "short": max(0, buffer - bal[low]), "saved": sum(r["discount"] for r in rows), "late": sum(r["late"] for r in rows),
            "missed": sum(r["offer"]["saves"] for r in rows if "offer" in r and not r["discount"]), "exact": nodes[0] <= MAX_NODES}


# ---------------------------------------------------------------- the bank file
def _ascii(s, n) -> str:
    return re.sub(r"[^A-Z0-9 .&/-]", " ", str(s).upper())[:n].ljust(n)


def nacha(run, vendors, company) -> str:
    """An ACH credit file (CCD): 94-character records in blocks of ten, with entry hash and control totals."""
    ymd, bank = run["date"].replace("-", "")[2:], company["routing"]
    made = run["made"].replace("-", "")[2:]
    recs = ["101" + bank.rjust(10) + company["id"].rjust(10) + made + "0800" + "A" + "094" + "10" + "1" + _ascii(company["bank"], 23) + _ascii(company["name"], 23) + " " * 8,
            "5220" + _ascii(company["name"], 16) + " " * 20 + company["id"].rjust(10) + "CCD" + _ascii("VENDOR PAY", 10) + ymd + ymd + "   " + "1" + bank[:8] + "0000001"]
    total = hashed = n = 0
    for p in run["payments"]:
        if p["method"] != "ach":
            continue
        routing, account = p["account"].split("-", 1)
        n, total, hashed = n + 1, total + p["cents"], hashed + int(routing[:8])
        recs.append("622" + routing + account[:17].ljust(17) + str(p["cents"]).zfill(10) + _ascii(p["vendor"] + " " + run["id"], 15) + _ascii(vendors[p["vendor"]]["name"], 22) + "  " + "0" + bank[:8] + str(n).zfill(7))
    h = str(hashed % 10 ** 10).zfill(10)
    recs.append("8220" + str(n).zfill(6) + h + "0" * 12 + str(total).zfill(12) + company["id"].rjust(10) + " " * 25 + bank[:8] + "0000001")
    blocks = (len(recs) + 1 + 9) // 10
    recs.append("9000001" + str(blocks).zfill(6) + str(n).zfill(8) + h + "0" * 12 + str(total).zfill(12) + " " * 39)
    recs += ["9" * 94] * (blocks * 10 - len(recs))
    return "\n".join(recs) + "\n"


class Payments:
    """Open bills and payment runs, on top of the review queue. Service saves `bills` and `runs`."""

    def __init__(self, queue, ledger):
        self.q, self.cash = queue, ledger["cash"]
        self.bills = {b["id"]: {**b, "status": "open", "run": None} for b in ledger["bills"]}
        self.runs = {}
        queue.owed = lambda vendor: sum(b["cents"] for b in self.bills.values() if b["vendor"] == vendor and b["status"] == "open")
        queue.booked = lambda: [b for b in self.bills.values() if b["id"] not in queue.items]

    @property
    def master(self):
        return self.q.master

    def sync(self):
        """Bills posted from the review desk become payable, at the amount we agreed to pay."""
        for item in self.q.items.values():
            if item.status == "posted" and item.id not in self.bills:
                f, vid = item.ex["fields"], self.q._vendor_of(item)
                due = f["due_date"]["value"] or shift(f["invoice_date"]["value"], (self.master["vendors"].get(vid) or {"terms": 0})["terms"])
                self.bills[item.id] = {"id": item.id, "vendor": vid, "number": f["invoice_number"]["value"], "date": f["invoice_date"]["value"],
                                       "due": due, "cents": (item.ex.get("short") or {}).get("payable", f["total"]["value"]),
                                       "currency": f["currency"]["value"], "status": "open", "run": None}

    def hold(self, b):
        """Why this bill can't be paid now, or None."""
        v = self.master["vendors"].get(b["vendor"])
        if not v:
            return "Vendor isn't in the vendor file"
        if v["status"] == "blocked":
            return "Vendor on hold"
        c = next((c for c in self.q.cases.values() if c["vendor"] == b["vendor"] and c["status"] in ("open", "called")), None)
        if c:
            return f"Bank change {c['id']}"
        if v["currency"] == "USD" and not routing_ok(v["bank"]):
            return "Routing number is wrong"
        if v["currency"] == "USD" and not account_ok(v["bank"]):
            return "Account number is wrong"
        return None

    def usd(self, b):
        rate = self.master["policy"]["fx_to_usd"].get(b["currency"], 1.0)
        return int(abs(b["cents"]) * rate + 0.5) * (1 if b["cents"] >= 0 else -1)

    def open_bills(self) -> list:
        self.sync()
        out = []
        for b in self.bills.values():
            if b["status"] != "open":
                continue
            v = self.master["vendors"].get(b["vendor"]) or {}
            d = v.get("discount") if b["cents"] > 0 else None
            out.append({"id": b["id"], "vendor": b["vendor"], "cents": self.usd(b), "due": b["due"], "disc_bps": d["bps"] if d else 0, "disc_by": shift(b["date"], d["days"]) if d else None,
                        "not_before": v.get("bank_from"), "hold": self.hold(b)})
        return out

    def cash_now(self):
        """The forecast less every run the bank balance doesn't include yet. Paid runs count until the balance is newer."""
        going = [{"date": max(r["date"], self.cash["as_of"]), "label": r["id"], "cents": -r["total"]} for r in self.runs.values()
                 if r["status"] in ("prepared", "released") or r["status"] == "paid" and r["date"] >= self.cash["as_of"]]
        now = sum(g["cents"] for g in going if g["date"] <= self.cash["as_of"])
        return {"as_of": self.cash["as_of"], "balance_cents": self.cash["balance_cents"] + now, "flows": self.cash["flows"] + [g for g in going if g["date"] > self.cash["as_of"]]}

    def plan(self, buffer=None, pins=None, discounts=True):
        return plan(self.open_bills(), self.cash_now(), self.master["policy"], buffer, pins, discounts)

    def statement(self, doc_id) -> dict:
        """A vendor's statement, line by line against our books."""
        item = self.q.items[doc_id]
        if item.ex["doc_type"] != "statement":
            raise Denied(f"{doc_id} isn't a statement.")
        self.sync()
        return reconcile(item, self.q, self.bills)

    # ---------- runs ----------
    def _payments(self, on, ids):
        """One payment per vendor: its bills less its credits, with the discounts that apply on that date."""
        by, open_ = {}, {b["id"]: b for b in self.open_bills()}
        for i in ids:
            b = open_.get(i)
            if b is None:
                raise Denied(f"{i} isn't open for payment.")
            if b["hold"]:
                raise Denied(f"{i} is held: {b['hold']}.")
            if b["not_before"] and on < b["not_before"]:
                raise Denied(f"{i} can't be paid before {b['not_before']}: the vendor's account is new.")
            d = cut(b["cents"], b["disc_bps"]) if b["disc_bps"] and on <= b["disc_by"] else 0
            p = by.setdefault(b["vendor"], {"vendor": b["vendor"], "account": self.master["vendors"][b["vendor"]]["bank"], "method": "ach" if self.master["vendors"][b["vendor"]]["currency"] == "USD" else "wire", "bills": [], "cents": 0, "discount": 0})
            p["bills"].append({"id": i, "cents": b["cents"] - d})
            p["cents"] += b["cents"] - d
            p["discount"] += d
        for vid, p in by.items():  # credits come off by themselves, as long as something is left to pay
            for b in sorted(open_.values(), key=lambda b: b["id"]):
                if b["vendor"] == vid and b["cents"] < 0 and b["id"] not in ids and p["cents"] + b["cents"] > 0:
                    p["bills"].append({"id": b["id"], "cents": b["cents"]})
                    p["cents"] += b["cents"]
            if p["cents"] <= 0:
                raise Denied(f"{self.master['vendors'][vid]['name']} owes us more than this pays.")
        return [by[k] for k in sorted(by)]

    def prepare(self, who, on, ids) -> dict:
        self.q._user(who)
        ids = list(dict.fromkeys(ids or []))
        if on not in run_dates(self.master["policy"]):
            raise Denied(f"{on} isn't a payment day.")
        if not ids:
            raise Denied("Pick at least one bill.")
        pays = self._payments(on, ids)
        rid = f"PR-{len(self.runs) + 101}"
        r = {"id": rid, "date": on, "made": self.master["policy"]["today"], "status": "prepared", "payments": pays, "total": sum(p["cents"] for p in pays), "discount": sum(p["discount"] for p in pays),
             "by": who, "released_by": None, "file_sha": None, "log": []}
        self.runs[rid] = r
        for p in pays:
            for b in p["bills"]:
                self.bills[b["id"]].update(status="in_run", run=rid)
        self._log(r, who, "prepared", checks.fmt(r["total"]))
        return r

    @staticmethod
    def _log(r, who, action, detail=""):
        r["log"].append({"seq": len(r["log"]) + 1, "who": who, "action": action, "detail": detail})

    def _run(self, rid, *allowed):
        r = self.runs[rid]
        if r["status"] not in allowed:
            raise Denied(f"{rid} is already {r['status']}.")
        return r

    def cancel(self, who, rid) -> dict:
        self.q._user(who)
        r = self._run(rid, "prepared")
        for p in r["payments"]:
            for b in p["bills"]:
                self.bills[b["id"]].update(status="open", run=None)
        r["status"] = "cancelled"
        self._log(r, who, "cancelled")
        return r

    def release_block(self, who, rid):
        """Why this person can't release this run, or None."""
        user, r = self.q._user(who), self.runs[rid]
        if who == r["by"]:
            return "You prepared this run, so someone else has to release it."
        if r["total"] > user["limit_cents"]:
            return f"Above your limit of {checks.fmt(user['limit_cents'])}." if user["limit_cents"] else f"{user['role']}s can't release payments."
        if r["date"] < self.master["policy"]["today"]:
            return "Its payment day has passed. Cancel it and prepare a new one."
        for p in r["payments"]:
            v = self.master["vendors"][p["vendor"]]
            if squash(v["bank"]) != squash(p["account"]) or (v.get("bank_from") and r["date"] < v["bank_from"]):
                return f"{v['name']}'s account changed after this run was prepared. Cancel it and prepare a new one."
            why = self.hold({"vendor": p["vendor"]})
            if why:
                return f"{v['name']}: {why}. Cancel the run and prepare a new one."
            if who in v.get("bank_by", []) and squash(v.get("bank_paid")) != squash(v["bank"]):
                return f"You worked on {v['name']}'s new account, so someone else releases its first payment."
        return None

    def release(self, who, rid) -> dict:
        r = self._run(rid, "prepared")
        why = self.release_block(who, rid)
        if why:
            raise Denied(why)
        r["status"], r["released_by"] = "released", who
        r["file_sha"] = hashlib.sha256(self.file(rid).encode()).hexdigest()
        self._log(r, who, "released", checks.fmt(r["total"]))
        return r

    def file(self, rid) -> str:
        """The same bytes every time, so a second download can be recognised as the same file."""
        r = self._run(rid, "released", "paid")
        return nacha(r, self.master["vendors"], self.master["policy"]["ach"])

    def confirm(self, who, rid, ref) -> dict:
        """The bank has taken the file: the bills are paid."""
        self.q._user(who)
        r = self._run(rid, "released")
        if not (ref or "").strip():
            raise Denied("Enter the bank's confirmation number.")
        for p in r["payments"]:
            v = self.master["vendors"][p["vendor"]]
            v["bank_paid"] = p["account"]
            for b in p["bills"]:
                self.bills[b["id"]]["status"] = "paid"
        r["status"], r["bank_ref"] = "paid", ref.strip()
        self._log(r, who, "confirmed by the bank", ref.strip())
        return r

