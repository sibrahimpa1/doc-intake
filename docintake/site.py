"""Builds the live demo: one self-contained HTML file with inline CSS, JS and the synthetic data."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from .data import ROOT, master

WEB = Path(__file__).parent / "web"
KEEP = ("id", "title", "file", "sha256", "received_at", "source", "sender", "pages")


def build(queue, score: dict, out: Path, svc=None) -> Path:
    docs = [{**{k: i.doc[k] for k in KEEP}, "raw": i.raw} for i in queue.items.values()]
    data = json.dumps({"master": master(), "docs": docs, "score": score, "svc": ops_payload(svc)}, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for mark, name in (("/*__CSS__*/", "style.css"), ("/*__RULES__*/", "rules.js"), ("/*__APP__*/", "app.js"), ("/*__OPS__*/", "ops.js")):
        html = html.replace(mark, (WEB / name).read_text(encoding="utf-8"))
    html = html.replace("/*__DATA__*/null", data)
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
