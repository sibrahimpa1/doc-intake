"""The HTTP API over service.Service.

    uvicorn docintake.api:service --port 8000

Callers send an API key. For local work DOCINTAKE_AUTH=dev also accepts an X-User header, which stands in
for your identity provider; it is off unless you ask for it."""
from __future__ import annotations

import json
import os
from datetime import date
from typing import Dict, List, Optional

from .workflow import Denied

try:
    from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request, UploadFile
    from fastapi.responses import Response
except ImportError:  # pragma: no cover
    FastAPI = None

MAX_BODY = 256 * 1024
MAX_UPLOAD = 11 * 1024 * 1024
HEADERS = {b"x-content-type-options": b"nosniff", b"x-frame-options": b"DENY", b"referrer-policy": b"no-referrer", b"cache-control": b"no-store",
           b"content-security-policy": b"default-src 'none'; frame-ancestors 'none'"}


def view(item, full=False) -> dict:
    f = item.ex["fields"]
    out = {"id": item.id, "status": item.status, "approver": item.approver, "vendor": f["vendor_name"]["value"], "number": f["invoice_number"]["value"],
           "total": f["total"]["value"], "currency": f["currency"]["value"], "open": [c["id"] for c in item.checks if c["level"] != "info" and c["id"] not in item.overrides], "posted_ref": item.posted_ref}
    if full:
        out.update({"fields": f, "lines": item.ex["lines"], "checks": item.checks, "overrides": item.overrides, "log": item.log, "log_intact": item.log_intact()})
    return out


class Guard:
    """Outermost layer: caps the request body while it streams in, and puts the security headers on every answer."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = MAX_UPLOAD if scope["path"] == "/api/documents" else MAX_BODY
        chunks, size, more = [], 0, scope["method"] not in ("GET", "HEAD", "OPTIONS")
        while more:
            m = await receive()
            if m["type"] == "http.disconnect":
                return None
            size += len(m.get("body", b""))
            if size > limit:
                await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json"), *HEADERS.items()]})
                return await send({"type": "http.response.body", "body": b'{"detail":"The request is too large."}'})
            chunks.append(m.get("body", b""))
            more = m.get("more_body", False)
        body, sent = b"".join(chunks), False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        async def out(m):
            if m["type"] == "http.response.start":
                have = {k.lower() for k, _ in m["headers"]}
                m["headers"] = [*m["headers"], *((k, v) for k, v in HEADERS.items() if k not in have)]
            await send(m)

        try:
            return await self.app(scope, replay, out)
        except UnicodeEncodeError:  # half a character, such as a lone \\ud800: it can't be stored or sent back
            code, text = 422, b'{"detail":"The text has a broken character."}'
        except OverflowError:  # an id too large to be one of ours
            code, text = 404, b'{"detail":"Not found."}'
        await out({"type": "http.response.start", "status": code, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": text})


def service_app(svc=None):
    """Every route checks who is calling, then the role, then the rule in workflow.py."""
    from .extract import BadDocument
    from .platform.access import RateLimit
    from .platform.auth import Forbidden
    from .platform.logs import RECENT
    from .platform.store import Conflict
    from .service import Service

    svc = svc or Service()
    app = FastAPI(title="Docket", version="3.0", docs_url=None, redoc_url=None, openapi_url="/api/openapi.json" if svc.allow_user_header else None)
    app.add_middleware(Guard)
    strangers = RateLimit(svc.s.clock, 30)  # per address, for requests that don't prove who they are

    def guard(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except Conflict as e:
            raise HTTPException(409, str(e))
        except Forbidden as e:
            raise HTTPException(403, str(e))
        except Denied as e:
            raise HTTPException(409, str(e))
        except BadDocument as e:
            raise HTTPException(422, str(e))
        except KeyError:
            raise HTTPException(404, "Not found.")

    def need(user, perm):
        guard(svc.roles.require, user, perm)

    def slow_down(wait):
        if wait:
            raise HTTPException(429, f"Too many requests; try again in {wait} s.", headers={"Retry-After": str(max(1, int(wait + 0.999)))})

    def address(request):
        return request.client.host if request.client else "?"

    def identity(request: Request, x_api_key: str = Header(None), x_user: str = Header(None)):
        """Who is calling: an API key or, in development, the X-User header that stands in for SSO."""
        who = svc.keys.verify(x_api_key) if x_api_key else (x_user if svc.allow_user_header and x_user in svc.roles.users else None)
        if not who:
            slow_down(strangers.take(address(request)))
            raise HTTPException(401, "Send a valid X-API-Key." if x_api_key or not svc.allow_user_header else "Send X-API-Key or a known X-User.")
        slow_down(svc.limits.take(who))
        return who

    # ---------- is it up ----------
    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/ready")
    def ready():
        """Up and able to write: the database answers and its schema is current."""
        from .platform.store import SCHEMA_VERSION
        try:
            with svc.s.tx():
                ok = svc.s.schema_version() == SCHEMA_VERSION
        except Exception:  # noqa: BLE001 - any database error means not ready
            ok = False
        if not ok:
            raise HTTPException(503, "The database isn't ready.")
        return {"ok": True}

    # ---------- documents ----------
    @app.get("/api/types")
    def types(x_user: str = Depends(identity)):
        need(x_user, "document.read")
        return svc.types()

    @app.get("/api/documents")
    def documents(status: str = None, type: str = None, vendor: str = None, q: str = None, limit: int = 50, offset: int = 0, x_user: str = Depends(identity)):
        need(x_user, "document.read")
        return svc.find(status, type, vendor, q, limit, max(0, offset))

    @app.post("/api/documents", status_code=202)
    def upload(file: UploadFile, x_user: str = Depends(identity)):
        """A PDF. It is read by a job; poll the document or run the jobs to see the result."""
        return guard(svc.upload, x_user, file.filename or "upload.pdf", file.file.read())

    @app.get("/api/export/{what}.csv")
    def export(what: str, status: str = None, type: str = None, x_user: str = Depends(identity)):
        if what not in ("documents", "audit"):
            raise HTTPException(404, "Not found.")
        need(x_user, "audit.read" if what == "audit" else "document.read")
        filters = {k: v for k, v in (("status", status), ("type", type)) if v}
        body = guard(svc.export_csv, what, **filters)
        svc.audit.record(x_user, "export", what, filters)
        return Response(body, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="docket-{what}.csv"'})

    @app.get("/api/documents/{doc_id}")
    def document(doc_id: str, x_user: str = Depends(identity)):
        need(x_user, "document.read")
        d = svc.s.get("documents", doc_id)
        if not d:
            raise HTTPException(404, "No such document.")
        return d

    @app.post("/api/documents/{doc_id}/{action}")
    def document_action(doc_id: str, action: str, body: dict = Body({}), x_user: str = Depends(identity), if_match: int = Header(None)):
        if action == "post":
            return guard(svc.post, x_user, doc_id)
        if action == "correct_line":
            index, changes = body.get("index"), body.get("changes")
            if type(index) is not int or not isinstance(changes, dict):
                raise HTTPException(422, "Send index (a whole number) and changes (an object).")
            return view(guard(svc.act, x_user, "correct_line", doc_id, index, changes, expect_version=if_match), True)
        if action == "verify":
            return guard(svc.bank_case, x_user, "verify", doc_id)
        if action in ("filed", "rejected"):
            o = guard(svc.file_other, x_user, doc_id, action, body.get("note", ""))
            return {"id": doc_id, "status": o["status"]}
        args = {"correct": ("field", "value"), "override": ("check", "reason", "callback_ref"), "reject": ("reason",), "hold": ("reason",),
                "approve": (), "release": (), "short": (), "wait": (), "undo": ()}.get(action)
        if args is None:
            raise HTTPException(404, "No such action.")
        values = [body.get(a) for a in args]
        if any(v is not None and (not isinstance(v, (str, int)) or len(str(v)) > 1000) for v in values):
            raise HTTPException(422, f"Send {', '.join(args)} as text of at most 1,000 characters.")
        if action != "correct":
            values = [None if v is None else str(v) for v in values]
        return view(guard(svc.act, x_user, action, doc_id, *values, expect_version=if_match), True)

    @app.get("/api/documents/{doc_id}/fixes")
    def fixes(doc_id: str, x_user: str = Depends(identity)):
        """Each open problem with the actions that solve it."""
        return guard(svc.ways_out, x_user, doc_id)

    @app.get("/api/documents/{doc_id}/statement")
    def statement(doc_id: str, x_user: str = Depends(identity)):
        """A vendor's statement against our books: each line, the reasons the balances differ, and a message to the vendor."""
        return guard(svc.statement, x_user, doc_id)

    @app.post("/api/approvals")
    def approvals(ids: List[str] = Body(..., embed=True, max_length=200), x_user: str = Depends(identity)):
        return guard(svc.approve_many, x_user, ids)

    # ---------- deliveries, bank changes, payments ----------
    @app.post("/api/orders/{po_id}/deliveries")
    def delivery(po_id: str, sku: str = Body(..., max_length=40), qty: int = Body(...), ref: str = Body(..., max_length=80), x_user: str = Depends(identity)):
        return guard(svc.receive, x_user, po_id, sku, qty, ref)

    @app.get("/api/bank-cases")
    def bank_cases(x_user: str = Depends(identity)):
        return guard(svc.cases, x_user)

    @app.post("/api/bank-cases/{case_id}/call")
    def bank_call(case_id: str, outcome: str = Body(...), spoke_to: str = Body("", max_length=120), ref: str = Body("", max_length=80), x_user: str = Depends(identity)):
        return guard(svc.bank_case, x_user, "call", case_id, outcome, spoke_to, ref)

    @app.post("/api/bank-cases/{case_id}/decide")
    def bank_decide(case_id: str, agree: bool = Body(...), reason: str = Body("", max_length=500), x_user: str = Depends(identity)):
        return guard(svc.bank_case, x_user, "decide", case_id, agree, reason)

    @app.post("/api/payments/plan")
    def payment_plan(buffer: Optional[int] = Body(None, ge=0, le=10**12), pins: Dict[str, str] = Body({}, max_length=500), discounts: bool = Body(True), x_user: str = Depends(identity)):
        """A plan to look at. Nothing is saved, so any reserve and any pinned dates can be tried."""
        return guard(svc.payment_plan, x_user, buffer, pins, discounts)

    @app.get("/api/payments/runs")
    def payment_runs(x_user: str = Depends(identity)):
        return guard(svc.payment_runs, x_user)

    @app.post("/api/payments/runs")
    def prepare_run(date: str = Body(..., max_length=10), bills: List[str] = Body(..., max_length=500), x_user: str = Depends(identity)):
        return guard(svc.payment_run, x_user, "prepare", date, bills)

    @app.get("/api/payments/runs/{run_id}/file")
    def run_file(run_id: str, x_user: str = Depends(identity)):
        return Response(guard(svc.payment_file, x_user, run_id), media_type="text/plain", headers={"Content-Disposition": 'attachment; filename="payment-run.ach"'})

    @app.post("/api/payments/runs/{run_id}/{step}")
    def run_step(run_id: str, step: str, body: dict = Body({}), x_user: str = Depends(identity)):
        if step not in ("release", "cancel", "confirm"):
            raise HTTPException(404, "release, cancel or confirm")
        return guard(svc.payment_run, x_user, step, run_id, *([str(body.get("ref") or "")[:80]] if step == "confirm" else []))

    # ---------- jobs, audit, settings ----------
    @app.post("/api/intake/run")
    def intake(x_user: str = Depends(identity)):
        return guard(svc.run_intake, x_user)

    @app.get("/api/jobs")
    def jobs(status: str = None, x_user: str = Depends(identity)):
        need(x_user, "audit.read")
        return {"counts": svc.jobs.counts(), "jobs": svc.jobs.list(status)}

    @app.post("/api/jobs/run")
    def run_jobs(x_user: str = Depends(identity)):
        need(x_user, "jobs.manage")
        return svc.jobs.run_due()

    @app.post("/api/jobs/{job_id}/{what}")
    def job_action(job_id: int, what: str, x_user: str = Depends(identity)):
        need(x_user, "jobs.manage")
        if what not in ("retry", "drop"):
            raise HTTPException(404, "retry or drop")
        guard(getattr(svc.jobs, what), job_id, x_user)
        return svc.jobs.get(job_id)

    @app.get("/api/audit")
    def audit(target: str = None, x_user: str = Depends(identity)):
        need(x_user, "audit.read")
        return {"verify": svc.audit.verify(), "head": svc.audit.head(), "entries": svc.audit.entries(target)}

    @app.get("/api/settings")
    def settings(x_user: str = Depends(identity)):
        need(x_user, "document.read")
        return svc.settings()

    @app.put("/api/settings/{key}")
    def set_setting(key: str, value=Body(..., embed=True), x_user: str = Depends(identity)):
        guard(svc.update_setting, x_user, key, value)
        return {key: svc.s.setting(key)}

    @app.get("/api/integrations")
    def integrations(x_user: str = Depends(identity)):
        need(x_user, "audit.read")
        return svc.integrations()

    @app.get("/api/gl/suggestions")
    def gl_suggestions(x_user: str = Depends(identity)):
        need(x_user, "document.read")
        with svc._work():  # the worker may have moved documents since
            return svc.gl_suggestions()

    @app.post("/api/gl/apply")
    def gl_apply(doc_ids: list = Body(None), preview: bool = Body(True), x_user: str = Depends(identity)):
        return guard(svc.apply_gl, x_user, doc_ids, preview)

    @app.post("/api/gl/undo/{batch}")
    def gl_undo(batch: str, x_user: str = Depends(identity)):
        return guard(svc.undo_gl, x_user, batch)

    @app.get("/api/digest")
    def digest(x_user: str = Depends(identity)):
        return guard(svc.digest, x_user)

    # ---------- machine access ----------
    @app.get("/api/keys")
    def keys(x_user: str = Depends(identity)):
        need(x_user, "settings.edit")
        return svc.keys.list()

    @app.post("/api/keys")
    def new_key(user: str = Body(...), label: str = Body(...), x_user: str = Depends(identity)):
        return guard(svc.create_key, x_user, user, label)

    @app.delete("/api/keys/{key_id}")
    def revoke_key(key_id: int, x_user: str = Depends(identity)):
        guard(svc.revoke_key, x_user, key_id)
        return {"revoked": key_id}

    @app.post("/api/webhooks/{source}")
    async def webhook(source: str, request: Request, x_docket_timestamp: str = Header(None), x_docket_signature: str = Header(None)):
        slow_down(strangers.take(f"webhook:{address(request)}"))
        body = await request.body()
        try:
            event = json.loads(body or b"{}")
        except ValueError:
            event = None
        r = guard(svc.push, source, x_docket_timestamp, x_docket_signature, body, event.get("id") if isinstance(event, dict) else None)
        if r["outcome"] == "rejected":
            raise HTTPException(401, r["reason"])
        return r

    @app.get("/api/webhooks")
    def webhook_log(x_user: str = Depends(identity)):
        need(x_user, "audit.read")
        return svc.webhooks.recent()

    @app.get("/api/logs")
    def logs(x_user: str = Depends(identity)):
        need(x_user, "jobs.manage")
        return list(RECENT)[-200:]

    app.state.service = svc
    return app


def open_service():
    """The service as the environment describes it. Header sign-in must be asked for by name."""
    from .platform.store import Store
    from .service import Service

    extractor = today = None
    if os.environ.get("PRODUCT_LIVE") == "1" and os.environ.get("ANTHROPIC_API_KEY"):
        from .extract import ClaudeExtractor
        extractor, today = ClaudeExtractor(), date.today
    return Service(Store(os.environ.get("DOCINTAKE_DB", "var/docintake.db")), today=today, extractor=extractor, auth=os.environ.get("DOCINTAKE_AUTH", "keys"))


def _service():
    import sys

    from .platform import logs

    logs.setup(stream=sys.stdout)
    return service_app(open_service())


def __getattr__(name):
    """`uvicorn docintake.api:service` builds the service. Importing this module (as the worker does) doesn't."""
    if name == "service":
        globals()["service"] = _service()
        return globals()["service"]
    raise AttributeError(name)
