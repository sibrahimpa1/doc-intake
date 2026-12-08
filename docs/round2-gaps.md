# Round 2 audit: gaps against the serious-system bar (2026-12-08)

What already holds: the AP rules and the document-type registry are decided in code and tested; the review desk, roles,
separation of duties, idempotent posting, retries with backoff, dead jobs, the hash-chained audit log (with a tamper drill),
adapters with mocks, structured logs, Docker and CI with an offline demo.

## Gaps found

| Area | Gap | Why it matters |
|---|---|---|
| State | The review queue lives in memory; the database holds a summary only. A restart loses every correction, override and approval, and a `ledger.post` job after a restart fails. | A client's service restarts on every deploy. |
| API | No endpoint to post an approved bill or correct a line in the service API; `post` only happens through auto-post. No optimistic locking on actions. | With auto-post off nothing can be posted; two reviewers can overwrite each other. |
| Auth | Only an `X-User` header (stand-in for SSO). No API keys for machine clients, no way to revoke access. Role checks are in the API, which is right. | Integrations (Zapier, the client's ERP) need keys, not a person's name. |
| Intake | No push intake: Gmail and Drive are polled only. No signed webhook endpoint, no replay protection. | Real Gmail and Drive push notifications are webhooks; unsigned webhooks are a hole. |
| Lists | `/api/documents` has a status filter only: no paging, search, type or vendor filter. No exports. | Hundreds of documents a week; finance asks for CSV. |
| Schema | One `CREATE IF NOT EXISTS` list and a version number that never moves. | Adding a table to a live database needs real, ordered migrations. |
| Limits | No rate limit. | A runaway integration can flood the queue. |
| Worker | Jobs run only when someone calls `POST /api/jobs/run`; there is no worker process and no schedule. | Nothing happens overnight. |
| Smart parts | No memory of vendors' usual amounts; GL coding falls back to one account per vendor and never learns from reviewers; no daily summary. | Clients pay for the system getting better with use and telling them what needs attention. |

Multi-company (tenants) is left out on purpose: an AP team works for one company; separate deployments per company are simpler and safer.

## Tonight's plan

1. Persist the whole review state and rebuild the queue on start; post and line-correction endpoints; version checks on actions.
2. Ordered migrations; API keys (hashed, revocable, per role); rate limits; signed webhook intake with replay protection.
3. Paging, search and filters on documents; CSV exports of documents and the audit log.
4. A worker process with a schedule, in Docker Compose.
5. Smart: unusual-amount detection against each vendor's history (holds auto-posting for a second look); GL coding learned from reviewers' corrections, applied in bulk with a preview; a daily digest to Slack.
6. Live demo: the new parts in the Operations view and on the desk.
