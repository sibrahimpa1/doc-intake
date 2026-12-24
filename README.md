# Docket: AI document processing with a review queue and accounting sync

Docket reads the business documents that arrive by email, in Google Drive folders or by upload: invoices, credit notes, statements, receipts, purchase orders, contracts and W-9 tax forms. Code recognises each document's type from the page, a model extracts the fields and quotes where it found each value, and type-specific checks written in code decide what happens next. Clean invoices post to QuickBooks or Xero, contracts go to the register with their renewal deadlines, tax forms to the vendor file, and anything doubtful waits on a review desk with the source page beside the fields. It runs as a service: an API over a SQLite database, background jobs with retries and idempotency keys, roles, a hash-chained audit log and an adapter per integration.

**Live demo: https://sibrahimpa1.github.io/doc-intake/**

The demo runs on a synthetic mailbox with recorded model output, so it needs no API key. Try this: open a [misread total](https://sibrahimpa1.github.io/doc-intake/#doc/D-1035), click the right number on the page, switch to Tom and approve it, then post it from the Ledger.

![The review desk](docs/screenshots/desk.png)

## What it catches

| Area | Checks |
|---|---|
| The model | A value that isn't on the page, doesn't match what's printed, or was read with low confidence |
| Payment fraud | Changed bank details, look-alike vendors, unknown vendors, instructions hidden in a PDF |
| Duplicates | The same file, the same invoice with a retyped number, the same amount within a week |
| Arithmetic and tax | Line totals, subtotal, grand total, sales tax against the vendor's rate |
| Three-way match | Missing, unknown, closed or wrong-vendor POs, price above tolerance, billed more than received |
| Dates and currency | Closed periods, future dates, due before issued, terms that differ, wrong currency |
| Not a bill | Statements, order confirmations and receipts are filed instead of paid |

## Document types

| Type | Recognised by | Checked for | Goes to |
|---|---|---|---|
| Invoice, credit note | the page text and the AP extraction | everything in the table above | QuickBooks or Xero, by approval limit |
| Statement, order confirmation, card receipt | the same | not a bill | filed or expenses |
| Purchase order | "purchase order", "requested by", "ship to" | lines that don't add up, unknown vendor, above the self-approval limit | PO register |
| Contract | "agreement", "term", "governing law", "liability" | unsigned, renewal deadline soon or missed, liability cap below policy, governing law | contract register and renewal calendar |
| W-9 tax form | "Form W-9", "taxpayer identification" | TIN format, a look-alike of a known vendor, TIN that differs from the vendor file, unsigned | vendor file, onboarding for new vendors |

Each type is one entry in `docintake/doctypes.py` with its signals, fields, checks and route. A document with no clear type goes to a person instead of being guessed.

## The service

```
Gmail · Google Drive · upload ──▶ intake.poll ──▶ document.process ──▶ review desk ──▶ ledger.post ──▶ Slack
                                   (job)            (job: extract,        (people)       (job, keyed      (job)
                                                     classify, check)                     by document)
```

- **Jobs.** Every step is a job with an idempotency key, so a webhook that fires twice or a retry never posts a bill twice. Failures retry with exponential backoff; work that can't succeed (posting a statement, say) is parked as dead for a person to retry or drop.
- **Storage.** SQLite with a schema that runs on Postgres; documents keep a version, so two people saving at once get a conflict instead of a silent overwrite.
- **Audit log.** Append-only and hash-chained: editing any past entry breaks the chain from that point, and the admin view shows the check.
- **Roles.** AP clerk, AP manager, Controller and Auditor, enforced on every API call.
- **Integrations.** Gmail, Google Drive, QuickBooks Online, Xero, Slack and Claude each sit behind an adapter. The mocks record calls and can be told to fail. With `PRODUCT_LIVE=1` and an API key, Claude reads the documents.
- **Two processes, one truth.** The API and the worker share the database. Every action re-reads what the other one saved, then writes the document, the audit entry and the follow-up job in one transaction. A job whose worker died is picked up again when its lease ends.
- **Restarts lose nothing.** The whole review state (corrections, overrides, who changed what) is saved with each document and the queue is rebuilt on start. Actions take an `If-Match` version, so two reviewers can't overwrite each other.
- **Access.** People come in through SSO (the `X-User` header stands in for it, and only works with `DOCINTAKE_AUTH=dev`); scripts and integrations use API keys that act as one user, are stored only as a hash and can be revoked. Each caller has a rate limit (429 with `Retry-After`).
- **Push intake.** Gmail and Drive push notifications arrive at `/api/webhooks/{gmail,drive}`, signed with HMAC-SHA256, accepted within five minutes and once per event id.
- **Lists and exports.** Paging, search and filters by status, type and vendor; CSV exports of documents and of the audit log, each export audited.
- **Migrations.** Ordered and versioned, each in one transaction; an older database upgrades on start.
- **Worker.** `python -m docintake worker` runs next to the API on the same database: intake polls, due jobs and the morning digest.
- **Operations view.** Jobs, retries and dead work, what the service learned, the morning digest, API keys and webhooks, integrations, the audit log, the roles matrix, settings and structured JSON logs.

## What it learns

- **Spend watch.** Each vendor's usual bill comes from twelve months of ledger history plus what has been posted since. A bill at least 2.5 times the usual amount and $1,000 above it is not posted automatically, even when every check passes; a manager approves it first. In the demo, an electric bill nearly three times the usual is held this way.
- **GL coding from reviewers.** When a reviewer recodes a line, the words on it are remembered per vendor, and a correction counts double. A suggestion comes from the line's most telling word, only when that word went to one account at least 80% of the time. The clerk previews the batch, applies it and can undo it; the undo is learned too.
- **Morning digest.** Once a day the worker posts a summary to Slack: what waits and for whom, what is due within a week, problems older than three days, unusual amounts, contract renewals and jobs that need a person. Every number is counted from the database.

The demo's Operations page is a recorded run of this service: two intake polls, a QuickBooks outage that recovers on retry, approvals, a webhook sent twice, a refused posting and a settings change.

## How a document moves

```
mailbox or upload
  → model extracts fields, lines and the printed evidence for each
  → checks.py runs every rule
      clean and under the limit ─────────────▶ approved ─▶ posted to the ledger
      clean, above the limit or a credit note ▶ needs approval (by amount)
      any problem ──▶ exception: fix it, override with a reason, hold, or reject
      not a bill ───▶ filed
```

Who can do what is enforced in code:

- Whoever changed a document can't approve it.
- Approvals follow each person's limit; foreign currency is converted first.
- A changed bank account is a case: one person calls the vendor, a second agrees, and the first payment to it waits a few days. A refused account is refused on every later document.
- Whoever records a delivery can't approve the bill that waited for it.
- Duplicates, unknown or blocked vendors and closed POs can't be overridden at all.
- Every action goes into a hash-chained audit log, so an edited history is detectable.

## Paying

- **Partial deliveries.** A bill for more than arrived is paid for what came, with a debit note for the rest, or waits and moves by itself when the delivery is recorded.
- **Payment plan.** Every open bill gets a payment day. Early-payment discounts are taken when they are worth more than the cash costs and the balance stays above the reserve on every day of the forecast.
- **Payment runs.** One person prepares, another releases, and the release checks the accounts again. The result is a NACHA file.

## The desk

- **Source and fields side by side.** Hover or focus a field to see it on the page. Click a field, then click the word on the invoice to fill it in.
- **Re-checks as you type.** The browser runs a port of the Python rules, and a test keeps the two identical on every document.
- **Keyboard first.** `J`/`K` to move, `A` approve, `R` reject, `H` hold, `P` post, `/` search, `?` for help.
- **Roles.** Switch between AP clerk, AP manager and Controller to see what each may do.
- **Also in the app:** ledger with QuickBooks and Xero payloads, retry on outage and CSV export; vendor file; POs and receipts; contracts and tax forms; accuracy; audit trail; editable policy; the Operations view.

| Fixing a misread | Accuracy against hand-set truth |
|---|---|
| ![Misread total](docs/screenshots/misread.png) | ![Accuracy](docs/screenshots/accuracy.png) |
| **A contract, read and checked** | **Operations: jobs, retries, the parked post** |
| ![Contract checks](docs/screenshots/contract.png) | ![Operations](docs/screenshots/operations.png) |
| **What it learned: spend watch and GL coding** | **The morning digest** |
| ![Learning](docs/screenshots/learning.png) | ![Digest](docs/screenshots/digest.png) |

## Run it

```bash
docker compose up                  # the API on :8000 and the worker, sharing a SQLite volume; try GET /api/health
python -m docintake worker --once  # one worker pass: intake, due jobs, the digest

python -m docintake demo           # run the mailbox through the checks, print the scorecard, build site/
python -m docintake doc D-1018     # one document: what was read and what the checks said
pip install pytest fastapi httpx python-multipart pypdf && python -m pytest -q
```

On real PDFs (needs an Anthropic API key):

```bash
pip install -e ".[live]"
export ANTHROPIC_API_KEY=...
python -m docintake extract invoice.pdf
python -m docintake key dana                             # the first API key, printed once
PRODUCT_LIVE=1 uvicorn docintake.api:service --port 8000   # upload with POST /api/documents
```

`.env.example` lists every variable. Gmail, Drive, QuickBooks, Xero and Slack run on mocks that record their calls; `LiveLedger` in `ledger.py` sends a bill to the QuickBooks sandbox but isn't wired into the service.

| Path | Role |
|---|---|
| `docintake/checks.py` | Every rule and the routing decision |
| `docintake/workflow.py` | States, permissions, separation of duties, audit log |
| `docintake/extract.py` | PDF text layer with positions, Claude structured extraction |
| `docintake/ledger.py` | QuickBooks and Xero payloads, idempotent posting with retries |
| `docintake/evals.py` | Scores the pipeline against hand-set truth |
| `docintake/doctypes.py` | Document types: signals, fields, checks and routes for POs, contracts and W-9s |
| `docintake/service.py` | Intake, jobs, storage, audit and integrations wired together |
| `docintake/smart.py` | Spend watch, GL memory and the morning digest |
| `docintake/platform/` | Store with migrations, jobs, audit log, roles, API keys, rate limits, signed webhooks, structured logs, adapters |
| `docintake/api.py` | FastAPI: the review actions and the `/api` service routes |
| `docintake/web/` | The review desk |
| `data/make_corpus.py` | Generates the vendor file, POs and invoices as real PDFs |
| `data/make_history.py` | Twelve months of synthetic ledger history, with reviewers' recodings |

## Design choices

- **The model quotes, code verifies.** Every value comes with the text it was read from. If that text isn't on the page or doesn't parse to the value, the field is flagged, so a hallucinated number can't post.
- **A PDF is untrusted input.** Text addressed to an AI is treated as data and sends the document to a person.
- **Money is integer cents** throughout, so totals never drift.
- **The vendor file is the source of truth for bank details.** An invoice can never change where money goes.
- **Posting is idempotent.** A retry after a timeout can't create a second bill, and a ledger outage leaves the bill ready to post.

## Data

Everything is synthetic: the company, vendors, purchase orders, invoices, people and bank details. Some recorded extractions are wrong on purpose so the checks have something to catch.

## License

MIT
