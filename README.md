# Docket

Accounts payable from the inbox to the bank file. Docket reads invoices, checks them, puts the doubtful ones on a review desk, posts the rest to QuickBooks or Xero, and plans what to pay and when. It also reads contracts, W-9s and purchase orders.

**Live demo: https://sibrahimpa1.github.io/doc-intake/** (made-up company, synthetic documents, sample readings)

![Overview](docs/screenshots/overview.png)

## What it does

**Checks every document.** The model quotes where it read each value; code compares the quote with the page. Then: duplicates (also of bills already in the ledger), look-alike and blocked vendors, changed bank accounts, arithmetic and tax, three-way match, closed periods, currency, bills split to stay under the approval limit, text on the page aimed at an AI. Each problem comes with the fixes that would solve it. A corrected value is offered only after the rules have been run on the result.

![A document beside its fields](docs/screenshots/desk.png)

**Handles bank changes as cases.** An invoice can't change where money goes. One person calls the number in the vendor file, a second person decides, and the first payment to a new account waits a few days. The vendor isn't paid while the case is open, and a refused account stays refused on every later document.

![A bank change](docs/screenshots/bank-change.png)

**Deals with partial deliveries.** Pay for what arrived at the agreed price, with a debit note for the rest, or let the bill wait. It goes back through the checks when the delivery is recorded.

**Plans payments against cash.** Each bill gets a payment day. Early-payment discounts are taken when they are worth more than the money costs and the balance stays above the reserve on every day of the forecast. Move the reserve or pin a bill to another day and the plan changes with it.

![The payment plan](docs/screenshots/payments.png)

**Checks vendor statements.** Every line of a statement is looked up among the open, paid and waiting bills. The gap between the vendor's balance and ours is split into its reasons, to the cent, and the message asking for missing invoices and corrections is ready to copy.

![A statement against our books](docs/screenshots/statement.png)

**Separates duties.** Whoever changed or uploaded a bill, or recorded its delivery, can't approve it. Whoever prepared a payment run can't release it, and whoever worked on a new bank account can't release its first payment. Approval limits apply to both. A released run becomes a NACHA file for the bank.

**Is built for the keyboard.** `J` `K` to move, `1` to `9` for the suggested fixes, `A` approve, `R` reject, `H` hold, `U` undo, `X` to select several. An approval is posted after a few seconds, so undo works.

## Run it

```bash
python -m docintake demo           # run the mailbox through the checks and build site/
python -m docintake doc D-1018     # one document: what was read, what the checks said
docker compose up                  # API on 127.0.0.1:8000 and a worker, on a shared SQLite volume
pip install -e ".[dev]" && python -m pytest -q
```

With real PDFs:

```bash
pip install -e ".[live]" && export ANTHROPIC_API_KEY=...
python -m docintake extract invoice.pdf
python -m docintake key dana                              # the first API key, printed once
PRODUCT_LIVE=1 uvicorn docintake.api:service --port 8000
```

`.env.example` lists the variables. With `DOCINTAKE_AUTH=dev` the API schema is at `/api/openapi.json`.

## How it is built

```
mail, Drive, upload ─▶ read ─▶ check ─┬─ clean, under the limit ──────────────▶ post ─▶ plan ─▶ run ─▶ bank file
                                      ├─ clean, above the limit ─▶ approve ───▶
                                      └─ problem ─▶ fix, accept with a reason, wait, reject
```

| File | Role |
|---|---|
| `docintake/checks.py` | The rules and the routing |
| `docintake/workflow.py` | States, permissions, undo |
| `docintake/matching.py`, `bankcase.py`, `payments.py` | Partial deliveries and fixes, bank changes, the plan and the runs |
| `docintake/statement.py` | A vendor's statement against our books |
| `docintake/service.py`, `api.py`, `platform/` | Storage, jobs, audit log, keys, webhooks, HTTP |
| `docintake/extract.py`, `ledger.py`, `doctypes.py`, `smart.py` | PDF reading, ledger payloads, contracts and forms, learned coding and unusual amounts |
| `docintake/web/` | The app; `rules.js` and `engine.js` are the browser copies of the Python rules |

- **The model reads, code decides.** A value that isn't on the page can't be posted without a person.
- **Two engines, one behaviour.** The browser runs its own copy of the workflow. A test plays the same random working days through both and compares every state, message, payment plan and bank file.
- **One transaction per action.** The document, the audit entry and the follow-up job are saved together, and the API and the worker see each other's changes before they act.
- **Jobs can repeat, bills can't.** Jobs have leases, retries and keys; a bill is posted to the ledger under one key.
- **The discount choice is exact.** Branch and bound over the discounts, compared in a test with trying every combination.
- **Money is integer cents.**

## Limits

- The demo and the tests use sample readings written with the documents, some wrong on purpose, so the Accuracy page tests the checks, not a model. `python -m docintake extract` calls the real API.
- Gmail, Drive, QuickBooks, Xero and Slack are stand-ins that record their calls. `LiveLedger` can send a bill to the QuickBooks sandbox but isn't connected to the service.
- Vendors, orders, open bills and the cash forecast are loaded from `data/`. A real deployment would sync them.
- Sign-in is by API key. The Controller creates the keys, also ones that act as another person, so the two-person rules hold only as far as the Controller does; the audit log shows who made each key. The `X-User` header is for local use and works only with `DOCINTAKE_AUTH=dev`.
- The NACHA file follows the record layout and control totals; no bank has tested it. Foreign vendors are listed as wires to send by hand.
- A statement is matched by invoice number, as a list of open items. One that only carries a balance forward shows the whole gap as lines that don't add up. The message is copied, not sent.
- SQLite, so one machine.
- One PDF is one document; a PDF holding several invoices isn't split.

MIT
