"""python -m docintake demo              run the mailbox through the checks, print the scorecard, build site/
python -m docintake doc D-1018          one document: what was read and what the checks said
python -m docintake extract FILE.pdf    live: read a PDF with Claude and check it (needs ANTHROPIC_API_KEY)
python -m docintake worker [--once]     the background worker: runs due jobs, polls intake, sends the morning digest"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .evals import run_queue, score


def show(item):
    print(f"{item.id}  {item.status}" + (f" → {item.approver}" if item.approver else ""))
    for k, f in item.ex["fields"].items():
        print(f"  {k:<16}{str(f['value']):<36}{f.get('evidence') or ''}")
    for c in item.checks:
        print(f"  [{c['level']}] {c['id']}: {c['detail']}")


def worker(once=False, interval=5.0) -> int:
    """Runs next to the API on the same database. Polls intake every few minutes (push webhooks add polls
    in between), runs whatever jobs are due, and queues the morning digest once a day after digest_hour."""
    import os
    import sys
    import time

    from .platform import logs
    from .platform.store import Store
    from .service import Service

    logs.setup(stream=sys.stdout)
    svc = Service(Store(os.environ.get("DOCINTAKE_DB", "var/docintake.db")))
    poll_every, last_poll = float(os.environ.get("DOCINTAKE_POLL_SECONDS", "300")), 0.0
    while True:
        now = time.time()
        if now - last_poll >= poll_every:
            for src in ("gmail", "drive", "upload"):
                svc.jobs.enqueue("intake.poll", {"source": src})
            last_poll = now
        if time.localtime(now).tm_hour >= int(os.environ.get("DOCINTAKE_DIGEST_HOUR", "8")):
            svc.schedule_digest(time.strftime("%Y-%m-%d", time.localtime(now)))
        ran = svc.jobs.run_due()
        if once:
            print(json.dumps({"ran": len(ran), "jobs": svc.jobs.counts()}))
            return 0
        time.sleep(interval)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="docintake")
    ap.add_argument("cmd", choices=["demo", "doc", "extract", "worker"])
    ap.add_argument("--once", action="store_true", help="worker: one pass, then exit")
    ap.add_argument("--interval", type=float, default=5.0, help="worker: seconds between passes")
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--site", default="site/index.html")
    a = ap.parse_args(argv)
    if a.cmd == "extract":
        from .data import master
        from .extract import ClaudeExtractor, pdf_document
        from .workflow import Queue

        show(Queue(master(), ClaudeExtractor()).ingest({**pdf_document(a.arg), "received_at": "", "truth": {}}))
        return 0
    if a.cmd == "worker":
        return worker(a.once, a.interval)
    q = run_queue()
    if a.cmd == "doc":
        show(q.items[a.arg])
        return 0
    s = score(q)
    print("AP intake demo: recorded extractions, real checks\n")
    for r in s["rows"]:
        print(f"  {r['id']}  {'ok ' if r['ok'] else 'BAD'} {r['got']:<15}{r['title']}  {', '.join(r['found'])}")
    print(f"\n{s['routed_right']} of {s['documents']} routed correctly. Planted problems caught: {s['planted_caught']} of {s['planted']}. "
          f"False alarms on clean bills: {s['false_alarms']}. Wrong model values that could post: {s['wrong_through']}.")
    Path("out").mkdir(exist_ok=True)
    Path("out/score.json").write_text(json.dumps(s, indent=1))
    if a.site:
        from .service import demo_run
        from .site import build
        svc = demo_run()
        print(f"service run: jobs {svc.jobs.counts()}, documents {svc.s.counts('documents')}, audit intact: {svc.audit.verify()['ok']}")
        print("site:", build(q, s, Path(a.site), svc))
    return 0 if s["routed_right"] == s["documents"] and s["wrong_through"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
