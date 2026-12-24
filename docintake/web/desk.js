/* The review desk: the queue, the page, and what's on it. */
const FIELDS = [["vendor_name", "Vendor"], ["tax_id", "Tax ID"], ["invoice_number", "Invoice no."], ["invoice_date", "Invoice date"], ["due_date", "Due date"], ["po_number", "PO number"], ["currency", "Currency"], ["subtotal", "Subtotal"], ["tax", "Tax"], ["shipping", "Freight"], ["total", "Total"], ["bank_account", "Pay to"]];
const GROUPS = ["exception", "needs_approval", "approved", "on_hold", "posted", "routed", "rejected"];
const FILTERS = { mine: "For me", problems: "Problems", approve: "To approve", hold: "On hold", ready: "Ready to post", done: "Done", all: "All" };
const inFilter = (it, f) => ({
  all: true, problems: it.status === "exception", approve: it.status === "needs_approval", hold: it.status === "on_hold", ready: it.status === "approved", done: ["posted", "routed", "rejected"].includes(it.status),
  mine: !me().limit_cents ? it.status === "exception" : it.status === "needs_approval" ? !desk.approveBlock(it.id, person()) : it.status === "exception" && desk.open(it).some(c => me().can_override.includes(c.id))
}[f]);
const found = it => { const f = it.ex.fields; return !search || `${it.id} ${f.vendor_name.value} ${f.invoice_number.value} ${f.po_number.value || ""} ${cents(f.total.value)} ${cents(f.total.value).replace(/,/g, "")}`.toLowerCase().includes(search.trim().toLowerCase()); };
/* Whoever approves sees approvals first. */
const groups = () => me().limit_cents ? ["needs_approval", ...GROUPS.filter(g => g !== "needs_approval")] : GROUPS;
const visible = () => groups().flatMap(g => desk.items.filter(x => x.status === g && inFilter(x, ui.filter) && found(x)));
const acting = () => !!M().users[ui.user];
let current = null;

function tray(id, list) {
  const row = x => {
    const f = x.ex.fields, o = desk.open(x), sub = x.status === "exception" ? o[0].title + (o.length > 1 ? `, ${o.length - 1} more` : "") : x.status === "needs_approval" ? `Waits for ${first(x.approver)}` : x.waiting ? "Waiting for delivery" : x.posted_ref || STATUS[x.status];
    return html`<li><a href="#doc/${x.id}" ${x.id === id ? html`aria-current="true"` : ""}><span class="v">${f.vendor_name.value}</span><span class="num">${cents(f.total.value)}</span><span class="s">${x.id}</span><span class="s w">${sub}</span></a>${x.status === "needs_approval" ? html`<input type="checkbox" data-change="pick" data-arg="${x.id}" aria-label="Select ${x.id}" ${picked.has(x.id) ? "checked" : ""}>` : ""}</li>`;
  };
  return html`<section class="tray" aria-label="Documents"><div class="find"><input id="q" type="search" placeholder="Search" aria-label="Search vendor, number or amount" value="${search}">
    <select id="flt" data-change="filter" aria-label="Show">${Object.entries(FILTERS).map(([k, l]) => html`<option value="${k}" ${ui.filter === k ? "selected" : ""}>${l} (${desk.items.filter(x => inFilter(x, k)).length})</option>`)}</select></div>
    <div class="list" data-scroll="tray">${groups().map(g => { const xs = list.filter(x => x.status === g); return xs.length ? html`<h2>${STATUS[g]} <span>${xs.length}</span></h2><ul>${xs.map(row)}</ul>` : ""; })}
    ${list.length ? "" : html`<p class="empty">${search ? "No match." : "Nothing here."} <button class="link" data-act="show-all">Show all</button></p>`}</div></section>`;
}

/* ---------- the page ---------- */
function locate(doc, ev) {
  if (!ev) return null;
  const want = R.squash(ev).split(" ");
  for (let p = 0; p < doc.pages.length; p++) { const t = doc.pages[p].tokens; for (let i = 0; i + want.length <= t.length; i++) if (want.every((w, k) => R.squash(t[i + k].t) === w)) return { p, i, n: want.length }; }
  return null;
}
function box(page, h) { const ts = page.tokens.slice(h.i, h.i + h.n), x = Math.min(...ts.map(t => t.x)), y = Math.min(...ts.map(t => t.y)); return { x: x - 2, y: y - 1, w: Math.max(...ts.map(t => t.x + t.w)) - x + 4, h: Math.max(...ts.map(t => t.y + t.h)) - y + 2 }; }
function pageSvg(it, doc, n) {
  const pg = doc.pages[n], bad = new Set(desk.open(it).map(c => c.field)), injected = it.checks.some(c => c.id === "injection");
  const marks = FIELDS.filter(([k]) => bad.has(k) && !it.ex.fields[k].edited).map(([k]) => locate(doc, it.ex.fields[k].evidence)).filter(h => h && h.p === n).map(h => { const b = box(pg, h); return html`<rect class="badmark" x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="1.5"/>`; });
  return html`<svg class="page" viewBox="0 0 ${pg.w} ${pg.h}" role="img" aria-label="Page ${n + 1} of ${doc.file}"><rect width="${pg.w}" height="${pg.h}" fill="#fff"/>${pg.rects.map(r => html`<rect x="${r.x}" y="${r.y}" width="${r.w}" height="${r.h}" fill="${r.f}"/>`)}${marks}
    ${pg.tokens.map(t => html`<text x="${t.x}" y="${t.y + t.s}" font-size="${t.s}" font-weight="${t.b ? 700 : 400}" fill="${injected && t.s <= 6 ? "#a3261c" : t.f}" textLength="${t.w}" lengthAdjust="spacingAndGlyphs" ${t.c < M().policy.ocr_floor ? html`opacity=".4"` : ""}>${t.t}</text>`)}
    ${pg.tokens.map((t, i) => html`<rect class="hit" data-p="${n}" data-i="${i}" x="${t.x - 1}" y="${t.y - 1}" width="${t.w + 2}" height="${t.h + 1}"/>`)}</svg>`;
}
function markField(k) {
  $$(".livemark").forEach(x => x.remove());
  if (!k || !current || !$(".stage svg")) return;
  const doc = desk.doc[current], f = desk.get(current).ex.fields[k], h = f && locate(doc, f.evidence);
  if (!h) return;
  const svg = $$(".stage svg")[h.p], b = box(doc.pages[h.p], h), r = document.createElementNS("http://www.w3.org/2000/svg", "rect"), st = $(".stage");
  for (const [a, v] of Object.entries({ x: b.x, y: b.y, width: b.w, height: b.h, rx: 1.5, class: "livemark" })) r.setAttribute(a, v);
  svg.append(r);
  const y = svg.getBoundingClientRect().top - st.getBoundingClientRect().top + st.scrollTop + b.y / doc.pages[h.p].h * svg.clientHeight;
  if (st.scrollHeight > st.clientHeight && (y < st.scrollTop + 40 || y > st.scrollTop + st.clientHeight - 40)) st.scrollTo({ top: Math.max(0, y - st.clientHeight / 2) });
}
document.addEventListener("mouseover", e => { const f = e.target.closest("[data-field]"); if (f) markField(f.dataset.field); });
document.addEventListener("mouseout", e => { const f = e.target.closest("[data-field]"); if (f && !f.contains(e.relatedTarget)) markField(active); });
document.addEventListener("focusin", e => { if (e.target.dataset.change === "field" && !e.target.readOnly) { active = e.target.dataset.arg; markField(active); $(".stage").classList.add("capture"); } });
/* A click on the page fills the field that was last in focus. */
function pickWord(e) {
  if (!active || !current) return;
  const h = e.target.closest(".hit"), word = desk.doc[current].pages[+h.dataset.p].tokens[+h.dataset.i].t, inp = document.getElementById("f-" + active);
  if (!inp || inp.readOnly) return;
  if (e.shiftKey) { inp.value = (inp.value + " " + word).trim(); return inp.focus(); }
  correct(active, word);
}

/* ---------- problems and their fixes ---------- */
function fixList(it) {
  const all = desk.fixes(it.id), seen = new Set(), out = [];
  for (const [cid, opts] of Object.entries(all)) for (const o of opts) {
    const k = o.do + JSON.stringify(o.args);
    if (seen.has(k)) continue;
    seen.add(k); out.push({ ...o, cid, blocked: o.do === "override" && !me().can_override.includes(cid) });
  }
  let n = 0;
  for (const f of out) if (!f.blocked) f.n = ++n;
  return out;
}
function problems(it, fixes) {
  const open = desk.open(it), last = {};
  open.forEach((c, i) => { last[c.id] = i; });
  const items = open.map((c, i) => {
    const mine = last[c.id] === i ? fixes.filter(f => f.cid === c.id) : [], asking = ask && ask.kind === "override" && ask.cid === c.id && last[c.id] === i;
    return html`<li class="${c.level}"><h3>${c.title}</h3><p>${c.detail}</p>
      ${asking ? html`<form data-form="override" class="reason"><label for="why">Why is this fine?</label><div><input id="why" name="reason" required maxlength="300" autocomplete="off"><button class="btn go">Accept</button><button type="button" class="btn" data-act="cancel-ask">Cancel</button></div></form>` :
        mine.length ? html`<div class="fixes">${mine.map(f => f.blocked ? html`<span class="needs">${f.label}: ${whoCan(f.cid)}</span>` : html`<button class="btn" data-act="fix" data-arg="${f.n}"><kbd>${f.n}</kbd> ${f.label}</button>`)}</div>` : ""}</li>`;
  });
  const notes = it.checks.filter(c => ["credit_note", "not_a_bill", "short_paid"].includes(c.id)).map(c => html`<li class="note"><h3>${c.title}</h3><p>${c.detail}</p></li>`);
  const accepted = Object.entries(it.overrides).map(([k, v]) => html`<li class="note"><h3>${(it.checks.find(c => c.id === k) || { title: k }).title}</h3><p>Accepted by ${nameOf(v.by)}: ${v.reason}</p></li>`);
  const sig = (SV.signals || {})[it.id], odd = sig && sig.unusual && it.status === "needs_approval" ? html`<li class="note"><h3>Unusual amount</h3><p>${sig.why}. Usually ${fmt(sig.low)} to ${fmt(sig.high)}.</p></li>` : "";
  const wait = it.waiting ? html`<li class="note"><h3>Waiting for a delivery</h3><p>${Object.entries(it.waiting.need).map(([k, n]) => `${n} of ${k} received`).join(", ")} on <a href="#orders/${it.waiting.po}">${it.waiting.po}</a></p></li>` : "";
  const cases = Object.values(desk.s.cases).filter(c => c.docs.includes(it.id)).map(c => html`<li class="note"><h3><a href="#vendors/${c.vendor}">Bank change ${c.id}</a></h3><p>${{ open: "The vendor hasn't been reached yet.", called: "Confirmed by phone. A second person decides.", verified: "Verified.", refused: "Refused." }[c.status]}</p></li>`);
  const list = [...items, ...cases, wait, odd, ...accepted, ...notes].filter(Boolean);
  return list.length ? html`<ul class="probs">${list}</ul>` : "";
}
const whoCan = cid => { const u = Object.values(M().users).filter(u => u.can_override.includes(cid)).map(u => u.name.split(" ")[0]); return u.length ? `ask ${u.join(" or ")}` : "not possible"; };

function sheet(it, fixes) {
  const f = it.ex.fields, cur = f.currency.value || "USD", edit = ["exception", "needs_approval"].includes(it.status) && acting(), bad = new Set(desk.open(it).map(c => c.field));
  const match = desk.match(it.id), sug = {};
  for (const g of (SV.gl_suggestions || []).concat((SV.gl_batches || []).flatMap(b => b.changes))) if (g.doc === it.id && it.ex.lines[g.index] && desk.gl(it, it.ex.lines[g.index]) !== g.gl) sug[g.index] = g.gl;
  const fields = FIELDS.map(([k, l]) => {
    const x = f[k], v = R.MONEY.includes(k) ? cents(x.value) : x.value ?? "";
    return html`<div data-field="${k}" class="${bad.has(k) ? "bad" : ""}"><label for="f-${k}">${l}</label><input id="f-${k}" data-change="field" data-arg="${k}" value="${v}" ${edit ? "" : "readonly"} autocomplete="off" spellcheck="false" ${bad.has(k) ? html`aria-invalid="true"` : ""}>${x.edited ? html`<span class="mark">edited</span>` : (x.confidence ?? 1) < M().policy.confidence_floor ? html`<span class="mark">${Math.round(x.confidence * 100)}% sure</span>` : ""}</div>`;
  });
  const cell = (i, k, v, l) => html`<td><input id="l-${i}-${k}" data-change="line" data-arg="${i}:${k}" value="${v}" ${edit ? "" : "readonly"} aria-label="Line ${i + 1} ${l}" autocomplete="off"></td>`;
  const lines = it.ex.lines.map((l, i) => { const gl = desk.gl(it, l); return html`<tr class="${bad.has("line:" + i) ? "bad" : ""}"><td class="d" title="${l.description}">${l.description}</td>${cell(i, "qty", l.qty, "quantity")}${cell(i, "unit_price", cents(l.unit_price), "unit price")}${cell(i, "amount", cents(l.amount), "amount")}</tr>
    <tr class="gl"><td colspan="4"><select id="l-${i}-gl" data-change="line" data-arg="${i}:gl" ${edit ? "" : "disabled"} aria-label="Line ${i + 1} account">${Object.entries(M().gl).map(([c, n]) => html`<option value="${c}" ${c === gl ? "selected" : ""}>${c} ${n}</option>`)}</select>${sug[i] && edit ? html`<button class="link" data-act="use-gl" data-arg="${i}:${sug[i]}">Usually ${sug[i]}</button>` : ""}</td></tr>`; });
  return html`<section class="sheet" aria-label="Details"><header><a class="back" href="#queue">Documents</a><h1>${f.vendor_name.value}</h1><p><b class="num">${fmt(f.total.value, cur)}</b>${cur !== "USD" ? html` <span>${fmt(R.amountUsd(it.ex, M()))}</span>` : ""} <span>${STATUS[it.status]}</span>${f.due_date.value && it.ex.doc_type === "invoice" ? html` <span>due ${day(f.due_date.value)}</span>` : ""}</p></header>
    <div class="body" data-scroll="sheet">${problems(it, fixes)}
    <div class="fields">${fields}</div>
    ${lines.length ? html`<table class="lines"><thead><tr><th>Item</th><th>Qty</th><th>Price</th><th>Amount</th></tr></thead><tbody>${lines}</tbody></table>` : ""}
    ${match.length ? html`<h2><a href="#orders/${f.po_number.value}">${f.po_number.value}</a></h2><div class="wide"><table class="match"><thead><tr><th>Item</th><th>Ordered</th><th>Received</th><th>Billed before</th><th>This bill</th><th>PO price</th></tr></thead><tbody>${match.map(r => html`<tr><td>${r.sku}</td><td>${r.ordered}</td><td class="${r.billed > r.received - r.before ? "off" : ""}">${r.received}</td><td>${r.before}</td><td class="${r.billed > r.received - r.before ? "off" : ""}">${r.billed}</td><td class="${r.pay_price < r.price ? "off" : ""}">${cents(r.po_price)}</td></tr>`)}</tbody></table></div>` : ""}
    <details class="log" ${ui.log ? "open" : ""}><summary>History</summary><ol>${it.log.map(e => html`<li><b>${e.who === "system" ? e.who : e.who === "model" ? "sample reading" : first(e.who)}</b> ${e.action.replace(/_/g, " ")}${e.detail ? html` <span>${e.detail}</span>` : ""}</li>`)}</ol></details></div></section>`;
}
function deskBar(it) {
  if (picked.size) {
    const xs = [...picked].map(id => desk.get(id));
    return html`<span class="say">${plural(xs.length, "bill")}, ${fmt(xs.reduce((a, x) => a + Math.abs(R.amountUsd(x.ex, M())), 0))}</span><button class="btn" data-act="unpick">Clear</button><button class="btn go" data-act="approve">Approve ${xs.length} <kbd>A</kbd></button>`;
  }
  if (ask && ask.kind !== "override") return html`<form data-form="${ask.kind}" class="say"><label for="why">${ask.kind === "reject" ? "Reason, sent to the vendor" : "Waiting for what?"}</label><input id="why" name="reason" ${ask.kind === "reject" ? "required" : ""} maxlength="300" autocomplete="off"><button class="btn go">${ask.kind === "reject" ? "Reject" : "Hold"}</button><button type="button" class="btn" data-act="cancel-ask">Cancel</button></form>`;
  if (!acting()) return html`<span class="say">${me().role}s can read, not change.</span>`;
  const no = html`<button class="btn" data-act="ask-reject">Reject <kbd>R</kbd></button>`, hold = html`<button class="btn" data-act="ask-hold">Hold <kbd>H</kbd></button>`, back = it.before && it.before.by === person() && it.status !== "posted" ? html`<button class="btn" data-act="undo-this">Undo <kbd>U</kbd></button>` : "";
  if (it.status === "exception") return html`${back}${hold}${no}`;
  if (it.status === "needs_approval") { const why = desk.approveBlock(it.id, person()); return html`${why ? html`<span class="say">${why}</span>` : ""}${back}${hold}${no}<button class="btn go" data-act="approve" ${why ? "disabled" : ""}>Approve <kbd>A</kbd></button>`; }
  if (it.status === "approved") return html`<span class="say">${timers[it.id] ? "Posting in a few seconds." : "The ledger is offline."}</span>${back}${timers[it.id] ? "" : html`<button class="btn go" data-act="post" data-arg="${it.id}">Post</button>`}`;
  if (it.status === "on_hold") return html`${back}${no}<button class="btn ${it.waiting ? "" : "go"}" data-act="release">Release <kbd>H</kbd></button>`;
  return html`<span class="say">${it.status === "posted" ? `${M().policy.ledger}: ${it.posted_ref}` : STATUS[it.status]}</span>${back}`;
}
function deskView(arg) {
  const list = visible(), id = desk.s.items[arg] ? arg : (list[0] || desk.items[0]).id, it = desk.get(id), doc = desk.doc[id], fixes = acting() ? fixList(it) : [];
  if (current !== id) { current = id; active = null; }
  return { title: arg ? id : "", bar: deskBar(it), main: html`<div class="desk">${tray(id, list)}<section class="stage" data-scroll="${"stage" + id}" aria-label="Page"><p class="src"><span>${id}</span><span>${doc.source === "gmail" || doc.sender.includes("@") ? doc.sender : `${doc.source}, ${doc.sender}`}</span><span>${day(doc.received_at)}</span><a href="pdf/${doc.file}" target="_blank" rel="noopener">PDF</a></p>${doc.pages.map((_, n) => pageSvg(it, doc, n))}</section>${sheet(it, fixes)}</div>` };
}

/* ---------- actions ---------- */
function correct(field, raw) {
  const it = desk.get(current), old = it.ex.fields[field].value;
  const same = R.MONEY.includes(field) ? R.money(raw) === old : R.DATES.includes(field) ? R.day(raw) === old : (String(raw).trim() || null) === old;
  if (same) return render();
  step(current, () => { desk.correct(current, person(), field, raw); }, x => x.status === "needs_approval" ? `${x.id} goes to ${first(x.approver)}.` : `${x.id}: ${plural(desk.open(x).length, "problem")} left.`);
}
function fix(n) {
  const id = current, f = acting() && fixList(desk.get(id)).find(f => f.n === n), who = person();
  if (!f) return;
  const said = x => x.status === "needs_approval" ? `${id} goes to ${first(x.approver)}.` : x.status === "rejected" ? `${id} rejected: ${f.args[0]}.` : x.status === "on_hold" ? `${id} waits for the delivery.` : `${id}: ${plural(desk.open(x).length, "problem")} left.`;
  if (f.do === "override") { ask = { kind: "override", cid: f.args[0] }; render(); return $("#why").focus(); }
  if (f.do === "verify") { const c = attempt(() => desk.verify(id, who)); if (c) go("vendors/" + c.vendor); return; }
  step(id, () => { desk[f.do](id, who, ...f.args); }, said);
}
function approve() {
  if (!picked.size) return step(current, () => { desk.approve(current, person()); }, x => x.status === "approved" ? `${x.id} approved.` : `${x.id} wasn't approved: the checks found something new.`);
  const ok = [], bad = [], list = visible().map(x => x.id);
  for (const id of picked) try { (desk.approve(id, person()).status === "approved" ? ok : bad).push(id); } catch (e) { if (!(e instanceof E.Denied)) throw e; bad.push(id + ": " + e.message); }
  picked.clear(); ok.forEach(postSoon);
  ui.last = ok.length ? { ids: ok, who: person() } : ui.last; save();
  toast([ok.length ? `${plural(ok.length, "bill")} approved.` : "", ...bad].join(" "), { undo: ok.length > 0, bad: !ok.length });
  if (ok.includes(current)) advance(current, list); else render();
}
const askFor = kind => { const s = desk.get(current).status; if (!acting() || !(kind === "reject" ? ["exception", "needs_approval", "on_hold"] : ["exception", "needs_approval"]).includes(s)) return; ask = { kind }; $("#toasts").replaceChildren(); render(); $("#why").focus(); };
const pick = (id, on) => { if (on) picked.add(id); else picked.delete(id); render(); };
Object.assign(ACTS, {
  fix: n => fix(+n), approve, "ask-reject": () => askFor("reject"), "ask-hold": () => askFor("hold"), "cancel-ask": () => { ask = null; render(); },
  release: () => step(current, () => { desk.release(current, person()); }),
  post: id => { if (postNow(id)) toast(`${id} posted.`); render(); },
  "undo-this": () => { ui.last = { ids: [current], who: person() }; undo(); },
  unpick: () => { picked.clear(); render(); }, "show-all": () => { ui.filter = "all"; search = ""; render(); },
  "use-gl": a => { const [i, gl] = a.split(":"); step(current, () => { desk.correctLine(current, person(), +i, { gl }); }); }
});
Object.assign(FORMS, {
  override: v => { const cid = ask.cid; step(current, () => { desk.override(current, person(), cid, v.reason); }); },
  reject: v => step(current, () => { desk.reject(current, person(), v.reason); }),
  hold: v => step(current, () => { desk.hold(current, person(), v.reason); })
});
Object.assign(CHANGES, {
  filter: v => { ui.filter = v; save(); if (location.hash.startsWith("#queue")) go("queue"); else render(); },
  pick: (on, id) => pick(id, on),
  field: (v, k) => correct(k, v),
  line: (v, a) => { const [i, k] = a.split(":"); step(current, () => { desk.correctLine(current, person(), +i, { [k]: v }); }); }
});
function deskKey(k) {
  const list = visible().map(x => x.id), i = list.indexOf(current), it = desk.get(current);
  if (k === "j" || k === "k") { const n = list[i + (k === "j" ? 1 : -1)] || (i < 0 ? list[0] : null); if (n) go("doc/" + n); }
  else if (/^[1-9]$/.test(k)) fix(+k);
  else if (k === "a") approve();
  else if (k === "r") askFor("reject");
  else if (k === "h") { if (it.status === "on_hold" && acting()) ACTS.release(); else askFor("hold"); }
  else if (k === "x") { if (it.status === "needs_approval") pick(current, !picked.has(current)); }
  else if (k === "/") $("#q").focus();
  else if (k === "e") { const c = desk.open(it).find(c => c.field), el = c && document.getElementById(c.field.startsWith("line:") ? `l-${c.field.slice(5)}-qty` : "f-" + c.field); if (el) { el.focus(); el.select(); } }
  else return false;
  return true;
}
