/* Payments, vendors with their bank changes, and orders with their deliveries. */
const billNo = b => b.number || b.id;

/* ---------- payments ---------- */
const WHY = {
  due: () => "Last payment day before it's due", late: () => "Already late", cash: r => r.late ? "Waits for cash, pays late" : "Waits for cash", later: () => "Account too new",
  discount: r => `${r.disc_bps / 100}% off for paying early`, pinned: () => "Your choice", skipped: () => "Left out",
  no_cash: r => `${r.disc_bps / 100}% off needs more cash`, costs: r => `${r.disc_bps / 100}% off isn't worth it`, credit: () => "Comes off the next payment"
};
function chart(p) {
  const W = Math.max(320, Math.min(1056, innerWidth - (innerWidth > 1180 ? 64 : 40))), H = 170, L = 8, Rr = 8, T = 18, B = 22, xs = p.curve, t0 = Date.parse(xs[0].date), t1 = Date.parse(xs[xs.length - 1].date);
  const top = Math.max(...xs.map(c => c.cents), p.buffer) * 1.05, low = Math.min(0, ...xs.map(c => c.cents)), x = d => L + (Date.parse(d) - t0) / (t1 - t0) * (W - L - Rr), y = c => T + (top - c) / (top - low) * (H - T - B);
  let path = `M${x(xs[0].date)} ${y(xs[0].cents)}`;
  for (let i = 1; i < xs.length; i++) path += `H${x(xs[i].date).toFixed(1)}V${y(xs[i].cents).toFixed(1)}`;
  const lx = x(p.lowest.date), end = lx > 110;
  return html`<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Cash by day. Lowest ${fmt(p.lowest.cents)} on ${day(p.lowest.date)}, reserve ${fmt(p.buffer)}."><line class="res" x1="${L}" x2="${W - Rr}" y1="${y(p.buffer)}" y2="${y(p.buffer)}"/><text x="${W - Rr}" y="${y(p.buffer) + 14}" text-anchor="end">Reserve ${fmt(p.buffer).replace(/\.00$/, "")}</text>
    <path class="line" d="${path}"/>${xs.map(c => html`<circle class="dot" cx="${x(c.date)}" cy="${y(c.cents)}" r="6"><title>${day(c.date, 1)}: ${fmt(c.cents)}</title></circle>`)}<circle class="low" cx="${lx}" cy="${y(p.lowest.cents)}" r="4"/><text class="lowt" x="${lx + (end ? -8 : 8)}" y="${y(p.lowest.cents) + (y(p.buffer) - y(p.lowest.cents) > 24 || p.short ? 16 : -4)}" text-anchor="${end ? "end" : "start"}">${fmt(p.lowest.cents)}</text>
    ${p.runs.filter((d, i) => i % (W < 500 ? 4 : 2) === 0).map((d, i, a) => html`<text x="${x(d)}" y="${H - 5}" text-anchor="${i ? i === a.length - 1 && x(d) > W - 60 ? "end" : "middle" : "start"}">${day(d)}</text>`)}</svg>`;
}
function runCard(r, open) {
  const why = r.status === "prepared" && acting() ? desk.releaseBlock(person(), r.id) : null, wires = r.payments.filter(p => p.method === "wire"), prep = acting() && can("payments.prepare");
  const state = { prepared: `Prepared by ${first(r.by)}`, released: `Released by ${first(r.released_by || "")}`, paid: `Paid, ${r.bank_ref}`, cancelled: "Cancelled" }[r.status];
  return html`<details class="run" ${open ? "open" : ""}><summary><b>${r.id}</b> <span>${day(r.date, 1)}</span> <span class="num">${fmt(r.total)}</span> <span class="st">${state}</span></summary>
    <table><thead><tr><th>Vendor</th><th>Account</th><th>Bills</th><th class="r">Pays</th></tr></thead><tbody>${r.payments.map(p => html`<tr><td>${M().vendors[p.vendor].name}</td><td class="num">${p.method === "wire" ? "Wire " : ""}ending ${p.account.slice(-4)}</td><td>${p.bills.map((b, i) => html`${i ? ", " : ""}${billNo(desk.s.bills[b.id])}`)}</td><td class="r num">${fmt(p.cents)}</td></tr>`)}</tbody></table>
    <div class="acts">${r.status === "prepared" ? html`${why ? html`<span class="say">${why}</span>` : ""}${prep ? html`<button class="btn" data-act="cancel-run" data-arg="${r.id}">Cancel run</button>` : ""}<button class="btn go" data-act="release-run" data-arg="${r.id}" ${why || !acting() ? "disabled" : ""}>Release</button>` :
      r.status === "released" ? html`${can("payments.release") ? html`<button class="btn" data-act="bank-file" data-arg="${r.id}">Download bank file</button>` : ""}${prep ? html`<form data-form="confirm-run"><input type="hidden" name="id" value="${r.id}"><label for="br-${r.id}">Bank confirmation</label><input id="br-${r.id}" name="ref" required maxlength="80" autocomplete="off"><button class="btn go">Mark as paid</button></form>` : ""}` :
        r.status === "paid" && can("payments.release") ? html`<button class="btn" data-act="bank-file" data-arg="${r.id}">Download bank file</button>` : ""}${wires.length && r.status !== "cancelled" ? html`<span class="say">${plural(wires.length, "wire")} to send by hand</span>` : ""}</div></details>`;
}
function paymentsView(arg) {
  const p = desk.plan(ui.buffer, ui.pins, ui.discounts), runs = Object.values(desk.s.runs).reverse(), prep = acting() && can("payments.prepare"), holds = {}, groups = [];
  for (const b of desk.openBills()) if (b.hold) holds[b.id] = b.hold;
  for (const d of p.runs) { const rows = p.rows.filter(r => r.date === d); if (rows.length) groups.push([d, rows]); }
  const rest = p.rows.filter(r => !r.date), max = Math.max(8000000, D.master.policy.cash_buffer_cents);
  const row = r => { const b = desk.s.bills[r.id], v = M().vendors[r.vendor]; return html`<tr><td><b>${v ? v.name : r.vendor}</b></td><td class="num">${desk.s.items[r.id] ? html`<a href="#doc/${r.id}">${billNo(b)}</a>` : billNo(b)}</td><td>${day(r.due)}</td><td class="r num">${fmt(r.pay)}</td><td class="r num">${r.discount ? cents(r.discount) : ""}</td><td class="why">${r.why === "held" ? html`<a href="#vendors/${r.vendor}">${holds[r.id]}</a>` : WHY[r.why](r)}</td>
    <td>${["held", "credit", "later"].includes(r.why) ? "" : html`<select id="pin-${r.id}" data-change="pin" data-arg="${r.id}" aria-label="Payment day for ${billNo(b)}"><option value="">${ui.pins[r.id] ? "Automatic" : r.date ? day(r.date) : "Automatic"}</option>${p.runs.filter(d => !v.bank_from || d >= v.bank_from).map(d => html`<option value="${d}" ${ui.pins[r.id] === d ? "selected" : ""}>${day(d)}</option>`)}<option value="skip" ${ui.pins[r.id] === "skip" ? "selected" : ""}>Leave out</option></select>`}</td></tr>`; };
  const changed = ui.buffer !== null || !ui.discounts || Object.keys(ui.pins).length;
  return { title: "Payments", main: html`<div class="page-scroll" data-scroll="p"><div class="wrap"><h1>Payments</h1>
    ${runs.length ? html`<section class="runs">${runs.map((r, i) => runCard(r, arg ? r.id === arg : i === 0 && ["prepared", "released"].includes(r.status)))}</section>` : ""}
    <section class="cash"><dl><div><dt>Discounts taken</dt><dd class="num">${fmt(p.saved)}</dd></div><div><dt>Discounts missed</dt><dd class="num">${fmt(p.missed)}</dd></div><div><dt>Late fees</dt><dd class="num">${fmt(p.late)}</dd></div>${p.short ? html`<div class="bad"><dt>Short of the reserve</dt><dd class="num">${fmt(p.short)}</dd></div>` : ""}</dl>${chart(p)}
      <div class="controls"><label for="buf">Cash reserve</label><input id="buf" type="range" min="0" max="${max}" step="250000" value="${p.buffer}" data-change="buffer" aria-valuetext="${fmt(p.buffer)}"><output class="num" for="buf">${fmt(p.buffer).replace(/\.00$/, "")}</output><label class="tick"><input id="disc" type="checkbox" data-change="discounts" ${ui.discounts ? "checked" : ""}> Take discounts</label>${changed ? html`<button class="link" data-act="plan-reset">Back to policy</button>` : ""}</div></section>
    <div class="wide"><table class="plan"><thead><tr><th>Vendor</th><th>Bill</th><th>Due</th><th class="r">Pays</th><th class="r">Saves</th><th>Why this day</th><th>Pay on</th></tr></thead>
    ${groups.map(([d, rows], i) => html`<tbody><tr class="g"><th colspan="3" scope="rowgroup">${day(d, 1)}</th><td class="r num">${fmt(rows.reduce((a, r) => a + r.pay, 0))}</td><td colspan="3" class="r">${prep ? html`<button class="btn ${i ? "" : "go"}" data-act="prepare" data-arg="${d}">Prepare ${plural(rows.length, "bill")}</button>` : ""}</td></tr>${rows.map(row)}</tbody>`)}
    ${rest.length ? html`<tbody><tr class="g"><th colspan="7" scope="rowgroup">Not planned</th></tr>${rest.map(row)}</tbody>` : ""}</table></div>${p.rows.length ? "" : html`<p class="empty">No open bills.</p>`}</div></div>` };
}
function download(name, text, type) { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000); }
Object.assign(ACTS, {
  prepare(d) { const ids = desk.plan(ui.buffer, ui.pins, ui.discounts).rows.filter(r => r.date === d).map(r => r.id), r = attempt(() => desk.prepare(person(), d, ids)); if (r) { audit("payments.prepare", r.id, fmt(r.total)); save(); toast(`${r.id} prepared. Someone else releases it.`); go("payments/" + r.id); $(".page-scroll").scrollTop = 0; } },
  "release-run"(id) { if (attempt(() => desk.releaseRun(person(), id))) { audit("payments.release", id, fmt(desk.s.runs[id].total)); save(); toast(`${id} released.`); } render(); },
  "cancel-run"(id) { if (attempt(() => desk.cancel(person(), id))) { audit("payments.cancel", id); save(); toast(`${id} cancelled. Its bills are open again.`); } render(); },
  "bank-file"(id) { const t = attempt(() => desk.file(id)); if (t) { audit("payments.file", id); save(); download(id + ".ach", t, "text/plain"); } },
  "plan-reset"() { ui.buffer = null; ui.pins = {}; ui.discounts = true; save(); render(); }
});
FORMS["confirm-run"] = v => { if (attempt(() => desk.confirm(person(), v.id, v.ref))) { audit("payments.confirm", v.id, v.ref); save(); toast(`${v.id} is paid.`); } render(); };
Object.assign(CHANGES, {
  buffer: v => { ui.buffer = +v; save(); render(); }, discounts: v => { ui.discounts = v; save(); render(); },
  pin: (v, id) => { if (v) ui.pins[id] = v; else delete ui.pins[id]; save(); render(); }
});

/* ---------- vendors ---------- */
const LIVE_CASE = c => ["open", "called"].includes(c.status);
function caseBox(c) {
  const v = M().vendors[c.vendor], why = acting() ? (c.status === "called" ? desk.decideBlock(c.id, person()) : null) : `${me().role}s can read, not change.`, refusing = ask && ask.kind === "refuse";
  return html`<section class="case"><h2>${c.id}: ${{ open: "account change to verify", called: "waiting for a second person", verified: "account changed", refused: "account refused" }[c.status]}</h2>
    <dl class="two"><div><dt>On file</dt><dd class="num">${c.old}</dd></div><div><dt>On the invoice</dt><dd class="num">${c.account}</dd></div><div><dt>Documents</dt><dd>${c.docs.map((d, i) => html`${i ? ", " : ""}<a href="#doc/${d}">${d}</a>`)}</dd></div></dl>
    <ul class="evid">${c.evidence.map(e => html`<li class="${e.bad ? "bad" : e.id === "owed" ? "plain" : ""}">${e.text}</li>`)}</ul>
    ${c.status === "open" ? why ? html`<p class="say">${why}</p>` : html`<form data-form="call" class="callform"><input type="hidden" name="id" value="${c.id}"><p>Call ${v.contact}, <b class="num">${v.phone}</b></p>
      <fieldset><legend>They say</legend>${[["confirmed", "It's our new account"], ["denied", "It isn't ours"], ["no_answer", "No answer"]].map(([k, l]) => html`<label><input type="radio" name="outcome" value="${k}" required> ${l}</label>`)}</fieldset>
      <label for="spoke">Spoke to</label><input id="spoke" name="spoke" maxlength="120" autocomplete="off"><label for="cref">Call reference</label><input id="cref" name="ref" maxlength="80" autocomplete="off"><button class="btn go">Save the call</button></form>` : ""}
    ${c.status === "called" ? html`${why ? html`<p class="say">${why}</p>` : ""}${refusing ? html`<form data-form="refuse" class="reason"><input type="hidden" name="id" value="${c.id}"><label for="why">Why refuse it?</label><div><input id="why" name="reason" required maxlength="300" autocomplete="off"><button class="btn go">Refuse</button><button type="button" class="btn" data-act="cancel-ask">Cancel</button></div></form>` : html`<div class="acts"><button class="btn" data-act="ask-refuse" ${why ? "disabled" : ""}>Refuse</button><button class="btn go" data-act="agree" data-arg="${c.id}" ${why ? "disabled" : ""}>Change the account</button></div>`}` : ""}
    <ol class="trail">${c.log.map(e => html`<li><b>${first(e.who)}</b> ${e.action}${e.detail ? html` <span>${e.detail}</span>` : ""}</li>`)}</ol></section>`;
}
function vendorsView(arg) {
  const all = Object.entries(M().vendors), cases = Object.values(desk.s.cases), live = id => cases.some(c => c.vendor === id && LIVE_CASE(c)), docsOf = id => desk.items.filter(x => desk.vendorOf(x) === id);
  const id = M().vendors[arg] ? arg : (all.find(([k]) => live(k)) || all[0])[0], v = M().vendors[id], bills = Object.values(desk.s.bills).filter(b => b.vendor === id && b.status !== "paid"), sp = (SV.spend || {})[id], docs = docsOf(id);
  const rows = [["Contact", `${v.contact}, ${v.phone}`], ["Mail domain", v.domain], ["Tax ID", v.tax_id], ["Terms", `Net ${v.terms}` + (v.discount ? `, ${v.discount.bps / 100}% off within ${v.discount.days} days` : "")], ["Purchase order", v.requires_po ? "Required" : "Not required"], ["Account", `${v.gl} ${M().gl[v.gl]}`], ["Usual bill", sp ? `${fmt(sp.low)} to ${fmt(sp.high)}` : "No history"], ["Pays to", v.bank + (v.bank_from ? `, from ${day(v.bank_from)}` : "")]];
  return { title: arg ? v.name : "Vendors", main: html`<div class="split"><nav class="list pick" data-scroll="v" aria-label="Vendors"><ul>${all.map(([k, x]) => { const n = docsOf(k).filter(d => d.status === "exception").length; return html`<li><a href="#vendors/${k}" ${k === id ? html`aria-current="true"` : ""}><span class="v">${x.name}</span><span class="s w">${live(k) ? "Bank change" : x.status === "blocked" ? "On hold" : n ? plural(n, "problem") : ""}</span></a></li>`; })}</ul></nav>
    <div class="page-scroll" data-scroll="${"v" + id}"><div class="wrap narrow"><a class="back" href="#vendors">Vendors</a><h1>${v.name}</h1>${v.status === "blocked" ? html`<p class="warn">${v.block_reason}</p>` : ""}${cases.filter(c => c.vendor === id).reverse().map(caseBox)}
    <dl class="facts">${rows.map(([k, x]) => html`<div><dt>${k}</dt><dd>${x}</dd></div>`)}</dl>
    ${bills.length ? html`<h2>Open bills</h2><div class="wide"><table><thead><tr><th>Bill</th><th>Due</th><th class="r">Amount</th><th>Payment</th></tr></thead><tbody>${bills.map(b => html`<tr><td class="num">${b.number}</td><td>${day(b.due)}</td><td class="r num">${fmt(b.cents, b.currency)}</td><td>${b.run ? html`<a href="#payments/${b.run}">${b.run}</a>` : "Not in a run"}</td></tr>`)}</tbody></table></div>` : ""}
    ${docs.length ? html`<h2>Documents</h2><div class="wide"><table><thead><tr><th>Document</th><th>Invoice</th><th>Date</th><th class="r">Amount</th><th>Status</th></tr></thead><tbody>${docs.map(d => html`<tr><td><a href="#doc/${d.id}">${d.id}</a></td><td class="num">${d.ex.fields.invoice_number.value}</td><td>${day(d.ex.fields.invoice_date.value)}</td><td class="r num">${fmt(d.ex.fields.total.value, d.ex.fields.currency.value)}</td><td>${STATUS[d.status]}</td></tr>`)}</tbody></table></div>` : ""}</div></div></div>` };
}
Object.assign(ACTS, {
  "ask-refuse": () => { ask = { kind: "refuse" }; render(); $("#why").focus(); },
  agree(id) { if (attempt(() => desk.decide(id, person(), true))) { const c = desk.s.cases[id]; audit("bank.decide", id, "verified"); save(); toast(`Account changed. First payment from ${day(M().vendors[c.vendor].bank_from)}.`); } render(); }
});
Object.assign(FORMS, {
  call(v) { const c = attempt(() => desk.call(v.id, person(), v.outcome, v.spoke, v.ref)); if (c) { audit("bank.call", v.id, E.OUTCOMES[v.outcome]); save(); toast(c.status === "called" ? "Saved. A second person decides now." : c.status === "refused" ? "Account refused. Every document that asks for it is stopped." : "Saved. Try again later."); render(); } },
  refuse(v) { if (attempt(() => desk.decide(v.id, person(), false, v.reason))) { ask = null; audit("bank.decide", v.id, "refused"); save(); toast("Account refused."); } render(); }
});

/* ---------- orders ---------- */
function ordersView(arg) {
  const all = Object.entries(M().pos), waits = k => desk.items.filter(x => x.waiting && x.waiting.po === k), due = p => p.status === "open" && p.lines.some(l => l.received < l.qty);
  const id = M().pos[arg] ? arg : (all.find(([k]) => waits(k).length) || all.find(([, p]) => due(p)) || all[0])[0], p = M().pos[id], docs = desk.items.filter(x => x.ex.fields.po_number.value === id), cur = M().vendors[p.vendor].currency, rec = acting() && due(p);
  return { title: arg ? id : "Orders", main: html`<div class="split"><nav class="list pick" data-scroll="o" aria-label="Orders"><ul>${all.map(([k, x]) => html`<li><a href="#orders/${k}" ${k === id ? html`aria-current="true"` : ""}><span class="v">${k}</span><span class="s w">${waits(k).length ? "Bill waiting" : x.status !== "open" ? "Closed" : due(x) ? "Not all arrived" : "Arrived"}</span><span class="s">${M().vendors[x.vendor].name}</span></a></li>`)}</ul></nav>
    <div class="page-scroll" data-scroll="${"o" + id}"><div class="wrap narrow"><a class="back" href="#orders">Orders</a><h1>${id}</h1><p class="sub"><a href="#vendors/${p.vendor}">${M().vendors[p.vendor].name}</a>${p.status !== "open" ? `, closed ${day(p.closed_on)}` : ""}</p>
    ${waits(id).map(x => html`<p class="warn"><a href="#doc/${x.id}">${x.id}</a> is paid once ${Object.entries(x.waiting.need).map(([s, n]) => `${n} of ${s}`).join(", ")} have arrived.</p>`)}
    <form data-form="delivery"><input type="hidden" name="po" value="${id}"><div class="wide"><table><thead><tr><th>Item</th><th></th><th class="r">Price</th><th class="r">Ordered</th><th class="r">Received</th><th class="r">Billed</th>${rec ? html`<th class="r">Arrived now</th>` : ""}</tr></thead><tbody>${p.lines.map(l => html`<tr><td class="num">${l.sku}</td><td>${l.desc}</td><td class="r num">${fmt(l.price, cur)}</td><td class="r num">${l.qty}</td><td class="r num">${l.received}</td><td class="r num">${l.billed + docs.filter(d => ["needs_approval", "approved", "posted"].includes(d.status)).reduce((a, d) => a + desk.summary(d).lines.filter(x => x.sku === l.sku).reduce((n, x) => n + x.qty, 0), 0)}</td>${rec ? html`<td class="r">${l.received < l.qty ? html`<input class="qty" id="q-${l.sku}" name="${l.sku}" type="number" min="0" max="${l.qty - l.received}" step="1" placeholder="${l.qty - l.received}" aria-label="${l.sku} arrived now">` : ""}</td>` : ""}</tr>`)}</tbody></table></div>
    ${rec ? html`<div class="acts"><label for="dn">Delivery note</label><input id="dn" name="ref" required maxlength="80" autocomplete="off"><button class="btn go">Record delivery</button></div>` : ""}</form>
    ${(p.deliveries || []).length ? html`<h2>Deliveries</h2><ol class="trail">${p.deliveries.map(d => html`<li><b>${first(d.by)}</b> ${d.qty} × ${d.sku} <span>${d.ref}</span></li>`)}</ol>` : ""}
    ${docs.length ? html`<h2>Bills</h2><div class="wide"><table><tbody>${docs.map(d => html`<tr><td><a href="#doc/${d.id}">${d.id}</a></td><td class="num">${d.ex.fields.invoice_number.value}</td><td class="r num">${fmt(d.ex.fields.total.value, cur)}</td><td>${STATUS[d.status]}</td></tr>`)}</tbody></table></div>` : ""}</div></div></div>` };
}
FORMS.delivery = v => {
  const { po, ref, ...qty } = v, moved = [];
  const got = Object.entries(qty).filter(([, n]) => +n > 0);
  if (!got.length) return toast("Enter how many arrived.", { bad: true });
  const before = JSON.stringify(desk.s);
  if (!attempt(() => { for (const [sku, n] of got) moved.push(...desk.receive(po, person(), sku, +n, ref)); })) { desk.s = JSON.parse(before); save(); return; }
  audit("delivery.recorded", po, got.map(([k, n]) => `${n} × ${k}`).join(", ") + ", " + ref); save();
  toast(moved.length ? `Delivery recorded. ${moved.map(i => `${i.id}: ${STATUS[i.status].toLowerCase()}`).join(", ")}.` : "Delivery recorded."); render();
};
