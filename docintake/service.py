"""The running service: intake from email, Google Drive and uploads, processing as background jobs,
the review queue persisted in SQLite, posting to QuickBooks or Xero with idempotency keys, and an
audit log for every action. The AP rules live in workflow.py and checks.py; contracts, tax forms
and purchase orders in doctypes.py. This module only wires them to storage, jobs and integrations.

    intake.poll ──▶ document.process ──▶ (review by people) ──▶ ledger.post ──▶ notify
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
from contextlib import contextmanager
from datetime import date, datetime, timezone

from . import checks, doctypes, smart
from .data import ROOT, CannotExtract, ReplayExtractor, blank, corpus, master, payables
from .ledger import _parts, gl_for, qbo_bill, xero_invoice
from .payments import Payments
from .platform.access import ApiKeys, RateLimit, Webhooks
from .platform.adapters import Mock
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.store import Conflict, Store
from .workflow import Denied, Item, Queue

log = logging.getLogger("docintake")

PERMISSIONS = {
    "document.read": ["AP clerk", "AP manager", "Controller", "Auditor"],
    "document.correct": ["AP clerk", "AP manager", "Controller"],
    "document.override": ["AP manager", "Controller"],
    "document.approve": ["AP manager", "Controller"],
    "document.reject": ["AP clerk", "AP manager", "Controller"],
    "document.post": ["AP manager", "Controller"],
    "delivery.record": ["AP clerk", "AP manager", "Controller"],
    "bank.call": ["AP clerk", "AP manager", "Controller"],
    "bank.decide": ["AP manager", "Controller"],
    "payments.read": ["AP clerk", "AP manager", "Controller", "Auditor"],
    "payments.prepare": ["AP clerk", "AP manager", "Controller"],
    "payments.release": ["AP manager", "Controller"],
    "intake.run": ["AP clerk", "AP manager", "Controller"],
    "jobs.manage": ["Controller"],
    "settings.edit": ["Controller"],
    "audit.read": ["AP manager", "Controller", "Auditor"],
    "digest.read": ["AP clerk", "AP manager", "Controller", "Auditor"],
}

DEFAULT_SETTINGS = {"ledger": "quickbooks", "auto_post": True, "notify_channel": "#ap-approvals", "retention_days": 2555, "rate_limit_per_minute": 120,
                    "intake_sources": ["email:ap@alderfinch.example", "email:vendors@alderfinch.example", "drive:/Legal/Inbox", "drive:/Vendors/Onboarding"]}


DEV_SECRET = "dev-webhook-secret"


def cell(v):
    """Spreadsheets run text that starts with = + - @ as a formula. A leading apostrophe keeps it text."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def other_docs():
    return json.loads((ROOT / "data" / "docs" / "other.json").read_text())


class Mailbox(Mock):
    """Email intake (Gmail or Microsoft 365 in production): returns new messages with attachments."""

    def __init__(self, name, docs):
        super().__init__(name)
        self.docs, self.seen = docs, set()

    def call(self, op, **kw):
        super().call(op, **kw)
        new = [d for d in self.docs if d["id"] not in self.seen]
        self.seen |= {d["id"] for d in new}
        return new


class LedgerAdapter(Mock):
    """QuickBooks Online or Xero. Idempotent on the document id, like the real APIs with a request id."""

    def __init__(self, name):
        super().__init__(name)
        self.posted = {}

    def call(self, op, **kw):
        super().call(op, **kw)
        key = kw["key"]
        if key not in self.posted:  # the reference follows from the key, so the API and the worker agree on it
            self.posted[key] = f"{'QBO' if 'quick' in self.name.lower() else 'XERO'}-{10000 + int(hashlib.sha256(key.encode()).hexdigest(), 16) % 90000}"
        return {"ref": self.posted[key], "duplicate": len([c for c in self.calls if c.get("key") == key]) > 1}


class Service:
    def __init__(self, store=None, today=None, extractor=None, auth=None):
        self.m = master()
        # the demo lives on one fixed day; a live service passes date.today and the calendar moves with it
        self._clock = today if callable(today) else None
        self.today = today() if self._clock else today or date.fromisoformat(self.m["policy"]["today"])
        self.m["policy"]["today"] = self.today.isoformat()
        self.s = store or Store()
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=60)
        users = {k: {"name": u["name"], "role": u["role"]} for k, u in self.m["users"].items()}
        users["ivy"] = {"name": "Ivy Chen", "role": "Auditor"}
        self.roles = Roles(users, PERMISSIONS)
        ap = [d for d in corpus()]
        other = other_docs()
        self.adapters = {
            "gmail": Mailbox("Gmail (ap@ and vendors@)", ap + [d for d in other if d["source"].startswith("email")]),
            "drive": Mailbox("Google Drive (Legal, Vendors)", [d for d in other if d["source"].startswith("drive")]),
            "upload": Mailbox("Uploads (web and API)", [d for d in other if d["source"] == "upload"]),
            "quickbooks": LedgerAdapter("QuickBooks Online"),
            "xero": LedgerAdapter("Xero"),
            "slack": Mock("Slack notifications"),
            "claude": Mock("Document reading (sample)"),
        }
        self.keys = ApiKeys(self.s, self.roles)
        self.allow_user_header = (auth or os.environ.get("DOCINTAKE_AUTH", "dev")) == "dev"
        secret = os.environ.get("DOCINTAKE_WEBHOOK_SECRET", "")
        if not self.allow_user_header and secret in (DEV_SECRET, "change-me"):
            secret = ""  # a published secret is no secret
        self.webhooks = Webhooks(self.s, secret or (DEV_SECRET if self.allow_user_header else ""))
        self.queue = Queue(self.m, extractor or ReplayExtractor(), None)
        self.queue.watch = self._watch
        self.pay = Payments(self.queue, payables())
        # everything besides documents that people change: loaded and saved with every action, like the documents
        self.books = {"vendors": self.m["vendors"], "orders": self.m["pos"], "refused": self.m.setdefault("refused_accounts", {}),
                      "cases": self.queue.cases, "bills": self.pay.bills, "runs": self.pay.runs}
        self.other = {}
        self.signals = {}  # document id -> spend watch result
        self.past = past = smart.history()
        self.spend = smart.SpendWatch(past)
        self.gl = smart.GlMemory(self.s)
        self.gl.seed(past)
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None:
                self.s.set_setting(k, v)
        self.limits = RateLimit(self.s.clock, self.s.setting("rate_limit_per_minute"))
        self._versions = {}  # document id -> the version this process has in memory
        self._pages = {b: {} for b in self.books}  # the same for the books: id -> (version, text)
        self._handlers()
        with self.s.tx():  # a new database starts from the vendor file, the orders and the open bills
            if not self.s.versions("vendors"):
                self._flush()
            else:
                for b in self.books.values():
                    b.clear()
        with self._work():
            pass

    # ---------- state that survives a restart ----------
    @staticmethod
    def _state(item):
        return {"doc": item.doc, "ex": item.ex, "raw": item.raw, "status": item.status, "approver": item.approver, "checks": item.checks,
                "overrides": item.overrides, "editors": sorted(item.editors), "log": item.log, "posted_ref": item.posted_ref, "approved_by": item.approved_by, "waiting": item.waiting, "before": item.before}

    @contextmanager
    def _work(self):
        """One unit of work: see what the other process saved, change things, write them, the audit entry and the
        follow-up job together. If anything fails nothing is written, and memory is read back from the database."""
        with self.s.lock:
            try:
                with self.s.tx():
                    if self._clock:
                        self.today = self._clock()
                        self.m["policy"]["today"] = self.today.isoformat()
                    self._sync()
                    yield
                    self._flush()
            except BaseException:
                self._versions.clear()
                for p in self._pages.values():
                    p.clear()
                raise

    def _flush(self):
        """Save every entry of the books that changed."""
        for name, book in self.books.items():
            for k, v in book.items():
                text = json.dumps(v, sort_keys=True)
                if self._pages[name].get(k, (0, None))[1] != text:
                    self._pages[name][k] = (self.s.put(name, k, v, status=v.get("status")), text)

    def _sync(self):
        """The API and the worker share the database, not memory. Reload every document that moved on without us."""
        for name, book in self.books.items():
            have, pages = self.s.versions(name), self._pages[name]
            for k in [k for k in book if k not in have]:
                del book[k]
            for k, v in have.items():
                if pages.get(k, (None,))[0] != v or k not in book:
                    row = self.s.get(name, k)
                    book[k] = {x: y for x, y in row.items() if x not in ("_status", "_version")}
                    pages[k] = (row["_version"], json.dumps(book[k], sort_keys=True))
        rows = self.s.versions("documents")
        stale = [k for k, v in rows.items() if self._versions.get(k) != v]
        for k in [k for k in (*self.queue.items, *self.other) if k not in rows]:  # never committed
            self.queue.items.pop(k, None)
            self.other.pop(k, None)
        for k in stale:
            self._load(k, self.s.get("documents", k))
        if stale:
            self.spend = smart.SpendWatch(self.past)
            for it in self.queue.items.values():
                if it.status == "posted":
                    self.spend.record(self._vendor(it), abs(checks.amount_usd(it.ex, self.m)))
            for a in ("gmail", "drive", "upload"):
                self.adapters[a].seen |= set(rows)

    def _load(self, doc_id, row):
        st = row.get("state")
        self._versions[doc_id] = row["_version"]
        self.signals.pop(doc_id, None)
        if row.get("signals"):
            self.signals[doc_id] = row["signals"]
        if st and "ex" in st:
            it = Item(st["doc"], st["ex"])
            it.raw, it.status, it.approver, it.checks = st["raw"], st["status"], st["approver"], st["checks"]
            it.overrides, it.editors, it.log = st["overrides"], set(st["editors"]), st["log"]
            it.posted_ref, it.approved_by = st["posted_ref"], st["approved_by"]
            it.waiting, it.before = st.get("waiting"), st.get("before")
            self.queue.items[it.id] = it
        elif st:
            self.other[doc_id] = st

    def version(self, doc_id):
        d = self.s.get("documents", doc_id)
        if d is None:
            raise KeyError(doc_id)
        return d["_version"]

    # ---------- jobs ----------
    def _handlers(self):
        j = self.jobs

        @j.handler("intake.poll")
        def poll(p, job):
            got = self.adapters[p["source"]].call("list_new")
            for d in got:
                self.jobs.enqueue("document.process", {"id": d["id"], "source": p["source"]}, key=f"process:{d['id']}")
            return {"new": [d["id"] for d in got]}

        @j.handler("document.process")
        def process(p, job):
            d = self._doc(p["id"])
            if d is None:
                raise Permanent(f"{p['id']} is not in the mailbox any more")
            seen = self.s.get("documents", d["id"])
            if seen:  # a second run of the same job must not undo what people did since
                return {"type": seen.get("type"), "status": seen["_status"]}
            self.adapters["claude"].call("extract", doc=p["id"])
            if "text" in d:  # contracts, tax forms, purchase orders
                r = doctypes.run(d, self.m, self.today)
                with self._work():
                    self.other[d["id"]] = {"doc": d, **r, "log": []}
                    self._save_other(d["id"])
                    self.audit.record("system", "document.classified", d["id"], {"type": r["type"], "status": r["status"]})
                    if r["status"] in ("exception", "needs_review"):
                        self.jobs.enqueue("notify", {"id": d["id"], "why": r["status"]}, key=f"notify:{d['id']}:{r['status']}")
                return {"type": r["type"], "status": r["status"]}
            try:
                ex = self.queue.extractor.extract(d)
            except CannotExtract as e:  # the document still reaches a person, who keys it in
                log.warning("manual entry", extra={"ctx": {"doc": d["id"], "why": str(e)}})
                ex = blank(d["id"])
            with self._work():
                item = self.queue.ingest({k: v for k, v in d.items() if k != "_bytes"}, ex)
                self._save(item)
                self.audit.record("system", "document.checked", item.id, {"type": item.ex.get("doc_type", "invoice"), "status": item.status})
                if item.status == "approved" and self.s.setting("auto_post"):
                    self._enqueue_post(item)
                elif item.status in ("exception", "needs_approval"):
                    self.jobs.enqueue("notify", {"id": item.id, "why": item.status}, key=f"notify:{item.id}:{item.status}")
            return {"type": item.ex.get("doc_type", "invoice"), "status": item.status}

        @j.handler("ledger.post")
        def post(p, job):
            with self._work():
                item = self.queue.items.get(p["id"])
                if item is None:
                    raise Permanent(f"{p['id']} is not in the queue")
                if item.status == "posted":  # the worker stopped after posting and before saying so
                    return {"ref": item.posted_ref, "duplicate": True}
                if item.status != "approved":
                    raise Permanent(f"{item.id} is {item.status}, not approved")
                name = self.s.setting("ledger")
                payload = qbo_bill(item, self.m) if name == "quickbooks" else xero_invoice(item, self.m)
            # outside the transaction: a slow ledger must not block the desk. The key makes a repeat harmless.
            res = self.adapters[name].call("create_credit" if item.ex["doc_type"] == "credit_note" else "create_bill", key=f"bill:{item.id}", payload=payload)
            with self._work():
                item = self.queue.items[p["id"]]
                item.posted_ref, item.status, item.before = res["ref"], "posted", None
                self.pay.sync()
                self.spend.record(self._vendor(item), abs(checks.amount_usd(item.ex, self.m)))
                item.record(p.get("by", "system"), "posted", f"{name} {res['ref']}")
                self._save(item)
                self.audit.record(p.get("by", "system"), "ledger.posted", item.id, {"ledger": name, "ref": res["ref"]})
            return res

        @j.handler("digest.daily")
        def daily(p, job):
            with self._work():
                d = smart.digest(self, date.fromisoformat(p["date"]))
            self.adapters["slack"].call("post_message", channel=self.s.setting("notify_channel"), text=d["text"])
            self.s.put("digests", d["date"], d, status="sent")
            return {"date": d["date"], "lines": d["text"].count("\n") + 1}

        @j.handler("notify")
        def notify(p, job):
            return self.adapters["slack"].call("post_message", channel=self.s.setting("notify_channel"), text=f"{p['id']}: {p['why'].replace('_', ' ')}")

    def schedule_digest(self, day=None):
        """Once a day: the key is the date, so the worker can ask every minute and it still goes out once."""
        day = day or self.today.isoformat()
        return self.jobs.enqueue("digest.daily", {"date": day}, key=f"digest:{day}")

    def _enqueue_post(self, item, by="system"):
        """One posting job per approval: asking twice adds nothing, approving again after a rework does."""
        n = sum(e["action"] == "approved" for e in item.log)
        return self.jobs.enqueue("ledger.post", {"id": item.id, "by": by}, key=f"post:{item.id}" + (f":{n}" if n > 1 else ""))

    def _doc(self, doc_id):
        for d in corpus() + other_docs():
            if d["id"] == doc_id:
                return d
        up = self.s.get("uploads", doc_id)
        return {k: v for k, v in up.items() if k not in ("_status", "_version")} if up else None

    def upload(self, who, filename, blob):
        """A PDF from the web or the API. The same file twice is one document."""
        from .extract import pdf_document

        u = self.roles.require(who, "intake.run")
        d = pdf_document(blob, name=filename)
        d.update(received_at=datetime.fromtimestamp(self.s.clock(), timezone.utc).isoformat(timespec="minutes")[:16], sender=u["name"], uploaded_by=who, truth={})
        with self._work():
            if self.s.get("uploads", d["id"]):
                return {"id": d["id"], "duplicate": True, "job": None}
            self.s.put("uploads", d["id"], d, status="received")
            job = self.jobs.enqueue("document.process", {"id": d["id"], "source": "upload"}, key=f"process:{d['id']}")
            self.audit.record(who, "document.uploaded", d["id"], {"file": d["file"], "sha256": d["sha256"]}, role=u["role"])
        return {"id": d["id"], "duplicate": False, "job": job["id"]}

    def _save(self, item, expect_version=None):
        f = item.ex["fields"]
        self._versions[item.id] = self.s.put("documents", item.id, {"id": item.id, "type": item.ex.get("doc_type", "invoice"), "family": "Accounts payable", "vendor": f["vendor_name"]["value"],
                                         "total": f["total"]["value"], "currency": f["currency"]["value"], "checks": [c["id"] for c in item.checks],
                                         "approver": item.approver, "posted_ref": item.posted_ref, "due": f["due_date"]["value"], "number": f["invoice_number"]["value"],
                                         "received_at": item.doc.get("received_at"), "signals": self.signals.get(item.id), "log": item.log, "state": self._state(item)}, status=item.status, expect_version=expect_version)

    def _save_other(self, doc_id):
        o = self.other[doc_id]
        self._versions[doc_id] = self.s.put("documents", doc_id, {"id": doc_id, "type": o["type"], "family": doctypes.TYPES[o["type"]]["family"] if o["type"] else None,
                                        "title": o["doc"]["title"], "checks": [c["id"] for c in o["checks"]], "route": o["route"],
                                        "received_at": o["doc"].get("received_at"), "state": o}, status=o["status"])

    # ---------- what people do ----------
    def act(self, who, action, doc_id, *args, expect_version=None, learn=True):
        """Every person's action goes through here: permission, the rule in workflow.py, storage, audit.
        expect_version (the If-Match of the API) refuses the action if someone else saved the document first."""
        perm = {"correct": "document.correct", "correct_line": "document.correct", "override": "document.override", "approve": "document.approve",
                "reject": "document.reject", "hold": "document.correct", "release": "document.correct", "short": "document.correct", "wait": "document.correct",
                "undo": "document.correct"}[action]
        u = self.roles.require(who, perm)
        with self._work():
            if doc_id not in self.queue.items:
                raise KeyError(doc_id)
            if expect_version is not None and self.version(doc_id) != expect_version:
                raise Conflict(f"{doc_id} changed since you opened it (now version {self.version(doc_id)}). Reload it.")
            if action == "correct_line":
                before = self._line_gl(doc_id, args[0])
                item = self.queue.correct_line(doc_id, who, args[0], **args[1])
                if learn and "gl" in args[1] and args[1]["gl"] != before:
                    self.gl.learn(self._vendor(item), item.ex["lines"][args[0]]["description"], args[1]["gl"])
            else:
                if action == "undo":
                    self._recall_post(self.queue.items[doc_id])
                item = getattr(self.queue, action)(doc_id, who, *args)
            self._save(item)
            self.audit.record(who, f"document.{action}", doc_id, {"args": [str(a) for a in args], "status": item.status}, role=u["role"])
            if item.status == "approved" and action == "approve":
                self._enqueue_post(item, who)
            return item

    def _recall_post(self, item):
        """Undoing an approval also takes its posting job back, unless the worker is already sending it."""
        if item.status != "approved":
            return
        job = self._enqueue_post(item)
        if self.jobs.get(job["id"])["status"] == "running":
            raise Denied(f"{item.id} is being posted right now.")
        self.s.x("UPDATE jobs SET status='dropped', finished_at=? WHERE id=?", (self.s.clock(), job["id"]))

    def approve_many(self, who, doc_ids):
        """Each bill on its own: one that can't be approved doesn't stop the others, and the answer says why."""
        self.roles.require(who, "document.approve")
        out = []
        for d in list(dict.fromkeys(doc_ids))[:200]:
            try:
                item = self.act(who, "approve", d)
                out.append({"id": d, "ok": item.status == "approved", "status": item.status, "why": None if item.status == "approved" else "The checks found something new."})
            except (Denied, KeyError) as e:
                out.append({"id": d, "ok": False, "status": None, "why": str(e) if isinstance(e, Denied) else "No such document."})
        return out

    def ways_out(self, who, doc_id):
        """The open problems on a document with the actions that solve them, and the three-way match."""
        self.roles.require(who, "document.read")
        with self._work():
            return {"fixes": self.queue.fixes(doc_id), "match": self.queue.match(doc_id)}

    def _saved(self, items):
        for item in items:
            self._save(item)

    # ---------- deliveries, bank changes, payment runs ----------
    def receive(self, who, po_id, sku, qty, ref):
        u = self.roles.require(who, "delivery.record")
        with self._work():
            moved = self.queue.receive(po_id, who, sku, qty, ref)
            self._saved(moved)
            self.audit.record(who, "delivery.recorded", po_id, {"sku": sku, "qty": qty, "ref": ref, "released": [i.id for i in moved]}, role=u["role"])
            return {"order": po_id, "released": [{"id": i.id, "status": i.status} for i in moved]}

    def bank_case(self, who, step, target, *args):
        """step: verify (target is a document), call or decide (target is a case)."""
        u = self.roles.require(who, "bank.decide" if step == "decide" else "bank.call")
        with self._work():
            c = getattr(self.queue, step)(target, who, *args)
            self._saved([i for i in self.queue.items.values() if i.id in c["docs"] or (i.status != "posted" and checks.squash(i.ex["fields"]["bank_account"]["value"]) == checks.squash(c["account"]))])
            self.audit.record(who, f"bank.{step}", c["id"], {"vendor": c["vendor"], "account": f"ending {c['account'][-4:]}", "status": c["status"], "calls": len(c["calls"])}, role=u["role"])
            return dict(c)

    def cases(self, who):
        self.roles.require(who, "document.read")
        with self._work():
            return list(self.queue.cases.values())

    def payment_plan(self, who, buffer=None, pins=None, discounts=True):
        self.roles.require(who, "payments.read")
        with self._work():
            return self.pay.plan(buffer, pins, discounts)

    def statement(self, who, doc_id):
        """A vendor's statement against our books: every line, and what makes the balances differ."""
        self.roles.require(who, "document.read")
        with self._work():
            return self.pay.statement(doc_id)

    def payment_runs(self, who):
        self.roles.require(who, "payments.read")
        with self._work():
            return list(self.pay.runs.values())

    def payment_run(self, who, step, *args):
        """step: prepare, release, cancel or confirm."""
        u = self.roles.require(who, "payments.release" if step == "release" else "payments.prepare")
        with self._work():
            r = getattr(self.pay, step)(who, *args)
            self.audit.record(who, f"payments.{step}", r["id"], {"date": r["date"], "total": r["total"], "payments": len(r["payments"]), "sha256": r["file_sha"]}, role=u["role"])
            return dict(r)

    def payment_file(self, who, run_id):
        u = self.roles.require(who, "payments.release")
        with self._work():
            text = self.pay.file(run_id)
            self.audit.record(who, "payments.file", run_id, {"sha256": hashlib.sha256(text.encode()).hexdigest()}, role=u["role"])
            return text

    def post(self, who, doc_id):
        """Post an approved bill now (when auto-post is off, or after a fix). The job key makes it once only."""
        u = self.roles.require(who, "document.post")
        with self._work():
            item = self.queue.items[doc_id]
            if item.status != "approved":
                raise Denied(f"{doc_id} is {item.status.replace('_', ' ')}; only approved bills can be posted.")
            job = self._enqueue_post(item, who)
            self.audit.record(who, "document.post_requested", doc_id, {"job": job["id"], "duplicate": job["duplicate"]}, role=u["role"])
        return job

    def file_other(self, who, doc_id, decision, note=""):
        u = self.roles.require(who, "document.approve")
        with self._work():
            o = self.other[doc_id]
            if decision not in ("filed", "rejected"):
                raise Denied("Decide filed or rejected.")
            if o["status"] == "rejected":
                raise Denied(f"{doc_id} was rejected.")
            if decision == "filed" and any(c["level"] == "error" for c in o["checks"]):
                raise Denied("Fix or reject it: an error check is still open.")
            o["status"] = decision
            self._save_other(doc_id)
            self.audit.record(who, f"document.{decision}", doc_id, {"note": str(note)[:500]}, role=u["role"])
            return o

    def run_intake(self, who="system"):
        if who != "system":
            self.roles.require(who, "intake.run")
        for src in ("gmail", "drive", "upload"):
            self.jobs.enqueue("intake.poll", {"source": src})
        return self.jobs.run_due()

    # ---------- what the service learns ----------
    def _vendor(self, item):
        f = item.ex["fields"]
        return checks.match_vendor(f["vendor_name"]["value"], f["tax_id"]["value"], self.m)["id"]

    def _watch(self, item):
        """Spend watch: a bill far above the vendor's usual amount is not posted automatically; a manager looks first."""
        sig = self.spend.look(self._vendor(item), abs(checks.amount_usd(item.ex, self.m)) if item.ex["fields"]["total"]["value"] is not None else None)
        if sig is None:
            self.signals.pop(item.id, None)
            return
        self.signals[item.id] = sig
        if sig["unusual"] and item.status == "approved" and item.approved_by == "auto":
            usd = abs(checks.amount_usd(item.ex, self.m))
            tiers = sorted((u["limit_cents"], k) for k, u in self.m["users"].items() if u["limit_cents"] > 0)
            item.status, item.approved_by = "needs_approval", None
            item.approver = next((k for lim, k in tiers if usd <= lim), tiers[-1][1])
            item.record("system", "held for a second look", sig["why"])
            self.audit.record("system", "spend.unusual", item.id, {"ratio": sig["ratio"], "usual": sig["usual"]})
            self.jobs.enqueue("notify", {"id": item.id, "why": "unusual_amount"}, key=f"notify:{item.id}:unusual")

    def _line_gl(self, doc_id, index):
        item = self.queue.items[doc_id]
        if not isinstance(index, int) or not 0 <= index < len(item.ex["lines"]):
            raise Denied("No such line.")
        _, _, vendor, po = _parts(item, self.m)
        return gl_for(item.ex["lines"][index], vendor, po)

    def gl_suggestions(self, doc_ids=None):
        """GL accounts reviewers would most likely pick, for lines on documents still open."""
        out = []
        for item in self.queue.items.values():
            if (doc_ids and item.id not in doc_ids) or item.status not in ("exception", "needs_approval"):
                continue
            _, vid, vendor, po = _parts(item, self.m)
            for i, line in enumerate(item.ex["lines"]):
                sug = self.gl.suggest(vid, line["description"], gl_for(line, vendor, po))
                if sug:
                    out.append({"doc": item.id, "index": i, "description": line["description"], **sug,
                                "from_name": self.m["gl"].get(sug["from"]), "to_name": self.m["gl"][sug["gl"]]})
        return out

    def apply_gl(self, who, doc_ids=None, preview=True):
        """Bulk-apply GL suggestions. preview=True changes nothing; applying makes one batch that can be undone."""
        u = self.roles.require(who, "document.correct")
        with self._work():
            changes = self.gl_suggestions(doc_ids)
            if preview or not changes:
                return {"preview": True, "changes": changes}
            done = []
            for c in changes:
                self.act(who, "correct_line", c["doc"], c["index"], {"gl": c["gl"]}, learn=False)
                done.append({k: c[k] for k in ("doc", "index", "from", "gl", "description")})
            batch = f"gl-{len(self.s.list('gl_batches')) + 1}"
            self.s.put("gl_batches", batch, {"id": batch, "by": who, "changes": done}, status="applied")
            self.audit.record(who, "gl.applied", batch, {"changes": len(done)}, role=u["role"])
            return {"preview": False, "batch": batch, "changes": done}

    def undo_gl(self, who, batch):
        """Put every line in a batch back. The undo counts as a reviewer's correction, so the memory learns from it."""
        u = self.roles.require(who, "document.correct")
        with self._work():
            b = self.s.get("gl_batches", batch)
            if not b or b["_status"] != "applied":
                raise Denied("Nothing to undo in that batch.")
            back = [c for c in b["changes"] if self.queue.items[c["doc"]].status in ("exception", "needs_approval")
                    and self.queue.items[c["doc"]].ex["lines"][c["index"]].get("gl") == c["gl"]]  # not over someone's later choice
            for c in back:
                self.act(who, "correct_line", c["doc"], c["index"], {"gl": c["from"]})
            self.s.put("gl_batches", batch, {k: v for k, v in b.items() if not k.startswith("_")}, status="undone")
            self.audit.record(who, "gl.undone", batch, {"lines": len(back)}, role=u["role"])
            return {"batch": batch, "undone": len(back)}

    def digest(self, who="system"):
        if who != "system":
            self.roles.require(who, "digest.read")
        with self._work():
            return smart.digest(self, self.today)

    # ---------- finding and exporting ----------
    def _filter(self, status=None, type=None, vendor=None, q=None):
        rows = self.s.list("documents", status, limit=100000)
        if type:
            rows = [r for r in rows if r.get("type") == type]
        if vendor:
            rows = [r for r in rows if vendor.lower() in (r.get("vendor") or "").lower()]
        if q:
            needle = q.lower().strip()
            rows = [r for r in rows if any(needle in str(r.get(k) or "").lower() for k in ("id", "vendor", "number", "title", "total"))]
        return rows

    def find(self, status=None, type=None, vendor=None, q=None, limit=50, offset=0):
        """Paged list for the API: filter by status, type and vendor, search across id, vendor, number and title."""
        rows = self._filter(status, type, vendor, q)
        limit = max(1, min(int(limit), 200))
        page = [{k: v for k, v in r.items() if k not in ("state", "log")} for r in rows[offset:offset + limit]]
        return {"total": len(rows), "offset": offset, "limit": limit, "next_offset": offset + limit if offset + limit < len(rows) else None, "items": page}

    def export_csv(self, what, **filters):
        buf = io.StringIO()
        w = csv.writer(buf)
        if what == "documents":
            w.writerow(["id", "type", "status", "vendor", "number", "total", "currency", "due", "approver", "posted_ref", "open_checks"])
            for r in self._filter(**filters):
                total = r.get("total")
                w.writerow([r["id"], r.get("type"), r.get("_status"), cell(r.get("vendor") or r.get("title")), cell(r.get("number")),
                            f"{total / 100:.2f}" if isinstance(total, int) else "", cell(r.get("currency")), r.get("due"), r.get("approver"), r.get("posted_ref"), " ".join(r.get("checks") or [])])
        elif what == "audit":
            w.writerow(["seq", "at_utc", "actor", "role", "action", "target", "detail", "hash"])
            for e in reversed(self.audit.entries(limit=100000)):
                at = datetime.fromtimestamp(e["at"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
                w.writerow([e["seq"], at, e["actor"], e["role"] or "", e["action"], cell(e["target"]), json.dumps(e["detail"], sort_keys=True), e["hash"]])
        else:
            raise KeyError(what)
        return buf.getvalue()

    # ---------- machine access ----------
    def create_key(self, who, user_id, label):
        u = self.roles.require(who, "settings.edit")
        if not (label or "").strip():
            raise Denied("Name the key after what uses it, so it can be revoked later.")
        with self.s.tx():
            k = self.keys.create(user_id, label.strip()[:80], who)
            self.audit.record(who, "apikey.created", f"key:{k['id']}", {"acts_as": user_id, "label": label.strip()[:80]}, role=u["role"])
        return k

    def revoke_key(self, who, key_id):
        u = self.roles.require(who, "settings.edit")
        with self.s.tx():
            if not self.keys.revoke(key_id):
                raise KeyError(key_id)
            self.audit.record(who, "apikey.revoked", f"key:{key_id}", role=u["role"])

    def push(self, source, timestamp, signature, body, event_id):
        """A push notification from Gmail or Drive: verified, once per event, then an intake poll for that source."""
        if source not in ("gmail", "drive"):
            raise KeyError(source)
        outcome, reason = self.webhooks.check(source, timestamp, signature, body, event_id)
        if outcome == "accepted":
            job = self.jobs.enqueue("intake.poll", {"source": source}, key=f"push:{source}:{event_id}")
            return {"outcome": outcome, "job": job["id"]}
        if outcome == "rejected":
            log.warning("webhook rejected", extra={"ctx": {"source": source, "why": reason}})
        return {"outcome": outcome, "reason": reason}

    def update_setting(self, who, key, value):
        u = self.roles.require(who, "settings.edit")
        if key not in DEFAULT_SETTINGS:
            raise Denied(f"No setting called {key}.")
        ok = {"ledger": lambda v: v in ("quickbooks", "xero"), "auto_post": lambda v: isinstance(v, bool),
              "notify_channel": lambda v: isinstance(v, str) and re.fullmatch(r"#[a-z0-9_-]{1,79}", v) is not None,
              "retention_days": lambda v: type(v) is int and 365 <= v <= 36500, "rate_limit_per_minute": lambda v: type(v) is int and 10 <= v <= 10000,
              "intake_sources": lambda v: isinstance(v, list) and len(v) <= 20 and all(isinstance(x, str) and re.match(r"(email|drive):.{1,200}$", x) for x in v)}
        want = {"ledger": "Pick quickbooks or xero.", "auto_post": "Send true or false.", "notify_channel": "Send a channel name such as #ap-approvals.",
                "retention_days": "Pick between 365 and 36,500 days.", "rate_limit_per_minute": "Pick a whole number between 10 and 10,000.",
                "intake_sources": "Send a list of email: and drive: sources."}
        if not ok[key](value):
            raise Denied(want[key])
        with self.s.tx():
            old = self.s.setting(key)
            self.s.set_setting(key, value)
            self.audit.record(who, "settings.changed", key, {"from": old, "to": value}, role=u["role"])
        if key == "rate_limit_per_minute":
            self.limits.per_minute = value

    def integrations(self):
        out = []
        env = {"gmail": ["GMAIL_CLIENT_ID", "GMAIL_REFRESH_TOKEN"], "drive": ["GOOGLE_SERVICE_ACCOUNT_JSON"], "upload": [], "quickbooks": ["QBO_CLIENT_ID", "QBO_REALM_ID", "QBO_REFRESH_TOKEN"],
               "xero": ["XERO_CLIENT_ID", "XERO_TENANT_ID", "XERO_REFRESH_TOKEN"], "slack": ["SLACK_BOT_TOKEN"], "claude": ["ANTHROPIC_API_KEY"]}
        for k, a in self.adapters.items():
            out.append(dict(a.status(), key=k, needs=env[k]))
        return out

    def types(self):
        return {t: {**spec, "fields": doctypes.fields_of(t)} for t, spec in doctypes.TYPES.items()}

    def settings(self):
        return {k: self.s.setting(k) for k in DEFAULT_SETTINGS}

    def snapshot(self):
        """Everything the admin view shows."""
        return {"jobs": self.jobs.list(limit=400), "job_counts": self.jobs.counts(), "audit": self.audit.entries(limit=400), "audit_ok": self.audit.verify(),
                "integrations": self.integrations(), "roles": self.roles.matrix(), "users": self.roles.users,
                "settings": self.settings(), "documents": self.s.counts("documents"),
                "keys": self.keys.list(), "webhooks": self.webhooks.recent(), "auth_mode": "dev" if self.allow_user_header else "keys",
                "schema_version": self.s.schema_version(), "signals": self.signals, "gl_suggestions": self.gl_suggestions(),
                "gl_batches": self.s.list("gl_batches"), "gl_rules": self.gl.rules(limit=400),
                "spend": {v: {"usual": int(__import__("statistics").median(a[-12:])), "low": min(a[-12:]), "high": max(a[-12:]), "bills": len(a[-12:])}
                          for v, a in self.spend.amounts.items() if len(a) >= 4},
                "digest": self.s.get("digests", self.today.isoformat()),
                "types": self.types(),
                "other": [{"id": k, "title": o["doc"]["title"], "source": o["doc"]["source"], "sender": o["doc"]["sender"], "received_at": o["doc"]["received_at"],
                           "text": o["doc"]["text"], "fields": o["doc"]["fields"], "type": o["type"], "scores": o["classified"]["scores"],
                           "checks": o["checks"], "status": o["status"], "route": o["route"], "want": o["doc"]["want"]} for k, o in self.other.items()]}


def demo_run(path=":memory:"):
    """A morning in the life of the service, used by the offline demo, the tests and the live page:
    two intake polls, a QuickBooks outage that retries and recovers, people's decisions, a webhook
    sent twice, a bad posting that is parked as dead, and a settings change."""
    from .platform import logs
    logs.setup()
    clock = [1763625600.0]  # 2026-11-20 08:00 UTC
    svc = Service(Store(path, clock=lambda: clock[0]))
    tick = lambda s: clock.__setitem__(0, clock[0] + s)  # noqa: E731
    svc.adapters["quickbooks"].fail_next(2, ConnectionError("QuickBooks 503: service unavailable"))
    svc.run_intake("maya")
    for _ in range(4):
        tick(130)
        svc.jobs.run_due()
    # people's work
    steps = [("tom", "approve", "D-1008"), ("tom", "approve", "D-1009"), ("dana", "approve", "D-1010"),
             ("tom", "override", "D-1025", "tax_rate", "Vendor confirmed the new county rate by email", None), ("dana", "approve", "D-1025")]
    for st in steps:
        try:
            svc.act(*st[:3], *st[3:])
        except (Denied, Forbidden, KeyError) as e:
            log.info("demo step refused", extra={"ctx": {"step": st[:3], "why": str(e)}})
        tick(40)
    try:
        svc.act("maya", "approve", "D-1011")
    except Forbidden as e:
        svc.audit.record("maya", "denied", "D-1011", {"why": str(e)}, role="AP clerk")
    # a duplicate webhook for the same document does nothing
    svc.jobs.enqueue("document.process", {"id": "D-1001", "source": "gmail"}, key="process:D-1001")
    # a posting the ledger refuses for good
    svc.jobs.enqueue("ledger.post", {"id": "D-1013", "by": "system"}, key="post:D-1013")
    svc.file_other("dana", "C-203", "filed", "Lease addendum, both signed")
    # machine access: keys for two integrations, one old key revoked
    svc.create_key("dana", "tom", "QuickBooks payment sync")
    svc.create_key("dana", "ivy", "Year-end audit export")
    old = svc.create_key("dana", "maya", "Old Zapier zap")
    svc.revoke_key("dana", old["id"])
    # Gmail push notifications: one real, the same one again, and a forged one
    from .platform.access import sign
    body = b'{"id": "gmail-hist-88120", "historyId": 88120}'
    for sig in (sign(svc.webhooks.secret, clock[0], body), sign(svc.webhooks.secret, clock[0], body), "f" * 64):
        svc.push("gmail", clock[0], sig, body, "gmail-hist-88120")
    tick(60)
    # the clerk previews the learned GL coding, applies it, and the batch stays undoable
    svc.apply_gl("maya", preview=True)
    svc.apply_gl("maya", preview=False)
    svc.update_setting("dana", "notify_channel", "#finance-approvals")
    for _ in range(3):
        tick(200)
        svc.jobs.run_due()
    svc.schedule_digest()
    svc.jobs.run_due()
    return svc
