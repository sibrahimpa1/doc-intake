/* The overview: what came in, what the checks caught, and what needs a person. */
const KINDS = [["Risk", /^(dup_|bank_|vendor_|injection|split)/], ["Orders", /^po_/], ["Amounts and tax", /^(math|tax_rate|currency)/], ["Dates", /^(date_|period_)/], ["Reading", /./]];
const kindOf = it => KINDS.find(([, re]) => re.test(desk.open(it)[0].id))[0];
const niceTop = v => { const p = 10 ** Math.floor(Math.log10(Math.max(v, 1))); return [1, 1.5, 2, 3, 4, 5, 6, 8, 10].map(n => n * p).find(n => n >= v); };

/* Bills by the day they arrived. */
function arrivals(w) {
  const bills = desk.items.filter(x => !R.NOT_BILLS.includes(x.ex.doc_type)), days = {}, H = 232, L = 46, B = 26, T = 8;
  for (const it of bills) {
    const d = desk.doc[it.id].received_at.slice(0, 10), k = ["posted", "approved"].includes(it.status) ? "done" : it.status === "rejected" ? "off" : "open";
    (days[d] = days[d] || { done: 0, open: 0, off: 0, n: 0 })[k] += usd(it); days[d].n++;
  }
  const xs = Object.entries(days).sort((a, b) => a[0] < b[0] ? -1 : 1), top = niceTop(Math.max(...xs.map(([, d]) => d.done + d.open + d.off))), step = (w - L) / xs.length, bw = Math.min(34, step * .56), y = v => T + (1 - v / top) * (H - T - B), every = Math.ceil(46 / step);
  return html`<svg class="chart" viewBox="0 0 ${w} ${H}" role="img" aria-label="Bills received by day"><defs><linearGradient id="done" x1="0" x2="0" y1="0" y2="1"><stop stop-color="#fcc63a"/><stop offset="1" stop-color="#f59e0b"/></linearGradient></defs>
    ${[0, .5, 1].map(f => html`<path class="g" d="M${L} ${y(top * f)}H${w}"/><text x="${L - 10}" y="${y(top * f) + 4}" text-anchor="end">${short$(top * f)}</text>`)}
    ${xs.map(([d, v], i) => { const x = L + step * i + (step - bw) / 2; let at = 0; const parts = [["done", "c-done"], ["open", "c-open"], ["off", "c-off"]].filter(([k]) => v[k]);
      return html`${parts.map(([k, c], j) => { const y0 = y(at), y1 = y(at += v[k]), h = Math.max(2, y0 - y1 - (j ? 2 : 0)); return html`<rect class="${c}" x="${x}" y="${y1}" width="${bw}" height="${h}" rx="${Math.min(5, h / 2)}"/>`; })}
        <rect class="hot" tabindex="0" x="${L + step * i}" y="${T}" width="${step}" height="${H - T - B}" rx="10" data-tip="${[day(d, 1), plural(v.n, "bill"), v.done && `Cleared ${fmt(v.done)}`, v.open && `Needs a person ${fmt(v.open)}`, v.off && `Rejected ${fmt(v.off)}`].filter(Boolean).join("\n")}"/>${i % every ? "" : html`<text x="${L + step * i + step / 2}" y="${H - 6}" text-anchor="middle">${day(d)}</text>`}`; })}</svg>`;
}
function homeView() {
  const by = s => desk.items.filter(x => x.status === s), bad = by("exception"), wait = by("needs_approval"), posted = by("posted"), alone = posted.filter(x => x.approved_by === "auto").length;
  const mine = desk.items.filter(x => inFilter(x, "mine")).sort((a, b) => usd(b) - usd(a)), next = mine[0], p = desk.plan(ui.buffer, ui.pins, ui.discounts), days = p.runs.map(d => [d, p.rows.filter(r => r.date === d)]).filter(([, r]) => r.length);
  const kinds = KINDS.map(([k]) => [k, bad.filter(x => kindOf(x) === k)]).filter(([, xs]) => xs.length).sort((a, b) => b[1].length - a[1].length), most = Math.max(1, ...kinds.map(([, xs]) => xs.length));
  const why = x => x.status === "exception" ? desk.open(x)[0].title : `Waits for ${first(x.approver)}`;
  const kpi = (href, label, c, n, note, tone) => html`<a class="card kpi" href="#${href}"><span class="label"><span class="dot" style="--c:var(${c})"></span>${label}</span><span class="row"><span class="big">${n}</span>${badge(note, tone)}</span></a>`;
  return { title: "Overview", after() { const el = $("#arrivals"); if (el) el.innerHTML = arrivals(Math.max(300, el.clientWidth)); }, main: html`${head("Overview", day(M().policy.today, 1), html`<a class="btn go" href="#queue">${icon("file-search")}Review</a>`)}
    <div class="grid g-top"><section class="card hero">${next ? html`${badge(next.status === "exception" ? "Largest problem" : "Largest approval")}<h2>${next.ex.fields.vendor_name.value || next.id}</h2><p>${why(next)}</p><p class="big">${fmt(next.ex.fields.total.value, next.ex.fields.currency.value)}</p><a class="btn" href="#doc/${next.id}">Open ${next.id}${icon("arrow-right")}</a>` :
      days.length ? html`${badge("Next payment day")}<h2>${day(days[0][0], 1)}</h2><p>${plural(days[0][1].length, "bill")}</p><p class="big">${fmt(sum(days[0][1], r => r.pay))}</p><a class="btn" href="#payments">Open the plan${icon("arrow-right")}</a>` : html`${badge("All clear")}<h2>Nothing needs you</h2>`}</section>
      <div class="grid g2 kpis">${kpi("queue/problems", "Problems", "--bad", bad.length, `${short$(sum(bad, usd))} held`, "bad")}${kpi("queue/approve", "To approve", "--line-a", wait.length, short$(sum(wait, usd)), "warn")}
        ${kpi("settings/ledger", "Posted", "--good", posted.length, `${alone} without a touch`, "good")}${kpi("payments", "Early-payment discounts", "--a2", fmt(p.saved), days.length ? `next run ${day(days[0][0])}` : "no run planned")}</div></div>
    <div class="grid g-side"><section class="card"><div class="card-head">${chip("receipt", "Bills received")}<div class="legend end"><span><i class="dot" style="--c:#f7ab1c"></i>Cleared</span><span><i class="dot" style="--c:#b45309"></i>Needs a person</span></div></div><div id="arrivals"></div></section>
      <section class="card"><div class="card-head">${chip("shield-alert", "Caught by the checks")}</div>${kinds.length ? html`<div class="kinds">${kinds.map(([k, xs]) => html`<div><div class="t"><b>${k}</b><span class="num">${xs.length} · ${short$(sum(xs, usd))}</span></div><div class="bar"><i style="width:${xs.length / most * 100}%"></i></div></div>`)}</div>` : empty("No open problems")}</section></div>
    <div class="grid g-side top"><section class="card flush"><div class="card-head">${chip("list-checks", "Needs you")}<span class="muted small">${mine.length}</span><a class="btn sm end" href="#queue/mine">See all</a></div>${mine.length ? html`<div class="list">${mine.slice(0, 5).map(x => html`<a class="row" href="#doc/${x.id}">${avatar(x.ex.fields.vendor_name.value, "sq")}<span class="fill"><b>${x.ex.fields.vendor_name.value || x.id}</b><span class="sub clip">${why(x)}</span></span><b class="num">${fmt(x.ex.fields.total.value, x.ex.fields.currency.value)}</b>${icon("chevron-right")}</a>`)}</div>` : empty("Nothing needs you")}</section>
      <section class="card flush"><div class="card-head">${chip("calendar-days", "Payment days")}<a class="btn sm end" href="#payments">Plan</a></div>${days.length ? html`<div class="list">${days.slice(0, 5).map(([d, rows]) => html`<a class="row" href="#payments"><span class="day">${day(d).split(" ")[0]}<b>${day(d).split(" ")[1]}</b></span><span class="fill"><b class="num">${fmt(sum(rows, r => r.pay))}</b><span class="sub">${plural(rows.length, "bill")}</span></span>${sum(rows, r => r.discount) ? badge(`saves ${money0(sum(rows, r => r.discount))}`, "good") : ""}</a>`)}</div>` : empty("No open bills")}</section></div>` };
}
