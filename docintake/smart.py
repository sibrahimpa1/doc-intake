"""What the service learns as it runs. Every decision here is code; nothing is guessed by a model.

- SpendWatch: each vendor's usual bill, from the ledger history and what has been posted since. A bill far
  above the usual amount is not posted automatically; a manager takes a second look.
- GlMemory: which GL account reviewers use for which words on a vendor's lines. Reviewers' corrections weigh
  more than plain history. A suggestion is made only when the evidence is strong and one-sided.
- digest(): the morning summary for the AP channel: what waits, for whom, what is due, what broke.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from statistics import median

from . import checks
from .data import ROOT

STOP = {"with", "from", "case", "units", "hours", "labor", "monthly", "annual", "service", "services", "charge", "installed", "replacement"}
RATIO, MIN_GAP_CENTS, WINDOW = 2.5, 100000, 12
MIN_SCORE, MIN_SHARE = 4, 0.8


def history():
    return json.loads((ROOT / "data" / "history.json").read_text())


def tokens(text):
    return sorted({w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in STOP})


class SpendWatch:
    def __init__(self, past):
        self.amounts = {}
        for b in past:
            self.amounts.setdefault(b["vendor"], []).append(b["total"])

    def record(self, vendor, cents):
        if vendor:
            self.amounts.setdefault(vendor, []).append(cents)

    def look(self, vendor, cents):
        """{"unusual": bool, "usual": median, "ratio": x, "bills": n, "why": text} or None without enough history."""
        past = self.amounts.get(vendor, [])[-WINDOW:]
        if len(past) < 4 or cents is None or cents <= 0:
            return None
        usual = int(median(past))
        ratio = round(cents / usual, 2) if usual else None
        unusual = bool(ratio and ratio >= RATIO and cents - usual >= MIN_GAP_CENTS)
        why = (f"{ratio}× this vendor's usual bill (median of the last {len(past)}: ${usual / 100:,.2f})" if unusual
               else f"within this vendor's usual range (median of the last {len(past)}: ${usual / 100:,.2f})")
        return {"unusual": unusual, "usual": usual, "ratio": ratio, "bills": len(past), "low": min(past), "high": max(past), "why": why}


class GlMemory:
    """Backed by the gl_memory table, so what reviewers teach survives restarts."""

    def __init__(self, store):
        self.s = store

    def seed(self, past):
        if self.s.x("SELECT 1 FROM gl_memory LIMIT 1").fetchone():
            return
        for b in past:
            for l in b["lines"]:
                self.learn(b["vendor"], l["description"], l["gl"], 2 if l["corrected_by"] else 1)

    def learn(self, vendor, description, gl, weight=2):
        if not vendor:  # an unknown or look-alike vendor teaches nothing
            return
        for t in tokens(description):
            self.s.x("INSERT INTO gl_memory VALUES (?,?,?,?) ON CONFLICT(vendor, token, gl) DO UPDATE SET weight=weight+excluded.weight",
                     (vendor, t, gl, weight))

    def suggest(self, vendor, description, current):
        """Use the line's most telling word: the one whose past lines went most consistently to one account.
        A word used for several accounts (cooler: repairs and equipment) counts for less than one that never varies."""
        ts = tokens(description)
        if not vendor or not ts:
            return None
        rows = self.s.x(f"SELECT token, gl, weight FROM gl_memory WHERE vendor=? AND token IN ({','.join('?' * len(ts))})", [vendor, *ts]).fetchall()
        per = {}
        for r in rows:
            per.setdefault(r["token"], {})[r["gl"]] = r["weight"]
        best = None
        for tok, dist in per.items():
            gl = max(dist, key=lambda g: (dist[g], g))
            n, purity = sum(dist.values()), dist[gl] / sum(dist.values())
            if n >= MIN_SCORE and purity >= MIN_SHARE and (best is None or (purity, n) > (best[2], best[3])):
                best = (tok, gl, purity, n)
        if not best or best[1] == current:
            return None
        return {"gl": best[1], "from": current, "score": best[3], "share": round(best[2], 2), "words": [best[0]]}

    def rules(self, vendor=None, limit=20):
        q = "SELECT vendor, token, gl, weight FROM gl_memory" + (" WHERE vendor=?" if vendor else "") + " ORDER BY weight DESC, vendor, token LIMIT ?"
        return [dict(r) for r in self.s.x(q, ([vendor] if vendor else []) + [limit])]


def digest(svc, today: date):
    """The morning summary, computed from the database. Returns the structured digest and the Slack text."""
    docs = svc.s.list("documents", limit=100000)
    by = {}
    for d in docs:
        by.setdefault(d["_status"], []).append(d)
    waiting = {}
    for d in by.get("needs_approval", []):
        a = d.get("approver") or "?"
        w = waiting.setdefault(a, {"count": 0, "cents": 0})
        w["count"] += 1
        w["cents"] += abs(checks.amount_usd(svc.queue.items[d["id"]].ex, svc.m)) if d["id"] in svc.queue.items else 0
    old = [d["id"] for d in by.get("exception", []) if d.get("received_at") and date.fromisoformat(d["received_at"][:10]) <= today - timedelta(days=3)]
    due = sorted((d for d in docs if d["_status"] in ("exception", "needs_approval", "approved", "on_hold") and d.get("due")
                  and date.fromisoformat(d["due"]) <= today + timedelta(days=7)), key=lambda d: d["due"])
    held = [d["id"] for d in docs if (d.get("signals") or {}).get("unusual") and d["_status"] == "needs_approval"]
    renewals = [o["doc"]["id"] for o in svc.other.values() if any(c["id"].startswith("renewal") for c in o.get("checks", []))]
    dead = [j["id"] for j in svc.jobs.list("dead")]
    out = {"date": today.isoformat(), "counts": {k: len(v) for k, v in sorted(by.items())}, "waiting": waiting, "old_exceptions": old,
           "due_soon": [{"id": d["id"], "due": d["due"], "status": d["_status"], "total": d.get("total")} for d in due], "unusual": held,
           "renewals": renewals, "dead_jobs": dead}
    names = {k: u["name"].split()[0] for k, u in svc.roles.users.items()}
    lines = [f"*AP morning summary, {today:%a %d %b}*"]
    lines.append(f"{len(by.get('exception', []))} with a problem, {len(by.get('needs_approval', []))} waiting for approval, {len(by.get('posted', []))} posted.")
    for k, w in sorted(waiting.items()):
        lines.append(f"• {names.get(k, k)}: {w['count']} to approve, ${w['cents'] / 100:,.2f}")
    if due:
        lines.append(f"• Due within 7 days or overdue, not posted: {', '.join(d['id'] + ' (' + d['due'][5:] + ')' for d in due[:8])}")
    if old:
        lines.append(f"• Problems older than 3 days: {', '.join(old[:8])}")
    if held:
        lines.append(f"• Unusual amounts waiting for approval: {', '.join(held)}")
    if renewals:
        lines.append(f"• Contract renewals to decide: {', '.join(renewals)}")
    if dead:
        lines.append(f"• Jobs that need a person: {', '.join('#' + str(j) for j in dead)}")
    out["text"] = "\n".join(lines)
    return out
