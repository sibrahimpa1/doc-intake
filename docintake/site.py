"""Builds the live demo: one self-contained HTML file with inline CSS, JS and the synthetic data."""
from __future__ import annotations

import base64
import hashlib
import json
import shutil
from pathlib import Path

from .data import ROOT, master, payables

WEB = Path(__file__).parent / "web"
SCRIPTS = ("rules.js", "engine.js", "icons.js", "app.js", "home.js", "desk.js", "books.js", "statement.js", "admin.js")
KEEP = ("id", "title", "file", "sha256", "received_at", "source", "sender", "pages")


def build(queue, score: dict, out: Path, svc=None) -> Path:
    docs = [{**{k: i.doc[k] for k in KEEP}, "raw": i.raw} for i in queue.items.values()]
    js = "\n".join((WEB / name).read_text(encoding="utf-8") for name in SCRIPTS)
    data = json.dumps({"master": master(), "docs": docs, "payables": payables(), "score": score, "svc": ops_payload(svc)}, ensure_ascii=False, separators=(",", ":"))
    build_id = hashlib.sha256((js + json.dumps([master(), docs, payables()], sort_keys=True)).encode()).hexdigest()[:12]  # a saved session is only good for the same code and data
    data = (data[:-1] + f',"build":"{build_id}"}}').replace("<", "\\u003c")
    # only this script runs, nothing is loaded from elsewhere and nothing is sent anywhere
    csp = f"default-src 'none'; script-src 'sha256-{base64.b64encode(hashlib.sha256(js.encode()).digest()).decode()}'; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'"
    html = (WEB / "index.html").read_text(encoding="utf-8")
    font = "data:font/woff2;base64," + base64.b64encode((WEB / "inter.woff2").read_bytes()).decode()
    css = (WEB / "style.css").read_text(encoding="utf-8").replace("/*__FONT__*/", font)
    for mark, text in (("/*__CSP__*/", csp), ("/*__CSS__*/", css), ("/*__JS__*/", js), ("/*__DATA__*/", data)):
        html = html.replace(mark, text, 1)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    pdfs = out.parent / "pdf"
    pdfs.mkdir(exist_ok=True)
    for f in (ROOT / "samples").glob("*.pdf"):
        shutil.copy2(f, pdfs / f.name)
    return out


def ops_payload(svc=None):
    """The recorded service run the Operations and Contracts views show, plus a tamper drill on a copy of the audit log."""
    import sqlite3

    from .platform.audit import Audit
    from .platform.logs import RECENT
    from .platform.store import Store
    from .service import PERMISSIONS, demo_run

    svc = svc or demo_run()
    snap = svc.snapshot()
    copy = Store()
    svc.s.db.backup(copy.db)
    edited = 5
    copy.x("UPDATE audit SET detail='{\"args\": [\"edited later\"]}' WHERE seq=?", (edited,))
    snap["tamper"] = {"edited": edited, **Audit(copy).verify()}
    snap["perms"] = PERMISSIONS
    snap["logs"] = [r for r in RECENT if r.get("logger") in ("jobs", "docintake")][-60:]
    t0 = snap["jobs"][-1]["created_at"] if snap["jobs"] else 0
    for j in snap["jobs"]:
        j.pop("payload_raw", None)
    for l in snap["logs"]:
        l.pop("ts", None)
    snap.pop("documents", None)
    del sqlite3, t0
    return snap
