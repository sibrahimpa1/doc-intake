/* Browser copy of workflow.py, matching.py, bankcase.py, payments.py and the payloads of ledger.py. No DOM here.
   tests/test_parity.py plays the same working day through this file and through Python and compares every answer. */
(function (root) {
  const R = typeof module !== "undefined" ? require("./rules.js") : root.Rules;
  const clone = o => JSON.parse(JSON.stringify(o)), OPEN = ["exception", "needs_approval", "on_hold"], MAX_CENTS = 1e12;
  const KEEP = ["ex", "status", "approver", "approved_by", "overrides", "waiting", "checks"];
  class Denied extends Error { }
  const no = msg => { throw new Denied(msg); };
  const lt = (...k) => (a, b) => { for (const f of k) { const x = f(a), y = f(b); if (x < y) return -1; if (x > y) return 1; } return 0; };
  const text = s => String(s ?? "").trim();
  const add = (list, x) => { if (!list.includes(x)) list.push(x); };

  /* ---------- three-way match (matching.py) ---------- */
  function table(ex, master, prior) {
    const id = ex.fields.po_number.value, po = master.pos[id], tol = master.policy.price_tolerance_bps, out = [], here = {};
    if (!po) return out;
    ex.lines.forEach((l, i) => {
      const pl = po.lines.find(x => x.sku === l.sku);
      if (!pl) return;
      const before = R.billedBefore(pl, id, prior) + (here[pl.sku] || 0), over = l.unit_price * 10000 > pl.price * (10000 + tol);
      here[pl.sku] = (here[pl.sku] || 0) + l.qty;
      out.push({ index: i, sku: pl.sku, desc: pl.desc, ordered: pl.qty, received: pl.received, before, billed: l.qty, po_price: pl.price, price: l.unit_price,
        pay_qty: Math.max(0, Math.min(l.qty, pl.received - before)), pay_price: over ? pl.price : l.unit_price });
    });
    return out;
  }
  function shortPay(docId, ex, master, prior) {
    const rows = table(ex, master, prior), f = ex.fields, lines = {};
    if (!rows.length || rows.length !== ex.lines.length) return null;
    let claim = 0;
    for (const r of rows) {
      const cut = ex.lines[r.index].amount - r.pay_qty * r.pay_price;
      if (cut > 0) { lines[r.index] = { qty: r.pay_qty, unit_price: r.pay_price }; claim += cut; }
    }
    const sub = f.subtotal.value || 0, tax = f.tax.value || 0;
    if (!Object.keys(lines).length || sub <= 0) return null;
    claim += Math.floor((claim * tax * 2 + sub) / (sub * 2));
    const payable = (f.total.value || 0) - claim;
    return payable > 0 ? { lines, claim, payable, note: "DN-" + docId.split("-").slice(1).join("-") } : null;
  }
  const missing = (ex, master, prior) => Object.fromEntries(table(ex, master, prior).filter(r => r.billed > r.received - r.before).map(r => [r.sku, r.before + r.billed]));

  /* ---------- bank cases (bankcase.py) ---------- */
  const ASKS = /bank details have changed|new (bank )?account|updated? (bank|payment) details|changed our bank/i;
  const OUTCOMES = { confirmed: "Vendor confirmed the change", denied: "Vendor denied the change", no_answer: "No answer" };
  const routingOk = a => { const d = String(a || "").split("-")[0]; return /^(0[1-9]|1[0-2]|2[1-9]|3[0-2]|6[1-9]|7[0-2]|80)\d{7}$/.test(d) && [...d].reduce((n, c, i) => n + c * [3, 7, 1][i % 3], 0) % 10 === 0; };
  const accountOk = a => /^\d{9}-[0-9A-Za-z-]{4,17}$/.test(String(a || ""));
  const note = (c, who, action, detail) => c.log.push({ seq: c.log.length + 1, who, action, detail: detail || "" });

  /* ---------- the payment plan (payments.py) ---------- */
  const HORIZON = 32, MAX_NODES = 50000;
  const shift = (d, n) => new Date(Date.parse(d + "T00:00:00Z") + n * 864e5).toISOString().slice(0, 10);
  const cut = (c, bps) => Math.floor(c * bps / 10000);
  const carry = (c, days, bps) => Math.floor(c * bps * Math.max(0, days) / (10000 * 365));
  function runDates(policy) {
    const out = [];
    for (let i = 0; i < HORIZON; i++) { const d = shift(policy.today, i); if (policy.pay_weekdays.includes((new Date(d + "T00:00:00Z").getUTCDay() + 6) % 7) && !policy.bank_holidays.includes(d)) out.push(d); }
    return out;
  }
  function plan(bills, cash, policy, buffer, pins, discounts = true) {
    buffer = buffer ?? policy.cash_buffer_cents; pins = pins || {};
    const runs = runDates(policy), today = policy.today, rows = [], free = [], ok = {};
    for (const b of [...bills].sort(lt(b => b.due, b => b.id))) {
      const r = { id: b.id, vendor: b.vendor, cents: b.cents, due: b.due, date: null, pay: b.cents, discount: 0, late: 0, why: "", disc_by: b.disc_by, disc_bps: b.disc_bps };
      rows.push(r);
      if (b.hold) { r.why = "held"; continue; }
      if (b.cents <= 0) { r.why = "credit"; continue; }
      const can = runs.filter(d => !b.not_before || d >= b.not_before), pin = pins[b.id];
      if (pin === "skip" || !can.length) { r.why = pin === "skip" ? "skipped" : "later"; continue; }
      ok[r.id] = can;
      if (can.includes(pin)) {
        r.date = pin; r.why = "pinned";
        if (discounts && b.disc_bps && pin <= b.disc_by) r.discount = cut(b.cents, b.disc_bps);
      } else {
        const on = can.filter(d => d <= b.due);
        r.date = on.length ? on[on.length - 1] : can[0]; r.why = on.length ? "due" : "late";
        free.push(r);
      }
    }
    const events = [...new Set([...runs, ...cash.flows.map(f => f.date).filter(d => d >= today), today])].sort();
    const balance = paid => {
      let bal = cash.balance_cents + cash.flows.filter(f => cash.as_of < f.date && f.date < today).reduce((a, f) => a + f.cents, 0);
      return events.map(d => bal += cash.flows.filter(f => f.date === d && d > cash.as_of).reduce((a, f) => a + f.cents, 0) - paid.filter(p => p[0] === d).reduce((a, p) => a + p[1], 0));
    };
    const paid = () => rows.filter(r => r.date).map(r => [r.date, r.cents - r.discount]);
    const hopeless = new Set();
    for (let n = 0; n < rows.length * runs.length; n++) {
      const bal = balance(paid()), low = bal.findIndex((c, i) => c < buffer && !hopeless.has(i));
      if (low < 0) break;
      const movable = free.filter(r => r.date <= events[low] && ok[r.id].some(d => d > events[low]));
      if (bal[low] + movable.reduce((a, r) => a + r.cents, 0) < buffer) { hopeless.add(low); continue; }
      const r = movable.sort(lt(r => r.due, r => r.cents, r => r.id)).pop();
      r.date = ok[r.id].find(d => d > r.date);
      if (r.date > r.due) r.why = "cash";
    }
    const base = balance(paid()), picks = [];
    for (const r of free) {
      const early = ok[r.id].filter(d => r.disc_by && d <= r.disc_by);
      if (!(discounts && r.disc_bps && early.length)) continue;
      const last = early[early.length - 1], on = last < r.date ? last : r.date, saves = cut(r.cents, r.disc_bps);
      const gain = saves - carry(r.cents - saves, R.daysBetween(on, r.date), policy.capital_bps);
      r.offer = { date: on, saves, gain };
      if (gain > 0) picks.push(r);
    }
    picks.sort(lt(r => -r.offer.gain, r => r.id));
    const floor = base.map(c => Math.min(buffer, c)), rest = [0], chosen = [];
    for (let i = picks.length - 1; i >= 0; i--) rest.unshift(rest[0] + picks[i].offer.gain);
    let best = 0, take = [], nodes = 0;
    (function search(i, bal, gain) {
      nodes++;
      if (gain > best) { best = gain; take = [...chosen]; }
      if (i === picks.length || gain + rest[i] <= best || nodes > MAX_NODES) return;
      const r = picks[i], o = r.offer;
      const early = bal.map((c, k) => c - (o.date <= events[k] && events[k] < r.date ? r.cents - o.saves : 0) + (events[k] >= r.date ? o.saves : 0));
      if (early.every((c, k) => c >= floor[k])) { chosen.push(i); search(i + 1, early, gain + o.gain); chosen.pop(); }
      search(i + 1, bal, gain);
    })(0, base, 0);
    for (const r of free) if (r.offer && r.why !== "cash") r.why = r.offer.gain <= 0 ? "costs" : "no_cash";
    for (const i of take) Object.assign(picks[i], { date: picks[i].offer.date, discount: picks[i].offer.saves, why: "discount" });
    for (const r of rows) if (r.date) {
      r.pay = r.cents - r.discount;
      r.late = Math.floor(r.cents * policy.late_bps_month * Math.max(0, R.daysBetween(r.due, r.date)) / (10000 * 30));
    }
    const bal = balance(paid()), min = Math.min(...bal), sum = f => rows.reduce((a, r) => a + f(r), 0);
    return { rows, runs, buffer, curve: events.map((date, i) => ({ date, cents: bal[i] })), lowest: { date: events[bal.indexOf(min)], cents: min }, short: Math.max(0, buffer - min),
      saved: sum(r => r.discount), late: sum(r => r.late), missed: sum(r => r.offer && !r.discount ? r.offer.saves : 0), exact: nodes <= MAX_NODES };
  }

  /* ---------- the bank file (payments.py) ---------- */
  const ascii = (s, n) => String(s).toUpperCase().replace(/[^A-Z0-9 .&/-]/g, " ").slice(0, n).padEnd(n);
  const zero = (n, w) => String(n).padStart(w, "0"), sp = n => " ".repeat(n);
  function nacha(run, vendors, co) {
    const ymd = run.date.replace(/-/g, "").slice(2), made = run.made.replace(/-/g, "").slice(2), bank = co.routing, id = co.id.padStart(10);
    const recs = ["101" + bank.padStart(10) + id + made + "0800A094101" + ascii(co.bank, 23) + ascii(co.name, 23) + sp(8),
      "5220" + ascii(co.name, 16) + sp(20) + id + "CCD" + ascii("VENDOR PAY", 10) + ymd + ymd + "   1" + bank.slice(0, 8) + "0000001"];
    let total = 0, hashed = 0, n = 0;
    for (const p of run.payments) {
      if (p.method !== "ach") continue;
      const at = p.account.indexOf("-"), routing = p.account.slice(0, at), account = p.account.slice(at + 1);
      n++; total += p.cents; hashed += +routing.slice(0, 8);
      recs.push("622" + routing + account.slice(0, 17).padEnd(17) + zero(p.cents, 10) + ascii(p.vendor + " " + run.id, 15) + ascii(vendors[p.vendor].name, 22) + "  0" + bank.slice(0, 8) + zero(n, 7));
    }
    const h = zero(hashed % 1e10, 10);
    recs.push("8220" + zero(n, 6) + h + "0".repeat(12) + zero(total, 12) + id + sp(25) + bank.slice(0, 8) + "0000001");
    const blocks = Math.ceil((recs.length + 1) / 10);
    recs.push("9000001" + zero(blocks, 6) + zero(n, 8) + h + "0".repeat(12) + zero(total, 12) + sp(39));
    while (recs.length < blocks * 10) recs.push("9".repeat(94));
    return recs.join("\n") + "\n";
  }

  /* ---------- a vendor's statement against our books (statement.py) ---------- */
  const LABELS = { review: "Still in review", missing: "Invoices we don't have", credit: "Credits we don't have", differs: "Different amounts", short: "Debit notes they haven't booked",
    paid: "Already paid", rejected: "Rejected by us", repeat: "Listed twice", unread: "Not on the page", later: "Newer than the statement", extra: "Not on their statement", sum: "Their lines don't add up" };
  function message(number, on, theirs, ours, lines, cur, off) {
    const say = c => R.fmt(c, cur), asks = [];
    for (const r of lines) {
      const ask = { missing: `Please send invoice ${r.ref} (${say(r.theirs)}). We don't have it.`, credit: `Please send credit note ${r.ref} (${say(r.theirs)}). We don't have it.`,
        differs: `Please check ${r.ref}. Your statement says ${say(r.theirs)}, ${r.note ? `it is ${r.note[0].toLowerCase()}${r.note.slice(1)}` : `the invoice we have says ${say(r.ours)}`}.`, short: `Please book our debit note ${r.note} for ${say(r.theirs - r.ours)} against ${r.ref}.`,
        paid: `${r.ref} (${say(r.theirs)}) is paid on our side. Please match the payment.`, rejected: `We rejected ${r.ref}: ${r.note.replace(/\.+$/, "")}. Please cancel or correct it.`, repeat: `${r.ref} is listed twice.` }[r.kind];
      if (ask) asks.push("- " + ask);
    }
    if (off) asks.push(`- The lines add to ${say(theirs - off)}, not ${say(theirs)}.`);
    return asks.length ? ["Hello,", "", `Your statement ${number || ""}`.trimEnd() + (on ? ` of ${"Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")[on.slice(5, 7) - 1]} ${+on.slice(8)}, ${on.slice(0, 4)}` : "") + ` shows ${say(theirs)}. Our books show ${say(ours)}.`, "", ...asks, "", "Thank you,", "Accounts Payable"].join("\n") : null;
  }

  /* ---------- the queue and the payment runs ---------- */
  class Desk {
    /* `world`: {master, docs, payables}. `hooks.watch(item)` is the last look at each checked bill, `hooks.now()` stamps the log. */
    constructor(world, hooks = {}) {
      this.docs = world.docs; this.doc = Object.fromEntries(world.docs.map(d => [d.id, d])); this.hooks = hooks;
      this.s = { master: clone(world.master), items: {}, cases: {}, runs: {}, cash: clone(world.payables.cash), bills: Object.fromEntries(world.payables.bills.map(b => [b.id, { ...clone(b), status: "open", run: null }])) };
      this.s.master.refused_accounts = {};
      for (const d of world.docs) this.ingest(d);
    }
    get m() { return this.s.master; }
    get items() { return this.docs.map(d => this.s.items[d.id]).filter(Boolean); }
    ingest(d) {
      const it = this.s.items[d.id] = { id: d.id, ex: clone(d.raw), status: "received", approver: null, checks: [], overrides: {}, editors: [], log: [], posted_ref: null, approved_by: null, waiting: null, before: null };
      this.log(it, "system", "received", `${d.source} from ${d.sender}`, d.received_at);
      this.log(it, "model", "extracted", "", d.received_at);
      this.evaluate(it, d.received_at);
    }
    log(it, who, action, detail, at) { it.log.push({ seq: it.log.length + 1, who, action, detail: detail || "", at: at || (this.hooks.now ? this.hooks.now() : "") }); }
    vendorOf(it) { const f = it.ex.fields; return R.matchVendor(f.vendor_name.value, f.tax_id.value, this.m).id; }
    summary(it) {
      const f = it.ex.fields, agreed = (it.ex.short || {}).lines || {};
      return { id: it.id, sha256: this.doc[it.id].sha256, vendor: this.vendorOf(it), number: f.invoice_number.value, total: f.total.value, date: f.invoice_date.value, po: f.po_number.value,
        lines: it.ex.lines.map((l, i) => ({ ...l, ...(agreed[i] || {}) })), status: it.status, credit: it.ex.doc_type === "credit_note" };
    }
    prior(it) {
      const out = Object.values(this.s.bills).filter(b => !this.s.items[b.id]).map(b => ({ ...b, sha256: null, total: b.cents, po: null, lines: [], status: "posted", booked: true })); let later = false;
      for (const o of this.items) {
        if (o === it) later = true;
        else if (!later) out.push(this.summary(o));
        else if (o.status === "approved" || o.status === "posted") out.push({ ...this.summary(o), later: true });
      }
      return out;
    }
    open(it) { return it.checks.filter(c => c.level !== "info" && !it.overrides[c.id]); }
    evaluate(it, at) {
      it.checks = R.run(this.doc[it.id], it.ex, this.m, this.prior(it));
      const live = {};
      for (const c of it.checks) (live[c.id] = live[c.id] || []).push(c.detail);
      for (const [k, v] of Object.entries(it.overrides)) if (!live[k] || !live[k].every(d => (v.covers || live[k]).includes(d))) delete it.overrides[k];
      const r = R.route(it.ex, it.checks, this.m, Object.keys(it.overrides), it.editors.length > 0);
      it.status = r.status; it.approver = r.approver; it.waiting = null;
      if (r.approver === "auto") it.approved_by = "auto";
      this.log(it, "system", "checked", `${it.status}; open: ${this.open(it).map(c => c.id).join(", ") || "none"}`, at);
      if (this.hooks.watch) this.hooks.watch(it);
    }
    /* After a policy change: every open bill goes through the checks again, without noise in its history. */
    recheck() {
      for (const it of this.items) if (it.status === "exception" || it.status === "needs_approval" || (it.status === "approved" && it.approved_by === "auto")) {
        const n = it.log.length, was = it.status;
        this.evaluate(it);
        if (it.status === was) it.log.length = n;
      }
    }
    user(who) { return this.m.users[who] || no(`Unknown user ${who}.`); }
    get(id, ...allowed) {
      const it = this.s.items[id] || no("No such document.");
      if (allowed.length && !allowed.includes(it.status)) no(`${id} is ${it.status.replace(/_/g, " ")}, so this action isn't available.`);
      return it;
    }
    remember(it, who) { it.before = { by: who, editors: [...it.editors], ...clone(Object.fromEntries(KEEP.map(k => [k, it[k]]))) }; }
    unsettle(it, who) { if (it.ex.short) { delete it.ex.short; this.log(it, who, "dropped the short payment", "the bill changed"); } }

    correct(id, who, field, value) {
      this.user(who);
      const it = this.get(id, "exception", "needs_approval"), f = it.ex.fields[field] || no(`No field called ${String(field).slice(0, 40)}.`);
      if (String(value).length > 200) no("Send the value as short text.");
      let v = text(value);
      if (R.MONEY.includes(field)) { v = R.money(v); if (v === null || Math.abs(v) > MAX_CENTS) no("That isn't an amount."); if (it.ex.doc_type === "credit_note") v = -Math.abs(v); }
      else if (R.CODES.includes(field)) v = v.toUpperCase();
      else if (R.DATES.includes(field)) { v = R.day(v); if (v === null) no("That isn't a date."); }
      this.remember(it, who); this.unsettle(it, who);
      const old = f.value;
      v = v === "" ? null : v;
      Object.assign(f, { value: v, edited: true, confidence: 1, evidence: v === null ? null : String(v) });
      add(it.editors, who);
      this.log(it, who, "corrected", `${field}: ${old ?? "empty"} → ${v ?? "empty"}`);
      this.evaluate(it);
      return it;
    }
    correctLine(id, who, index, changes) {
      this.user(who);
      const it = this.get(id, "exception", "needs_approval"), line = it.ex.lines[index] || no("No such line."), clean = {};
      for (let [k, v] of Object.entries(changes)) {
        if (!["qty", "unit_price", "amount", "gl"].includes(k)) no(`Line field ${k} can't be edited.`);
        if (k === "gl" && !this.m.gl[v]) no("That GL account doesn't exist.");
        if (k === "qty") { if (!/^\s*[+-]?\d{1,9}\s*$/.test(String(v)) || Math.abs(+v) > 1e6) no("That isn't a quantity."); v = +v; }
        if (k === "unit_price" || k === "amount") { if (typeof v !== "number") v = R.money(v); if (v === null || Math.abs(v) > MAX_CENTS) no("That isn't an amount."); if (it.ex.doc_type === "credit_note") v = -Math.abs(v); }
        clean[k] = v;
      }
      if (!Object.keys(clean).length) no("Nothing to change.");
      this.remember(it, who);
      if (Object.keys(clean).join() !== "gl") this.unsettle(it, who);
      for (const [k, v] of Object.entries(clean)) { this.log(it, who, "corrected", `line ${index + 1} ${k}: ${line[k] ?? "default"} → ${v}`); line[k] = v; }
      add(it.editors, who);
      this.evaluate(it);
      return it;
    }
    override(id, who, checkId, reason) {
      const u = this.user(who), it = this.get(id, "exception");
      if (!it.checks.some(c => c.id === checkId)) no(`${checkId} isn't open on ${id}.`);
      if (checkId === "bank_changed") no("Verify the new account with the vendor first.");
      if (R.NO_OVERRIDE.includes(checkId)) no("This can't be overridden. Fix the document or reject it.");
      if (!u.can_override.includes(checkId)) no(`${u.role} can't override this. It needs a Controller.`);
      if (!text(reason)) no("Say why you're overriding this.");
      this.remember(it, who);
      it.overrides[checkId] = { by: who, reason, covers: it.checks.filter(c => c.id === checkId).map(c => c.detail) };
      add(it.editors, who);
      this.log(it, who, "overrode", `${checkId}: ${reason}`);
      this.evaluate(it);
      return it;
    }
    /* Why this person can't approve this bill, or null. */
    approveBlock(id, who) {
      const u = this.user(who), it = this.s.items[id], po = this.m.pos[it.ex.fields.po_number.value] || {};
      if (it.status !== "needs_approval") return `${id} is ${it.status.replace(/_/g, " ")}, so this action isn't available.`;
      if (it.editors.includes(who)) return "You changed this document, so someone else has to approve it.";
      if ((po.received_by || []).includes(who)) return "You recorded the delivery for this order, so someone else has to approve the bill.";
      if (Math.abs(R.amountUsd(it.ex, this.m)) > u.limit_cents) return `Above your approval limit of ${R.fmt(u.limit_cents)}.`;
      return null;
    }
    approve(id, who) {
      const it = this.get(id), why = this.approveBlock(id, who);
      if (why) no(why);
      const now = R.run(this.doc[id], it.ex, this.m, this.prior(it)).filter(c => c.level !== "info" && !it.overrides[c.id]);
      if (now.length) { this.log(it, who, "approval stopped", now.map(c => c.title).join(", ")); this.evaluate(it); return it; }
      this.remember(it, who);
      it.status = "approved"; it.approved_by = who;
      this.log(it, who, "approved", R.fmt(Math.abs(R.amountUsd(it.ex, this.m))));
      return it;
    }
    reject(id, who, reason) {
      this.user(who);
      const it = this.get(id, ...OPEN);
      if (!text(reason)) no("Say why you're rejecting it; the vendor will be told.");
      this.remember(it, who); it.status = "rejected"; it.waiting = null; this.log(it, who, "rejected", reason);
      return it;
    }
    hold(id, who, reason) { this.user(who); const it = this.get(id, "exception", "needs_approval"); this.remember(it, who); it.status = "on_hold"; this.log(it, who, "held", reason); return it; }
    release(id, who) { this.user(who); const it = this.get(id, "on_hold"); this.remember(it, who); this.log(it, who, "released"); this.evaluate(it); return it; }
    undo(id, who) {
      this.user(who);
      const it = this.get(id), b = it.before;
      if (!b || it.status === "posted") no("Nothing to undo here.");
      if (b.by !== who) no(`Only ${this.m.users[b.by].name} can undo that step.`);
      for (const k of KEEP) it[k] = b[k];
      it.editors = b.editors; it.before = null;
      this.log(it, who, "undid the last step", it.status);
      return it;
    }
    post(id, who, ref) { const it = this.get(id, "approved"); it.posted_ref = ref; it.status = "posted"; it.before = null; this.log(it, who, "posted", ref); this.sync(); return it; }

    /* partial deliveries */
    match(id) { const it = this.get(id); return table(it.ex, this.m, this.prior(it)); }
    short(id, who) {
      this.user(who);
      const it = this.get(id, "exception"), s = shortPay(id, it.ex, this.m, this.prior(it)) || no("This bill can't be cut down to what arrived."), cur = it.ex.fields.currency.value;
      this.remember(it, who); it.ex.short = s; add(it.editors, who);
      this.log(it, who, "short paid", `${R.fmt(s.payable, cur)}; ${s.note} claims ${R.fmt(s.claim, cur)}`);
      this.evaluate(it);
      return it;
    }
    wait(id, who) {
      this.user(who);
      const it = this.get(id, "exception"), need = missing(it.ex, this.m, this.prior(it)), po = it.ex.fields.po_number.value;
      if (!Object.keys(need).length) no("Nothing is missing on this order.");
      this.remember(it, who); it.status = "on_hold"; it.waiting = { po, need };
      this.log(it, who, "waiting for delivery", Object.entries(need).map(([k, n]) => `${k}: ${n} received`).join(", ") + ` on ${po}`);
      return it;
    }
    receive(poId, who, sku, qty, ref) {
      this.user(who);
      const po = this.m.pos[poId], line = (po && po.lines.find(x => x.sku === sku)) || no("No such line on that order.");
      if (!Number.isInteger(qty) || qty < 1) no("Enter how many arrived.");
      if (po.status !== "open") no(`${poId} is closed.`);
      if (line.received + qty > line.qty) no(`Only ${line.qty - line.received} of ${sku} are still due on ${poId}.`);
      if (!text(ref)) no("Enter the delivery note number.");
      line.received += qty;
      po.received_by = [...new Set([...(po.received_by || []), who])].sort();
      (po.deliveries = po.deliveries || []).push({ sku, qty, ref: text(ref), by: who });
      const moved = [];
      for (const it of this.items) {
        const w = it.waiting;
        if (it.status === "on_hold" && w && w.po === poId && po.lines.every(x => x.received >= (w.need[x.sku] || 0))) {
          this.log(it, "system", "delivery recorded", `${text(ref)} on ${poId}`);
          add(it.editors, who); it.before = null; this.evaluate(it); moved.push(it);
        }
      }
      return moved;
    }

    /* ways out of each problem */
    clears(it, checkId, field, value) {
      const ex = clone(it.ex), key = c => c.id + "|" + c.field, prob = c => c.level !== "info";
      Object.assign(ex.fields[field], { value, edited: true, confidence: 1, evidence: value === null ? null : String(value) });
      const left = R.run(this.doc[it.id], ex, this.m, this.prior(it)).filter(prob), was = new Set(it.checks.filter(prob).map(key));
      return left.every(c => was.has(key(c))) && !left.some(c => c.id === checkId && (checkId !== "not_on_page" || c.field === field));
    }
    fixes(id) {
      const it = this.get(id), out = {};
      if (it.status !== "exception") return out;
      const f = it.ex.fields, cur = f.currency.value || "USD", prior = this.prior(it);
      for (const c of this.open(it)) {
        const cid = c.id, o = out[cid] = out[cid] || [];
        if (o.some(x => x.do !== "override")) continue;
        if (cid === "math" || (cid === "not_on_page" && c.field === "total")) {
          const want = ["subtotal", "tax", "shipping"].reduce((a, k) => a + (f[k].value || 0), 0);
          const hit = this.doc[id].pages.flatMap(p => p.tokens).find(t => R.money(t.t) === want && /\d/.test(t.t) && /[.,]/.test(t.t));
          if (hit && want !== f.total.value && this.clears(it, cid, "total", want)) o.push({ do: "correct", args: ["total", hit.t], label: `Use ${R.fmt(want, cur)} from the page` });
        }
        if (["po_unknown", "po_wrong_vendor", "po_missing", "po_closed"].includes(cid) || (cid === "not_on_page" && c.field === "po_number")) {
          const vid = this.vendorOf(it), skus = [...new Set(it.ex.lines.map(l => l.sku))];
          for (const [pid, po] of Object.entries(this.m.pos))
            if (pid !== f.po_number.value && po.vendor === vid && po.status === "open" && skus.length && skus.every(s => po.lines.some(x => x.sku === s)) && this.clears(it, cid, "po_number", pid)) o.push({ do: "correct", args: ["po_number", pid], label: `Match to ${pid}` });
          if (!o.length && f.po_number.value && cid !== "po_closed" && this.clears(it, cid, "po_number", null)) o.push({ do: "correct", args: ["po_number", ""], label: "Remove the PO number" });
        }
        if (cid === "po_qty" || cid === "po_price") {
          const s = shortPay(id, it.ex, this.m, prior), need = cid === "po_qty" ? missing(it.ex, this.m, prior) : {};
          if (s) o.push({ do: "short", args: [], label: `Pay ${R.fmt(s.payable, cur)}, claim ${R.fmt(s.claim, cur)}` });
          if (Object.keys(need).length) o.push({ do: "wait", args: [], label: `Wait for the missing ${Object.entries(need).reduce((a, [sku, n]) => a + n - table(it.ex, this.m, prior).find(r => r.sku === sku).received, 0)}` });
        }
        if (cid === "bank_changed") o.push({ do: "verify", args: [], label: "Verify the account" });
        const please = `Please correct the invoice: ${c.detail}`;
        const why = { dup_exact: "Duplicate", dup_number: "Duplicate", bank_refused: "The account on the invoice was refused by the vendor", vendor_unknown: "We have no record of this vendor", vendor_blocked: "Purchasing has this vendor on hold",
          vendor_lookalike: "The sender isn't the vendor it looks like", po_closed: "The purchase order is closed", math: please, currency: please, date_order: please, no_rate: please, not_payable: please, po_line: please }[cid];
        if (why) o.push({ do: "reject", args: [why], label: why === "Duplicate" ? "Reject as a duplicate" : why === please ? "Ask for a corrected invoice" : "Reject" });
        if (!R.NO_OVERRIDE.includes(cid) && !o.some(x => x.do === "override")) o.push({ do: "override", args: [cid], label: "Accept with a reason" });
      }
      return out;
    }

    /* bank changes */
    evidence(it, vid) {
      const v = this.m.vendors[vid], d = this.doc[it.id], account = it.ex.fields.bank_account.value, out = [];
      const dom = d.sender.includes("@") ? d.sender.split("@").pop().toLowerCase() : "";
      if (dom) out.push({ id: "sender", bad: dom !== v.domain, text: `Sent from ${dom}` + (dom !== v.domain ? `, not ${v.domain}` : ", as usual") });
      const hit = ASKS.exec(R.squash(d.pages.flatMap(p => p.tokens.map(t => t.t)).join(" ")));
      if (hit) out.push({ id: "asks", bad: true, text: `The page says “${hit[0]}”` });
      if (v.currency === "USD") {
        const ok = routingOk(account);
        out.push({ id: "routing", bad: !ok, text: ok ? "Routing number is valid" : "Routing number fails its check digit" });
        if (ok && !accountOk(account)) out.push({ id: "number", bad: true, text: "The account number isn't complete" });
        if (account.split("-")[0] !== v.bank.split("-")[0]) out.push({ id: "bank", bad: true, text: "A different bank from the one on file" });
      }
      const same = a => R.squash(a) === R.squash(account);
      const others = [...new Set([...this.items.filter(o => o !== it && same(o.ex.fields.bank_account.value) && this.vendorOf(o) !== vid).map(o => o.ex.fields.vendor_name.value || o.id),
        ...Object.entries(this.m.vendors).filter(([k, x]) => k !== vid && same(x.bank)).map(([, x]) => x.name)])].sort();
      if (others.length) out.push({ id: "shared", bad: true, text: `The same account is used by ${others.join(", ")}` });
      const owed = Object.values(this.s.bills).filter(b => b.vendor === vid && b.status === "open").reduce((a, b) => a + b.cents, 0);
      if (owed) out.push({ id: "owed", bad: false, text: `${R.fmt(owed, v.currency)} owed to this vendor waits on this` });
      return out;
    }
    verify(id, who) {
      this.user(who);
      const it = this.get(id, "exception", "on_hold");
      if (!it.checks.some(c => c.id === "bank_changed")) no("The account on this bill is the one on file.");
      const vid = this.vendorOf(it), account = it.ex.fields.bank_account.value;
      for (const c of Object.values(this.s.cases)) if (c.vendor === vid && ["open", "called"].includes(c.status)) {
        if (R.squash(c.account) !== R.squash(account)) no(`${c.id} is already open for this vendor with another account. Close it first.`);
        if (!c.docs.includes(id)) { c.docs.push(id); note(c, who, "added", id); }
        return c;
      }
      let cid = "BC-" + id.split("-").slice(1).join("-");
      const c = { id: cid, vendor: vid, account, old: this.m.vendors[vid].bank, docs: [id], status: "open", evidence: this.evidence(it, vid), calls: [], opened_by: who, decided_by: null, log: [] };
      note(c, who, "opened", id);
      while (this.s.cases[cid]) cid = c.id += "b";
      this.s.cases[c.id] = c;
      this.log(it, who, "opened a bank case", c.id);
      return c;
    }
    getCase(id, allowed) {
      const c = this.s.cases[id];
      if (c.status !== allowed) no(["verified", "refused"].includes(c.status) ? `${id} is already ${c.status}.` : c.status === "open" ? "Call the vendor first." : "The call is already recorded.");
      return c;
    }
    call(id, who, outcome, spoke, ref) {
      this.user(who);
      const c = this.getCase(id, "open");
      spoke = text(spoke); ref = text(ref);
      if (!OUTCOMES[outcome]) no("Pick what the vendor said.");
      if (outcome !== "no_answer" && !(spoke && ref)) no("Enter who you spoke to and the call reference.");
      c.calls.push({ by: who, outcome, spoke_to: spoke, ref, phone: this.m.vendors[c.vendor].phone });
      note(c, who, OUTCOMES[outcome], [spoke, ref].filter(Boolean).join(" "));
      if (outcome === "denied") this.refuse(c, who);
      else if (outcome === "confirmed") c.status = "called";
      return c;
    }
    refuse(c, who) { c.status = "refused"; c.decided_by = who; this.m.refused_accounts[R.squash(c.account)] = { vendor: c.vendor, case: c.id }; this.recheckAccount(c); }
    recheckAccount(c, editor) {
      for (const it of this.items) if (["exception", "needs_approval"].includes(it.status) && !R.NOT_BILLS.includes(it.ex.doc_type) && R.squash(it.ex.fields.bank_account.value) === R.squash(c.account)) {
        this.log(it, "system", `bank case ${c.status}`, c.id);
        it.before = null;
        if (editor) add(it.editors, editor);
        this.evaluate(it);
      }
    }
    decideBlock(id, who) {
      const u = this.user(who), c = this.s.cases[id];
      if (!u.limit_cents) return `${u.role} can't decide this. It needs a manager or the Controller.`;
      if (c.calls.length && who === c.calls[c.calls.length - 1].by) return "You made the call, so someone else has to decide.";
      return null;
    }
    decide(id, who, agree, reason) {
      this.user(who);
      const c = this.getCase(id, "called"), why = this.decideBlock(id, who), v = this.m.vendors[c.vendor], caller = c.calls[c.calls.length - 1].by;
      if (why) no(why);
      if (!agree) {
        if (!text(reason)) no("Say why you're refusing it.");
        note(c, who, "refused", text(reason)); this.refuse(c, who);
        return c;
      }
      c.status = "verified"; c.decided_by = who;
      Object.assign(v, { bank: c.account, bank_was: c.old, bank_from: shift(this.m.policy.today, this.m.policy.bank_cooloff_days), bank_by: [caller, who] });
      note(c, who, "verified", `first payment from ${v.bank_from}`);
      this.recheckAccount(c, caller);
      return c;
    }

    /* payment runs */
    sync() {
      for (const it of this.items) if (it.status === "posted" && !this.s.bills[it.id]) {
        const f = it.ex.fields, vid = this.vendorOf(it);
        this.s.bills[it.id] = { id: it.id, vendor: vid, number: f.invoice_number.value, date: f.invoice_date.value, due: f.due_date.value || shift(f.invoice_date.value, (this.m.vendors[vid] || { terms: 0 }).terms),
          cents: it.ex.short ? it.ex.short.payable : f.total.value, currency: f.currency.value, status: "open", run: null };
      }
    }
    billHold(vid) {
      const v = this.m.vendors[vid], c = Object.values(this.s.cases).find(c => c.vendor === vid && ["open", "called"].includes(c.status));
      return !v ? "Vendor isn't in the vendor file" : v.status === "blocked" ? "Vendor on hold" : c ? `Bank change ${c.id}` : v.currency === "USD" && !routingOk(v.bank) ? "Routing number is wrong" : v.currency === "USD" && !accountOk(v.bank) ? "Account number is wrong" : null;
    }
    openBills() {
      this.sync();
      return Object.values(this.s.bills).filter(b => b.status === "open").map(b => {
        const v = this.m.vendors[b.vendor] || {}, d = b.cents > 0 ? v.discount : null, rate = this.m.policy.fx_to_usd[b.currency] ?? 1;
        return { id: b.id, vendor: b.vendor, cents: Math.floor(Math.abs(b.cents) * rate + 0.5) * (b.cents >= 0 ? 1 : -1), due: b.due, disc_bps: d ? d.bps : 0, disc_by: d ? shift(b.date, d.days) : null, not_before: v.bank_from || null, hold: this.billHold(b.vendor) };
      });
    }
    statement(id) {
      const it = this.get(id), f = it.ex.fields;
      if (it.ex.doc_type !== "statement") no(`${id} isn't a statement.`);
      this.sync();
      const vid = this.vendorOf(it), cur = f.currency.value || "USD", on = f.invoice_date.value, theirs = f.total.value || 0, page = R.squash(this.doc[id].pages.flatMap(p => p.tokens.map(t => t.t)).join(" "));
      const booked = new Map(), queued = new Map(), seen = new Set(), used = new Set(), lines = [], payable = i => i.ex.short ? i.ex.short.payable : i.ex.fields.total.value || 0;
      const rank = b => (b.currency !== cur ? 2 : 0) + (b.status === "paid" ? 1 : 0), mine = Object.values(this.s.bills).filter(b => vid && b.vendor === vid).sort(lt(b => b.id)).sort((a, b) => rank(a) - rank(b));
      const printed = (l, ref) => !!l.evidence && page.includes(R.squash(ref)) && page.includes(R.squash(l.evidence)) && [l.evidence, ...l.evidence.trim().split(/\s+/)].some(w => R.money(w) === l.amount);
      if (vid) {
        for (const b of mine) { const k = R.normNumber(b.number); if (k && !booked.has(k)) booked.set(k, b); }
        for (const i of this.items) if (!R.NOT_BILLS.includes(i.ex.doc_type) && i.status !== "posted" && this.vendorOf(i) === vid) { const k = R.normNumber(i.ex.fields.invoice_number.value); if (k && (!queued.has(k) || queued.get(k).status === "rejected")) queued.set(k, i); }
      }
      const owed = mine.filter(b => b.status !== "paid" && b.currency === cur), ours = owed.reduce((a, b) => a + b.cents, 0);
      for (const l of it.ex.lines) {
        const k = R.normNumber(l.sku), amount = l.amount, ref = l.sku || l.description, row = { ref, desc: l.description, theirs: amount, ours: 0, kind: amount >= 0 ? "missing" : "credit", id: null, note: "" };
        lines.push(row);
        if (k && seen.has(k)) { row.kind = "repeat"; continue; }
        seen.add(k);
        const b = booked.get(k), d = queued.get(k);
        if (!printed(l, ref)) { row.kind = "unread"; if (owed.includes(b)) { used.add(b.id); row.id = b.id; row.ours = b.cents; } continue; }
        if (b && b.currency !== cur) { row.id = b.id; row.kind = "differs"; row.note = `In our books as ${R.fmt(b.cents, b.currency)}`; }
        else if (b) {
          used.add(b.id);
          const short = this.s.items[b.id] && this.s.items[b.id].ex.short, paid = b.status === "paid";
          row.id = b.id; row.ours = paid ? 0 : b.cents;
          if (paid) { row.kind = "paid"; row.note = b.run || ""; }
          else if (b.cents === amount) row.kind = "match";
          else if (short && b.cents + short.claim === amount) { row.kind = "short"; row.note = short.note; }
          else row.kind = "differs";
        } else if (d) {
          row.id = d.id; row.kind = d.status === "rejected" ? "rejected" : "review";
          if (d.status === "rejected") row.note = ([...d.log].reverse().find(e => e.action === "rejected") || { detail: "" }).detail;
          else { const c = d.ex.fields.currency.value || cur; if (payable(d) !== amount || c !== cur) row.note = `We read ${R.fmt(payable(d), c)}`; }
        }
      }
      for (const b of owed) if (!used.has(b.id)) lines.push({ ref: b.number, desc: "", theirs: 0, ours: b.cents, kind: on && b.date > on ? "later" : "extra", id: b.id, note: "" });
      const gap = k => k === "sum" ? theirs - lines.reduce((a, r) => a + r.theirs, 0) : lines.filter(r => r.kind === k).reduce((a, r) => a + r.theirs - r.ours, 0);
      return { vendor: vid, date: on, currency: cur, theirs, ours, lines, bridge: Object.keys(LABELS).map(kind => ({ kind, label: LABELS[kind], cents: gap(kind) })).filter(b => b.cents), message: vid ? message(f.invoice_number.value, on, theirs, ours, lines, cur, gap("sum")) : null };
    }
    cashNow() {
      const c = this.s.cash, going = Object.values(this.s.runs).filter(r => ["prepared", "released"].includes(r.status) || (r.status === "paid" && r.date >= c.as_of)).map(r => ({ date: r.date > c.as_of ? r.date : c.as_of, label: r.id, cents: -r.total }));
      return { as_of: c.as_of, balance_cents: c.balance_cents + going.filter(g => g.date <= c.as_of).reduce((a, g) => a + g.cents, 0), flows: c.flows.concat(going.filter(g => g.date > c.as_of)) };
    }
    plan(buffer, pins, discounts) { return plan(this.openBills(), this.cashNow(), this.m.policy, buffer, pins, discounts); }
    payments(on, ids) {
      const by = {}, open = Object.fromEntries(this.openBills().map(b => [b.id, b]));
      for (const i of ids) {
        const b = open[i] || no(`${i} isn't open for payment.`), v = this.m.vendors[b.vendor];
        if (b.hold) no(`${i} is held: ${b.hold}.`);
        if (b.not_before && on < b.not_before) no(`${i} can't be paid before ${b.not_before}: the vendor's account is new.`);
        const d = b.disc_bps && on <= b.disc_by ? cut(b.cents, b.disc_bps) : 0;
        const p = by[b.vendor] = by[b.vendor] || { vendor: b.vendor, account: v.bank, method: v.currency === "USD" ? "ach" : "wire", bills: [], cents: 0, discount: 0 };
        p.bills.push({ id: i, cents: b.cents - d }); p.cents += b.cents - d; p.discount += d;
      }
      for (const [vid, p] of Object.entries(by)) {
        for (const b of Object.values(open).sort(lt(b => b.id))) if (b.vendor === vid && b.cents < 0 && !ids.includes(b.id) && p.cents + b.cents > 0) { p.bills.push({ id: b.id, cents: b.cents }); p.cents += b.cents; }
        if (p.cents <= 0) no(`${this.m.vendors[vid].name} owes us more than this pays.`);
      }
      return Object.keys(by).sort().map(k => by[k]);
    }
    prepare(who, on, ids) {
      this.user(who);
      ids = [...new Set(ids || [])];
      if (!runDates(this.m.policy).includes(on)) no(`${on} isn't a payment day.`);
      if (!ids.length) no("Pick at least one bill.");
      const payments = this.payments(on, ids), id = `PR-${Object.keys(this.s.runs).length + 101}`, sum = k => payments.reduce((a, p) => a + p[k], 0);
      const r = this.s.runs[id] = { id, date: on, made: this.m.policy.today, status: "prepared", payments, total: sum("cents"), discount: sum("discount"), by: who, released_by: null, log: [] };
      for (const p of payments) for (const b of p.bills) Object.assign(this.s.bills[b.id], { status: "in_run", run: id });
      note(r, who, "prepared", R.fmt(r.total));
      return r;
    }
    getRun(id, ...allowed) { const r = this.s.runs[id]; if (!allowed.includes(r.status)) no(`${id} is already ${r.status}.`); return r; }
    cancel(who, id) {
      this.user(who);
      const r = this.getRun(id, "prepared");
      for (const p of r.payments) for (const b of p.bills) Object.assign(this.s.bills[b.id], { status: "open", run: null });
      r.status = "cancelled"; note(r, who, "cancelled");
      return r;
    }
    releaseBlock(who, id) {
      const u = this.user(who), r = this.s.runs[id];
      if (who === r.by) return "You prepared this run, so someone else has to release it.";
      if (r.total > u.limit_cents) return u.limit_cents ? `Above your limit of ${R.fmt(u.limit_cents)}.` : `${u.role}s can't release payments.`;
      if (r.date < this.m.policy.today) return "Its payment day has passed. Cancel it and prepare a new one.";
      for (const p of r.payments) {
        const v = this.m.vendors[p.vendor], why = this.billHold(p.vendor);
        if (R.squash(v.bank) !== R.squash(p.account) || (v.bank_from && r.date < v.bank_from)) return `${v.name}'s account changed after this run was prepared. Cancel it and prepare a new one.`;
        if (why) return `${v.name}: ${why}. Cancel the run and prepare a new one.`;
        if ((v.bank_by || []).includes(who) && R.squash(v.bank_paid) !== R.squash(v.bank)) return `You worked on ${v.name}'s new account, so someone else releases its first payment.`;
      }
      return null;
    }
    releaseRun(who, id) {
      const r = this.getRun(id, "prepared"), why = this.releaseBlock(who, id);
      if (why) no(why);
      r.status = "released"; r.released_by = who; note(r, who, "released", R.fmt(r.total));
      return r;
    }
    file(id) { return nacha(this.getRun(id, "released", "paid"), this.m.vendors, this.m.policy.ach); }
    confirm(who, id, ref) {
      this.user(who);
      const r = this.getRun(id, "released");
      if (!text(ref)) no("Enter the bank's confirmation number.");
      for (const p of r.payments) { this.m.vendors[p.vendor].bank_paid = p.account; for (const b of p.bills) this.s.bills[b.id].status = "paid"; }
      r.status = "paid"; r.bank_ref = text(ref); note(r, who, "confirmed by the bank", text(ref));
      return r;
    }

    /* what is sent to the ledger (ledger.py) */
    gl(it, l) { const v = this.m.vendors[this.vendorOf(it)], po = this.m.pos[it.ex.fields.po_number.value], pl = po && po.lines.find(x => x.sku === l.sku && x.gl); return l.gl || (pl && pl.gl) || (v ? v.gl : "6900"); }
    extras(it) { const f = it.ex.fields; return [["tax", "Sales tax", "6900"], ["shipping", "Freight", "6100"]].filter(([k]) => f[k].value).map(([k, d, g]) => [f[k].value, d, g]); }
    claim(it) { const s = it.ex.short; return s ? [[-s.claim, `Debit note ${s.note}: not received or above the agreed price`, this.gl(it, it.ex.lines[Math.min(...Object.keys(s.lines).map(Number))])]] : []; }
    qbo(it) {
      const f = it.ex.fields, vid = this.vendorOf(it), v = this.m.vendors[vid], sign = it.ex.doc_type === "credit_note" ? -1 : 1;
      const line = (a, d, g) => ({ DetailType: "AccountBasedExpenseLineDetail", Amount: a / 100, Description: d, AccountBasedExpenseLineDetail: { AccountRef: { value: g, name: this.m.gl[g] } } });
      return { VendorRef: { value: vid, name: v ? v.name : f.vendor_name.value }, DocNumber: f.invoice_number.value, TxnDate: f.invoice_date.value, DueDate: f.due_date.value, CurrencyRef: { value: f.currency.value }, PrivateNote: `AP intake ${it.id}`,
        Line: [...it.ex.lines.map(l => line(sign * l.amount, l.description, this.gl(it, l))), ...this.extras(it).map(([a, d, g]) => line(sign * a, d, g)), ...this.claim(it).map(x => line(...x))] };
    }
    xero(it) {
      const f = it.ex.fields, v = this.m.vendors[this.vendorOf(it)], sign = it.ex.doc_type === "credit_note" ? -1 : 1, one = ([a, d, g]) => ({ Description: d, Quantity: 1, UnitAmount: a / 100, AccountCode: g });
      return { Invoices: [{ Type: it.ex.doc_type === "credit_note" ? "ACCPAYCREDIT" : "ACCPAY", Contact: { Name: v ? v.name : f.vendor_name.value }, InvoiceNumber: f.invoice_number.value, Date: f.invoice_date.value, DueDate: f.due_date.value, CurrencyCode: f.currency.value,
        Status: "AUTHORISED", LineAmountTypes: "Exclusive", LineItems: [...it.ex.lines.map(l => ({ Description: l.description, Quantity: l.qty, UnitAmount: sign * l.unit_price / 100, AccountCode: this.gl(it, l) })), ...this.extras(it).map(([a, d, g]) => one([sign * a, d, g])), ...this.claim(it).map(one)] }] };
    }
  }
  /* A spreadsheet runs a cell that starts with one of these, so exports quote them (service.py does the same). */
  const cell = v => { const s = String(v ?? ""); return typeof v !== "number" && /^[=+\-@\t\r]/.test(s) ? "'" + s : s; };
  const api = { Desk, Denied, plan, nacha, cell, shift, runDates, routingOk, OUTCOMES };
  if (typeof module !== "undefined") module.exports = api; else root.Engine = api;
})(typeof window !== "undefined" ? window : globalThis);
