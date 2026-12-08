"""The service a team would run: upload, queue, review actions, posting.

    pip install -e ".[live]"
    ANTHROPIC_API_KEY=... DOCINTAKE_LIVE=1 uvicorn docintake.api:app --port 8000

The X-User header stands in for your SSO; put a real identity provider in front before going live.
"""
from __future__ import annotations

import os
import tempfile

from .data import ReplayExtractor, corpus, master
from .ledger import SandboxLedger
from .workflow import Denied, Queue

try:
    from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request, UploadFile
except ImportError:  # pragma: no cover
    FastAPI = None


def view(item, full=False) -> dict:
    f = item.ex["fields"]
    out = {"id": item.id, "status": item.status, "approver": item.approver, "vendor": f["vendor_name"]["value"], "number": f["invoice_number"]["value"],
           "total": f["total"]["value"], "currency": f["currency"]["value"], "open": [c["id"] for c in item.checks if c["level"] != "info" and c["id"] not in item.overrides], "posted_ref": item.posted_ref}
    if full:
        out.update({"fields": f, "lines": item.ex["lines"], "checks": item.checks, "overrides": item.overrides, "log": item.log, "log_intact": item.log_intact()})
    return out


def make_app(queue=None, extractor=None):
    app = FastAPI(title="AP intake")
    q = queue or Queue(master(), extractor or ReplayExtractor(), SandboxLedger())

    def act(fn, *a, **kw):
        try:
            return view(fn(*a, **kw), True)
        except Denied as e:
            raise HTTPException(403, str(e))
        except KeyError:
            raise HTTPException(404, "No such document.")

    @app.get("/queue")
    def queue_list(status: str = None):
        return [view(i) for i in q.items.values() if not status or i.status == status]

    @app.get("/docs/{doc_id}")
    def doc(doc_id: str):
        if doc_id not in q.items:
            raise HTTPException(404, "No such document.")
        return view(q.items[doc_id], True)

    @app.post("/docs/{doc_id}/correct")
    def correct(doc_id: str, field: str = Body(...), value=Body(...), x_user: str = Header(...)):
        return act(q.correct, doc_id, x_user, field, value)

    @app.post("/docs/{doc_id}/override")
    def override(doc_id: str, check: str = Body(...), reason: str = Body(...), callback_ref: str = Body(None), x_user: str = Header(...)):
        return act(q.override, doc_id, x_user, check, reason, callback_ref)

    @app.post("/docs/{doc_id}/approve")
    def approve(doc_id: str, x_user: str = Header(...)):
        return act(q.approve, doc_id, x_user)

    @app.post("/docs/{doc_id}/reject")
    def reject(doc_id: str, reason: str = Body(..., embed=True), x_user: str = Header(...)):
        return act(q.reject, doc_id, x_user, reason)

    @app.post("/docs/{doc_id}/hold")
    def hold(doc_id: str, reason: str = Body("", embed=True), x_user: str = Header(...)):
        return act(q.hold, doc_id, x_user, reason)

    @app.post("/docs/{doc_id}/release")
    def release(doc_id: str, x_user: str = Header(...)):
        return act(q.release, doc_id, x_user)

    @app.post("/docs/{doc_id}/post")
    def post(doc_id: str, x_user: str = Header(...)):
        return act(q.post, doc_id, x_user)

    @app.post("/upload")
    async def upload(file: UploadFile):
        from .extract import pdf_document

        blob = await file.read()
        if not blob.startswith(b"%PDF"):
            raise HTTPException(415, "Send a PDF.")
        with tempfile.NamedTemporaryFile(suffix=".pdf") as t:
            t.write(blob)
            t.flush()
            doc = pdf_document(t.name, source="upload")
        return view(q.ingest({**doc, "received_at": "", "truth": {}}), True)

    app.state.queue = q
    return app


def _live():
    from .extract import ClaudeExtractor

    return make_app(extractor=ClaudeExtractor())


def demo_app():
    q = Queue(master(), ReplayExtractor(), SandboxLedger())
    for d in corpus():
        q.ingest(d)
    return make_app(q)


app = (_live() if os.environ.get("DOCINTAKE_LIVE") == "1" else demo_app()) if FastAPI else None


# ---------- the full service: intake, jobs, audit, integrations, settings ----------

def service_app(svc=None):
    """The production API over service.Service. X-User stands in for SSO (map your IdP's user to a role)."""
    from .platform.auth import Forbidden
    from .platform.logs import RECENT
    from .platform.store import Conflict
    from .service import Service

    svc = svc or Service()
    app = FastAPI(title="Docket document processing", version="2.0")

    def guard(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except Conflict as e:
            raise HTTPException(409, str(e))
        except Forbidden as e:
            raise HTTPException(403, str(e))
        except Denied as e:
            raise HTTPException(409, str(e))
        except KeyError:
            raise HTTPException(404, "Not found.")

    def need(user, perm):
        guard(svc.roles.require, user, perm)

    def identity(x_api_key: str = Header(None), x_user: str = Header(None)):
        """Who is calling: an API key (scripts, integrations) or, in development, the X-User header that stands in for SSO."""
        who = svc.keys.verify(x_api_key) if x_api_key else (x_user if svc.allow_user_header else None)
        if not who:
            raise HTTPException(401, "Send a valid X-API-Key." if x_api_key or not svc.allow_user_header else "Send X-API-Key or X-User.")
        wait = svc.limits.take(who)
        if wait:
            raise HTTPException(429, f"Too many requests; try again in {wait} s.", headers={"Retry-After": str(max(1, int(wait + 0.999)))})
        return who

    @app.get("/api/health")
    def health():
        return {"ok": True, "jobs": svc.jobs.counts(), "audit": svc.audit.verify()}

    @app.get("/api/types")
    def types():
        return svc.snapshot()["types"]

    @app.get("/api/documents")
    def documents(status: str = None, type: str = None, vendor: str = None, q: str = None, limit: int = 50, offset: int = 0, x_user: str = Depends(identity)):
        need(x_user, "document.read")
        return svc.find(status, type, vendor, q, limit, max(0, offset))

    @app.get("/api/export/{what}.csv")
    def export(what: str, status: str = None, type: str = None, x_user: str = Depends(identity)):
        from fastapi.responses import Response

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
            return view(guard(svc.act, x_user, "correct_line", doc_id, int(body.get("index", -1)), body.get("changes") or {}, expect_version=if_match), True)
        if action in ("filed", "rejected") and doc_id in svc.other:
            o = guard(svc.file_other, x_user, doc_id, action, body.get("note", ""))
            return {"id": doc_id, "status": o["status"]}
        args = {"correct": ("field", "value"), "override": ("check", "reason", "callback_ref"), "reject": ("reason",), "hold": ("reason",),
                "approve": (), "release": ()}.get(action)
        if args is None:
            raise HTTPException(404, "No such action.")
        item = guard(svc.act, x_user, action, doc_id, *[body.get(a) for a in args], expect_version=if_match)
        return view(item, True)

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
        getattr(svc.jobs, what)(job_id, x_user)
        return svc.jobs.get(job_id)

    @app.get("/api/audit")
    def audit(target: str = None, x_user: str = Depends(identity)):
        need(x_user, "audit.read")
        return {"verify": svc.audit.verify(), "entries": svc.audit.entries(target)}

    @app.get("/api/settings")
    def settings(x_user: str = Depends(identity)):
        need(x_user, "document.read")
        return svc.snapshot()["settings"]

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
        body = await request.body()
        try:
            event = __import__("json").loads(body or b"{}").get("id")
        except ValueError:
            event = None
        r = guard(svc.push, source, x_docket_timestamp, x_docket_signature, body, event)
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


def _service():
    from .platform import logs
    from .platform.store import Store
    from .service import Service

    logs.setup(stream=__import__("sys").stdout)
    svc = Service(Store(os.environ.get("DOCINTAKE_DB", "var/docintake.db")))
    svc.run_intake()
    return service_app(svc)


service = _service() if FastAPI and os.environ.get("DOCINTAKE_SERVICE") == "1" else None
