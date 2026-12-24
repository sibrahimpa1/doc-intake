/* Payments, vendors with their bank changes, and orders with their deliveries. */
const billNo = b => b.number || b.id;

/* ---------- payments ---------- */
const WHY = {
  due: () => "Last payment day before it's due", late: () => "Already late", cash: r => r.late ? "Waits for cash, pays late" : "Waits for cash", later: () => "Account too new",
  discount: r => `${r.disc_bps / 100}% off for paying early`, pinned: () => "Your choice", skipped: () => "Left out",
  no_cash: r => `${r.disc_bps / 100}% off needs more cash`, costs: r => `${r.disc_bps / 100}% off isn't worth it`, credit: () => "Comes off the next payment"
};
/* Cash after each day, with the reserve it has to stay above. The balance holds between events, so the line has steps. */
function cashChart(p, W) {
  const H = 250, L = 46, T = 12, B = 26, xs = p.curve, t0 = Date.parse(xs[0].date), t1 = Date.parse(xs[xs.length - 1].date), top = niceTop(Math.max(...xs.map(c => c.cents), p.buffer)), low = Math.min(0, ...xs.map(c => c.cents));
  const x = d => L + (Date.parse(d) - t0) / (t1 - t0) * (W - L - 6), y = c => T + (top - c) / (top - low) * (H - T - B), paid = {};
  for (const r of p.rows) if (r.date) paid[r.date] = (paid[r.date] || 0) + r.pay;
  let path = `M${x(xs[0].date)} ${y(xs[0].cents)}`;
  for (let i = 1; i < xs.length; i++) path += `H${x(xs[i].date).toFixed(1)}V${y(xs[i].cents).toFixed(1)}`;
  const base = y(Math.max(0, low)), lx = x(p.lowest.date), ly = y(p.lowest.cents), left = lx > W - 90, every = W < 460 ? 3 : W < 760 ? 2 : 1;
  return html`<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Cash by day. Lowest ${fmt(p.lowest.cents)} on ${day(p.lowest.date)}, reserve ${fmt(p.buffer)}."><defs><linearGradient id="cash" x1="0" x2="0" y1="0" y2="1"><stop stop-color="#fbbf24" stop-opacity=".5"/><stop offset="1" stop-color="#fbbf24" stop-opacity="0"/></linearGradient></defs>
    ${[0, .5, 1].map(f => html`<path class="g" d="M${L} ${y(top * f)}H${W}"/><text x="${L - 10}" y="${y(top * f) + 4}" text-anchor="end">${short$(top * f)}</text>`)}
    <path class="area" d="${path}V${base}H${x(xs[0].date)}Z"/><line class="res" x1="${L}" x2="${W}" y1="${y(p.buffer)}" y2="${y(p.buffer)}"/><path class="line" d="${path}"/>
    ${xs.map((c, i) => { const a = i ? (x(xs[i - 1].date) + x(c.date)) / 2 : x(c.date) - 4, b = i < xs.length - 1 ? (x(c.date) + x(xs[i + 1].date)) / 2 : x(c.date) + 6; return html`<rect class="hot" tabindex="0" x="${a}" y="${T}" width="${b - a}" height="${H - T - B}" rx="8" data-tip="${[day(c.date, 1), `Cash ${fmt(c.cents)}`, paid[c.date] && `Pays ${fmt(paid[c.date])}`].filter(Boolean).join("\n")}"/>`; })}
    <circle class="pt" cx="${lx}" cy="${ly}" r="6.5"/><text x="${lx + (left ? -12 : 12)}" y="${ly + (ly > y(p.buffer) - 26 && ly < y(p.buffer) ? -12 : ly > H - B - 24 ? -12 : 20)}" text-anchor="${left ? "end" : "start"}" class="halo">Lowest ${fmt(p.lowest.cents)}</text>
    ${p.runs.map((d, i) => i % every ? "" : html`<text x="${x(d)}" y="${H - 6}" text-anchor="${x(d) > W - 24 ? "end" : "middle"}">${day(d)}</text>`)}</svg>`;
}
function runCard(r, open) {
  const why = r.status === "prepared" && acting() ? desk.releaseBlock(person(), r.id) : null, wires = r.payments.filter(p => p.method === "wire"), prep = acting() && can("payments.prepare"), at = ["prepared", "released", "paid"].indexOf(r.status);
  const steps = r.status === "cancelled" ? badge("Cancelled") : html`<span class="steps">${[["Prepared", first(r.by)], ["Released", first(r.released_by || "")], ["Paid", r.bank_ref]].map(([l, w], i) => html`${i ? html`<i></i>` : ""}<span class="${i <= at ? "on" : ""}">${l}${i <= at && w ? html`<span class="muted small">${w}</span>` : ""}</span>`)}</span>`;
  return html`<details class="card flush run" ${open ? "open" : ""}><summary class="card-head">${chip("banknote", r.id)}<b class="num">${fmt(r.total)}</b><span class="muted">${day(r.date, 1)}</span><span class="end">${steps}</span>${icon("chevron-right")}</summary><div style="margin:0">
    <div class="scroll"><table><thead><tr><th>Vendor</th><th>Bills</th><th class="r">Pays</th></tr></thead><tbody>${r.payments.map(p => html`<tr><td><b>${M().vendors[p.vendor].name}</b><span class="sub">${p.method === "wire" ? "Wire, account" : "Account"} ending ${p.account.slice(-4)}</span></td><td>${p.bills.map((b, i) => html`${i ? ", " : ""}${billNo(desk.s.bills[b.id])}`)}</td><td class="r"><b>${fmt(p.cents)}</b></td></tr>`)}</tbody></table></div>
    <div class="card-foot">${wires.length && r.status !== "cancelled" ? badge(`${plural(wires.length, "wire")} to send by hand`, "warn") : ""}${why ? html`<span class="say">${why}</span>` : ""}<div class="acts end">${r.status === "prepared" ? html`${prep ? html`<button class="btn" data-act="cancel-run" data-arg="${r.id}">Cancel run</button>` : ""}<button class="btn go" data-act="release-run" data-arg="${r.id}" ${why || !acting() ? "disabled" : ""}>Release</button>` :
      r.status === "released" ? html`${can("payments.release") ? html`<button class="btn" data-act="bank-file" data-arg="${r.id}">${icon("download")}Bank file</button>` : ""}${prep ? html`<form data-form="confirm-run"><input type="hidden" name="id" value="${r.id}"><input id="br-${r.id}" name="ref" required maxlength="80" autocomplete="off" placeholder="Bank confirmation" aria-label="Bank confirmation" style="width:190px"><button class="btn go">Mark as paid</button></form>` : ""}` :
        r.status === "paid" && can("payments.release") ? html`<button class="btn" data-act="bank-file" data-arg="${r.id}">${icon("download")}Bank file</button>` : ""}</div></div></div></details>`;
}
const payees = rows => Object.entries(rows.reduce((a, r) => ({ ...a, [r.vendor]: (a[r.vendor] || 0) + r.pay }), {})).sort((a, b) => b[1] - a[1]);
const WHY_TONE = { discount: "good", late: "bad", cash: "warn", held: "bad", no_cash: "warn", pinned: "warn" };
function paymentsView(arg) {
  const p = desk.plan(ui.buffer, ui.pins, ui.discounts), runs = Object.values(desk.s.runs).reverse(), prep = acting() && can("payments.prepare"), live = r => ["prepared", "released"].includes(r.status), holds = {}, groups = [];
  for (const b of desk.openBills()) if (b.hold) holds[b.id] = b.hold;
  for (const d of p.runs) { const rows = p.rows.filter(r => r.date === d); if (rows.length) groups.push([d, rows]); }
  const rest = p.rows.filter(r => !r.date), max = Math.max(8000000, D.master.policy.cash_buffer_cents, p.buffer), next = groups[0], pays = rows => sum(rows, r => r.pay);
  const row = r => { const b = desk.s.bills[r.id], v = M().vendors[r.vendor], no = desk.s.items[r.id] ? html`<a href="#doc/${r.id}">${billNo(b)}</a>` : billNo(b); return html`<tr><td><b>${v ? v.name : r.vendor}</b><span class="sub">${no}</span></td><td class="r"><b>${fmt(r.pay)}</b>${r.discount ? html`<span class="sub">saves ${fmt(r.discount)}</span>` : ""}</td><td class="due nw muted">${day(r.due)}</td><td class="why">${r.why === "held" ? html`<a class="badge bad" href="#vendors/${r.vendor}">${holds[r.id]}</a>` : badge(WHY[r.why](r), WHY_TONE[r.why] || "")}</td>
    <td>${["held", "credit", "later"].includes(r.why) ? "" : html`<select id="pin-${r.id}" data-change="pin" data-arg="${r.id}" aria-label="Payment day for ${billNo(b)}"><option value="">${ui.pins[r.id] ? "Automatic" : r.date ? day(r.date) : "Automatic"}</option>${p.runs.filter(d => !v.bank_from || d >= v.bank_from).map(d => html`<option value="${d}" ${ui.pins[r.id] === d ? "selected" : ""}>${day(d)}</option>`)}<option value="skip" ${ui.pins[r.id] === "skip" ? "selected" : ""}>Leave out</option></select>`}</td></tr>`; };
  const changed = ui.buffer !== null || !ui.discounts || Object.keys(ui.pins).length, stat = (l, v, c) => html`<div class="card kpi"><span class="label"><span class="dot" style="--c:var(${c})"></span>${l}</span><span class="big">${v}</span></div>`;
  const table = (t, rows, right) => html`<section class="card flush payday"><div class="card-head">${t}${right || ""}</div><div class="scroll"><table class="plan"><thead><tr><th>Vendor</th><th class="r">Pays</th><th>Due</th><th>Why this day</th><th>Pay on</th></tr></thead><tbody>${rows.map(row)}</tbody></table></div></section>`;
  return { title: "Payments", after() { const el = $("#cashflow"); el.innerHTML = cashChart(p, Math.max(300, el.clientWidth)); }, main: html`${head("Payments", "", changed ? html`<button class="btn" data-act="plan-reset">${icon("rotate-ccw")}Back to policy</button>` : "")}
    ${runs.filter(live).map((r, i) => runCard(r, arg ? r.id === arg : !i))}
    <div class="grid g-side"><section class="card"><div class="card-head">${chip("landmark", "Cash forecast")}${p.short ? badge(`${fmt(p.short)} short of the reserve`, "bad") : badge("Stays above the reserve", "good")}</div><div id="cashflow"></div>
      <div class="reserve"><label for="buf">Cash reserve</label><input id="buf" type="range" min="0" max="${max}" step="250000" value="${p.buffer}" style="--at:${p.buffer / max * 100}%" data-change="buffer" aria-valuetext="${fmt(p.buffer)}"><output class="num r" for="buf">${money0(p.buffer)}</output><label class="tick"><input id="disc" type="checkbox" data-change="discounts" ${ui.discounts ? "checked" : ""}> Take discounts</label></div></section>
      <section class="card hero">${next ? html`${badge("Next payment day")}<h2>${day(next[0], 1)}</h2><p>${plural(next[1].length, "bill")}${sum(next[1], r => r.discount) ? `, saves ${fmt(sum(next[1], r => r.discount))}` : ""}</p><p class="big">${fmt(pays(next[1]))}</p><ul class="payees">${payees(next[1]).slice(0, 4).map(([v, c]) => html`<li><span class="clip">${M().vendors[v].name}</span><b class="num">${fmt(c)}</b></li>`)}${payees(next[1]).length > 4 ? html`<li><span>${payees(next[1]).length - 4} more</span><b class="num">${fmt(sum(payees(next[1]).slice(4), x => x[1]))}</b></li>` : ""}</ul>${prep ? html`<button class="btn" data-act="prepare" data-arg="${next[0]}">Prepare the run${icon("arrow-right")}</button>` : ""}` : html`${badge("All clear")}<h2>No payments planned</h2>`}</section></div>
    <div class="grid g3 stats">${stat("Discounts taken", fmt(p.saved), "--good")}${stat("Discounts missed", fmt(p.missed), "--a2")}${stat("Late fees", fmt(p.late), "--bad")}</div>
    ${groups.map(([d, rows], i) => table(html`<span class="day">${day(d).split(" ")[0]}<b>${day(d).split(" ")[1]}</b></span><div><h2 class="num">${fmt(pays(rows))}</h2><span class="sub">${day(d, 1).split(",")[0]}, ${plural(rows.length, "bill")}</span></div>`, rows, prep && i ? html`<button class="btn sm end" data-act="prepare" data-arg="${d}">Prepare</button>` : ""))}
    ${rest.length ? table(chip("pause", "Not planned"), rest) : ""}${p.rows.length ? "" : html`<section class="card flush">${empty("No open bills")}</section>`}${runs.filter(r => !live(r)).map(r => runCard(r, r.id === arg))}` };
}
function download(name, text, type) { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000); }
Object.assign(ACTS, {
  prepare(d) { const ids = desk.plan(ui.buffer, ui.pins, ui.discounts).rows.filter(r => r.date === d).map(r => r.id), r = attempt(() => desk.prepare(person(), d, ids)); if (r) { audit("payments.prepare", r.id, fmt(r.total)); save(); toast(`${r.id} prepared. Someone else releases it.`); go("payments/" + r.id); } },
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
  const at = { open: 0, called: 1, verified: 2, refused: 2 }[c.status];
  return html`<section class="card flush case"><div class="card-head">${chip("landmark", "Bank change")}<span class="muted small">${c.id}</span><span class="end">${c.status === "refused" ? badge("Refused", "bad", "ban") : c.status === "verified" ? badge("Account changed", "good", "check") : html`<span class="steps">${["Opened", "Called", "Decided"].map((l, i) => html`${i ? html`<i></i>` : ""}<span class="${i <= at ? "on" : ""}">${l}</span>`)}</span>`}</span></div><div style="padding:22px 24px">
    <div class="versus"><div class="well"><span class="lab">On file</span><b class="num">${c.old}</b></div>${icon("arrow-right")}<div class="well new"><span class="lab">On ${c.docs.map((d, i) => html`${i ? ", " : ""}<a href="#doc/${d}">${d}</a>`)}</span><b class="num">${c.account}</b></div></div>
    <ul class="evid">${c.evidence.map(e => html`<li class="${e.bad ? "bad" : e.id === "owed" ? "plain" : ""}">${icon(e.bad ? "circle-alert" : e.id === "owed" ? "clock" : "circle-check")}<span>${e.text}</span></li>`)}</ul>
    ${c.status === "open" ? why ? html`<p class="say">${why}</p>` : html`<form data-form="call" class="callform"><input type="hidden" name="id" value="${c.id}"><div class="well phone"><span class="tile">${icon("phone-call")}</span><div><b class="num">${v.phone}</b><span class="sub">${v.contact}, from the vendor file</span></div></div>
      <fieldset><legend>They say</legend>${[["confirmed", "It's our new account"], ["denied", "It isn't ours"], ["no_answer", "No answer"]].map(([k, l]) => html`<label class="opt"><input type="radio" name="outcome" value="${k}" required> ${l}</label>`)}</fieldset>
      <div class="formrow"><div><label class="lab" for="spoke">Spoke to</label><input id="spoke" name="spoke" maxlength="120" autocomplete="off"></div><div><label class="lab" for="cref">Call reference</label><input id="cref" name="ref" maxlength="80" autocomplete="off"></div><button class="btn go">Save the call</button></div></form>` : ""}
    ${c.status === "called" ? html`${why ? html`<p class="say">${why}</p>` : ""}${refusing ? html`<form data-form="refuse" class="reason"><input type="hidden" name="id" value="${c.id}"><label class="lab" for="why">Why refuse it?</label><div><input id="why" name="reason" required maxlength="300" autocomplete="off"><button class="btn go">Refuse</button><button type="button" class="btn" data-act="cancel-ask">Cancel</button></div></form>` : html`<div class="acts" style="margin-top:12px"><button class="btn go" data-act="agree" data-arg="${c.id}" ${why ? "disabled" : ""}>Change the account</button><button class="btn" data-act="ask-refuse" ${why ? "disabled" : ""}>Refuse</button></div>`}` : ""}
    <ol class="trail" style="margin-top:22px">${c.log.map(e => html`<li><b>${first(e.who)}</b> ${e.action}${e.detail ? html` <span>${e.detail}</span>` : ""}</li>`)}</ol></div></section>`;
}
const bookTabs = on => seg([["vendors", "Vendors", on === "vendors", Object.keys(M().vendors).length], ["orders", "Orders", on === "orders", Object.keys(M().pos).length]], "Vendors and orders");
const docTable = (docs, vendor) => html`<section class="card flush"><div class="card-head">${chip("file-text", vendor ? "Documents" : "Bills")}</div><div class="list">${docs.map(d => html`<a class="row" href="#doc/${d.id}"><span class="fill"><b>${d.ex.fields.invoice_number.value || d.id}</b><span class="sub">${d.id}${d.ex.fields.invoice_date.value ? `, ${day(d.ex.fields.invoice_date.value)}` : ""}</span></span>${pill(d.status)}<b class="num">${fmt(d.ex.fields.total.value, d.ex.fields.currency.value)}</b>${icon("chevron-right")}</a>`)}</div></section>`;
function vendorsView(arg) {
  const all = Object.entries(M().vendors), cases = Object.values(desk.s.cases), live = id => cases.some(c => c.vendor === id && LIVE_CASE(c)), docsOf = id => desk.items.filter(x => desk.vendorOf(x) === id);
  const id = has(M().vendors, arg) ? arg : (all.find(([k]) => live(k)) || all[0])[0], v = M().vendors[id], bills = Object.values(desk.s.bills).filter(b => b.vendor === id && b.status !== "paid"), sp = (SV.spend || {})[id], docs = docsOf(id);
  const rows = [["Contact", html`${v.contact}<span class="sub">${v.phone}</span>`], ["Mail domain", v.domain], ["Tax ID", v.tax_id], ["Terms", `Net ${v.terms}` + (v.discount ? `, ${v.discount.bps / 100}% off within ${v.discount.days} days` : "")], ["Purchase order", v.requires_po ? "Required" : "Not required"], ["Account", `${v.gl} ${M().gl[v.gl]}`], ["Usual bill", sp ? `${fmt(sp.low)} to ${fmt(sp.high)}` : "No history"], ["Pays to", v.bank + (v.bank_from ? `, from ${day(v.bank_from)}` : "")]];
  return { title: arg ? v.name : "Vendors", main: html`${head("Vendors", "", bookTabs("vendors"))}<div class="split"><nav class="card pick" data-scroll="v" aria-label="Vendors"><ul>${all.map(([k, x]) => { const n = docsOf(k).filter(d => d.status === "exception").length; return html`<li><a href="#vendors/${k}" ${k === id ? html`aria-current="true"` : ""}>${avatar(x.name, "sq")}<span class="fill"><b>${x.name}</b><span class="sub clip">${live(k) ? "Bank change" : x.status === "blocked" ? "On hold" : `Net ${x.terms}`}</span></span>${live(k) || x.status === "blocked" ? html`<span class="dot" style="--c:var(--bad)"></span>` : n ? html`<span class="badge bad" title="${plural(n, "problem")}">${n}</span>` : ""}</a></li>`; })}</ul></nav>
    <div class="stack"><section class="card"><div class="card-head" style="flex-wrap:nowrap"><a class="btn icon back" href="#vendors" aria-label="All vendors">${icon("arrow-left")}</a>${avatar(v.name, "sq")}<h2 style="font-size:20px">${v.name}</h2>${v.status === "blocked" ? html`<span class="end">${badge("On hold", "bad")}</span>` : ""}</div>${v.status === "blocked" ? html`<p class="well" style="margin-bottom:18px">${v.block_reason}</p>` : ""}<dl class="facts">${rows.map(([k, x]) => html`<div><dt>${k}</dt><dd>${x}</dd></div>`)}</dl></section>
    ${cases.filter(c => c.vendor === id).reverse().map(caseBox)}
    ${bills.length ? html`<section class="card flush"><div class="card-head">${chip("wallet", "Open bills")}<b class="num end">${fmt(sum(bills, b => b.cents), v.currency)}</b></div><div class="list">${bills.map(b => html`<div><span class="fill"><b>${b.number}</b><span class="sub">due ${day(b.due)}</span></span>${b.run ? html`<a class="badge warn" href="#payments/${b.run}">${b.run}</a>` : ""}<b class="num">${fmt(b.cents, b.currency)}</b></div>`)}</div></section>` : ""}
    ${statementCard(statements().filter(x => x.r.vendor === id))}
    ${docs.length ? docTable(docs, true) : ""}</div></div>` };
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
  const id = has(M().pos, arg) ? arg : (all.find(([k]) => waits(k).length) || all.find(([, p]) => due(p)) || all[0])[0], p = M().pos[id], docs = desk.items.filter(x => x.ex.fields.po_number.value === id), cur = M().vendors[p.vendor].currency, rec = acting() && due(p);
  const state = (k, x) => waits(k).length ? ["Bill waiting", "warn"] : x.status !== "open" ? ["Closed", ""] : due(x) ? ["Partly here", "warn"] : ["Arrived", "good"], billed = l => l.billed + sum(docs.filter(d => ["needs_approval", "approved", "posted"].includes(d.status)), d => sum(desk.summary(d).lines.filter(x => x.sku === l.sku), x => x.qty));
  return { title: arg ? id : "Orders", main: html`${head("Orders", "", bookTabs("orders"))}<div class="split"><nav class="card pick" data-scroll="o" aria-label="Orders"><ul>${all.map(([k, x]) => html`<li><a href="#orders/${k}" ${k === id ? html`aria-current="true"` : ""}><span class="tile">${icon("package")}</span><span class="fill"><b>${k}</b><span class="sub clip">${M().vendors[x.vendor].name}</span></span>${badge(...state(k, x))}</a></li>`)}</ul></nav>
    <div class="stack">${waits(id).map(x => html`<section class="card flush"><div class="prob"><span class="tile">${icon("clock")}</span><div><h3><a href="#doc/${x.id}">${x.id}</a> waits for this delivery</h3><p>${Object.entries(x.waiting.need).map(([s, n]) => `${n} of ${s}`).join(", ")} have to arrive.</p></div></div></section>`)}
    <form data-form="delivery" class="card flush"><input type="hidden" name="po" value="${id}"><div class="card-head"><a class="btn icon back" href="#orders" aria-label="All orders">${icon("arrow-left")}</a><div><h2 style="font-size:20px">${id}</h2><a class="small" href="#vendors/${p.vendor}">${M().vendors[p.vendor].name}</a></div><span class="end">${badge(...state(id, p))}</span></div>
      <div class="scroll"><table><thead><tr><th>Item</th><th class="r extra">Price</th><th>Received</th><th class="r extra">Billed</th>${rec ? html`<th class="r">Arrived now</th>` : ""}</tr></thead><tbody>${p.lines.map(l => html`<tr><td><b>${l.desc}</b><span class="sub">${l.sku}</span></td><td class="r extra">${fmt(l.price, cur)}</td><td><span class="nw">${l.received} of ${l.qty}</span><div class="bar" style="margin-top:6px"><i style="width:${Math.min(100, l.received / l.qty * 100)}%"></i></div></td><td class="r extra">${billed(l)}</td>${rec ? html`<td class="r">${l.received < l.qty ? html`<input class="qty" id="q-${l.sku}" name="${l.sku}" type="number" min="0" max="${l.qty - l.received}" step="1" placeholder="${l.qty - l.received}" aria-label="${l.sku} arrived now">` : ""}</td>` : ""}</tr>`)}</tbody></table></div>
      ${rec ? html`<div class="card-foot"><div class="acts end"><input id="dn" name="ref" required maxlength="80" autocomplete="off" placeholder="Delivery note" aria-label="Delivery note" style="width:190px"><button class="btn go">Record delivery</button></div></div>` : ""}</form>
    ${(p.deliveries || []).length ? html`<section class="card"><div class="card-head">${chip("truck", "Deliveries")}</div><ol class="trail">${p.deliveries.map(d => html`<li><b>${first(d.by)}</b> ${d.qty} × ${d.sku} <span>${d.ref}</span></li>`)}</ol></section>` : ""}
    ${docs.length ? docTable(docs) : ""}</div></div>` };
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
