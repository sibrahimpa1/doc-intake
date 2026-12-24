/* Review: the list, and one document with its page beside what was read from it. */
const FIELDS = [["vendor_name", "Vendor"], ["tax_id", "Tax ID"], ["invoice_number", "Invoice no."], ["invoice_date", "Invoice date"], ["due_date", "Due date"], ["po_number", "PO number"], ["currency", "Currency"], ["subtotal", "Subtotal"], ["tax", "Tax"], ["shipping", "Freight"], ["total", "Total"], ["bank_account", "Pay to"]];
const GROUPS = ["exception", "needs_approval", "approved", "on_hold", "posted", "routed", "rejected"];
const FILTERS = { mine: "For me", problems: "Problems", approve: "To approve", hold: "On hold", ready: "Ready", done: "Done", all: "All" };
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

/* What stands in the way of a document, in a few words. */
function reason(x) {
  const o = desk.open(x);
  if (x.status === "exception") return o[0].title + (o.length > 1 ? ` +${o.length - 1}` : "");
  return x.status === "needs_approval" ? `Waits for ${first(x.approver)}` : x.waiting ? "Waiting for delivery" : x.posted_ref || (isStatement(x) ? statementNote(x) : x.status === "routed" ? label(x.ex.doc_type) : "");
}
const label = s => { const t = String(s).replace(/_/g, " "); return t[0].toUpperCase() + t.slice(1); };
function queueView() {
  const list = visible(), ids = list.map(x => x.id), row = x => {
    const f = x.ex.fields;
    return html`<li>${x.status === "needs_approval" ? html`<span class="tickbox"><input type="checkbox" id="pick-${x.id}" data-change="pick" data-arg="${x.id}" aria-label="Select ${x.id}" ${picked.has(x.id) ? "checked" : ""}></span>` : list.some(d => d.status === "needs_approval") ? html`<span class="tickbox no-tick"></span>` : ""}<a href="#doc/${x.id}" class="${x.id === current ? "at" : ""}">
      <span class="fill">${avatar(f.vendor_name.value, "sq")}<span><b>${f.vendor_name.value || "No vendor"}</b><span class="sub clip">${x.id}${f.invoice_number.value ? ` · ${f.invoice_number.value}` : ""}</span></span></span><span class="why">${reason(x) && reason(x) !== x.posted_ref ? badge(reason(x), TONE[x.status] || "") : html`${pill(x.status)}<span class="clip muted">${x.posted_ref}</span>`}</span><span class="date muted">${day(desk.doc[x.id].received_at)}</span><span class="amt num">${fmt(f.total.value, f.currency.value)}</span>${icon("chevron-right")}</a></li>`;
  };
  if (!ids.includes(current)) current = ids[0] || null;
  return { title: "Review", main: html`${head("Review", "", html`<div class="search">${icon("search")}<input id="q" type="search" placeholder="Vendor, number or amount" aria-label="Search vendor, number or amount" value="${search}"></div>`)}
    ${seg(Object.entries(FILTERS).map(([k, l]) => ["queue/" + k, l, ui.filter === k, desk.items.filter(x => inFilter(x, k)).length]), "Show")}
    <section class="card flush" aria-label="Documents">${list.length ? html`<ul class="queue">${groups().map(g => { const xs = list.filter(x => x.status === g); return xs.length ? html`<li class="group">${STATUS[g]} · ${xs.length}</li>${xs.map(row)}` : ""; })}</ul>` : empty(search ? "No match" : "Nothing here", html`<button class="btn sm" data-act="show-all">Show all</button>`)}</section>
    ${picked.size ? html`<div class="acts bulk">${bulk()}</div>` : ""}` };
}
function bulk() {
  const xs = [...picked].map(id => desk.get(id));
  return html`<span class="num">${plural(xs.length, "bill")} · ${fmt(sum(xs, usd))}</span><button class="btn" data-act="unpick">Clear</button><button class="btn go" data-act="approve">Approve ${xs.length} <kbd>A</kbd></button>`;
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
  const pg = doc.pages[n], where = FIELDS.map(([k]) => [k, it.ex.fields[k].edited ? null : locate(doc, it.ex.fields[k].evidence)]).filter(([, h]) => h && h.p === n), bad = new Set(desk.open(it).map(c => c.field)), injected = it.checks.some(c => c.id === "injection");
  const marks = where.map(([k, h]) => { const b = box(pg, h); return html`<rect class="${bad.has(k) ? "badmark" : "seen"}" x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="2.5"/>`; });
  return html`<svg class="page" viewBox="0 0 ${pg.w} ${pg.h}" role="img" aria-label="Page ${n + 1} of ${doc.file}"><rect width="${pg.w}" height="${pg.h}" fill="#fff"/>${pg.rects.map(r => html`<rect x="${r.x}" y="${r.y}" width="${r.w}" height="${r.h}" fill="${r.f}"/>`)}${marks}
    ${pg.tokens.map(t => html`<text x="${t.x}" y="${t.y + t.s}" font-size="${t.s}" font-weight="${t.b ? 700 : 400}" fill="${injected && t.s <= 6 ? "#a3261c" : t.f}" textLength="${t.w}" lengthAdjust="spacingAndGlyphs" ${t.c < M().policy.ocr_floor ? html`opacity=".4"` : ""}>${t.t}</text>`)}
    ${pg.tokens.map((t, i) => html`<rect class="hit" data-p="${n}" data-i="${i}" x="${t.x - 1}" y="${t.y - 1}" width="${t.w + 2}" height="${t.h + 1}"/>`)}</svg>`;
}
/* The field a word on the page was read into. */
function fieldAt(p, i) { const it = desk.get(current), hit = FIELDS.find(([k]) => { const h = locate(desk.doc[current], it.ex.fields[k].evidence); return h && h.p === p && i >= h.i && i < h.i + h.n; }); return hit && hit[0]; }
function markField(k, quote) {
  $$(".livemark").forEach(x => x.remove());
  if (!(k || quote) || !current || !$(".paper svg")) return;
  const doc = desk.doc[current], f = quote ? { evidence: quote } : desk.get(current).ex.fields[k], h = f && locate(doc, f.evidence);
  if (!h) return;
  const svg = $$(".paper svg")[h.p], b = box(doc.pages[h.p], h), r = document.createElementNS("http://www.w3.org/2000/svg", "rect"), st = $(".paper");
  for (const [a, v] of Object.entries({ x: b.x, y: b.y, width: b.w, height: b.h, rx: 2.5, class: "livemark" })) r.setAttribute(a, v);
  svg.append(r);
  const y = svg.getBoundingClientRect().top - st.getBoundingClientRect().top + st.scrollTop + b.y / doc.pages[h.p].h * svg.clientHeight;
  if (st.scrollHeight > st.clientHeight && (y < st.scrollTop + 40 || y > st.scrollTop + st.clientHeight - 40)) st.scrollTo({ top: Math.max(0, y - st.clientHeight / 2) });
}
document.addEventListener("mouseover", e => { const f = e.target.closest("[data-field]"); if (f) markField(f.dataset.field); const l = e.target.closest("[data-ref]"); if (l) markField(null, l.dataset.ref); });
document.addEventListener("mouseout", e => { const f = e.target.closest("[data-field]"); if (f && !f.contains(e.relatedTarget)) markField(active); });
document.addEventListener("focusin", e => { if (e.target.dataset.change === "field" && !e.target.readOnly) { active = e.target.dataset.arg; markField(active); $(".paper").classList.add("capture"); } });
/* A click on the page fills the field that was last in focus. */
function pickWord(e) {
  if (!current) return;
  const h = e.target.closest(".hit");
  if (!active) { const k = fieldAt(+h.dataset.p, +h.dataset.i), el = k && document.getElementById("f-" + k); if (el) { el.focus({ preventScroll: innerWidth > 760 }); markField(k); } return; }
  const word = desk.doc[current].pages[+h.dataset.p].tokens[+h.dataset.i].t, inp = document.getElementById("f-" + active);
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
  const open = desk.open(it), last = {}, note = (i, title, body, tone = "plain") => html`<div class="prob"><span class="tile ${tone}">${icon(i)}</span><div><h3>${title}</h3><p>${body}</p></div></div>`;
  open.forEach((c, i) => { last[c.id] = i; });
  const items = open.map((c, i) => {
    const mine = last[c.id] === i ? fixes.filter(f => f.cid === c.id) : [], asking = ask && ask.kind === "override" && ask.cid === c.id && last[c.id] === i;
    return html`<div class="prob"><span class="tile bad">${icon(c.level === "block" ? "circle-alert" : "triangle-alert")}</span><div><h3>${c.title}</h3><p>${c.detail}</p>
      ${asking ? html`<form data-form="override" class="reason"><label class="lab" for="why">Why is this fine?</label><div><input id="why" name="reason" required maxlength="300" autocomplete="off"><button class="btn go">Accept</button><button type="button" class="btn" data-act="cancel-ask">Cancel</button></div></form>` :
        mine.length ? html`<div class="fixes">${mine.map(f => f.blocked ? html`<span class="badge">${f.label}: ${whoCan(f.cid)}</span>` : html`<button class="btn ${f.n === 1 ? "go" : ""}" data-act="fix" data-arg="${f.n}">${f.label} <kbd>${f.n}</kbd></button>`)}</div>` : ""}</div></div>`;
  });
  const notes = it.checks.filter(c => ["credit_note", "not_a_bill", "short_paid"].includes(c.id)).map(c => note("info", c.title, c.detail));
  const accepted = Object.entries(it.overrides).map(([k, v]) => note("shield-check", (it.checks.find(c => c.id === k) || { title: k }).title, `Accepted by ${nameOf(v.by)}: ${v.reason}`, "good"));
  const sig = (SV.signals || {})[it.id], odd = sig && sig.unusual && it.status === "needs_approval" ? note("trending-down", "Unusual amount", `${sig.why}. Usually ${fmt(sig.low)} to ${fmt(sig.high)}.`, "") : "";
  const wait = it.waiting ? note("truck", "Waiting for a delivery", html`${Object.entries(it.waiting.need).map(([k, n]) => `${n} of ${k} received`).join(", ")} on <a href="#orders/${it.waiting.po}">${it.waiting.po}</a>`, "") : "";
  const cases = Object.values(desk.s.cases).filter(c => c.docs.includes(it.id)).map(c => note("phone-call", html`<a href="#vendors/${c.vendor}">Bank change ${c.id}</a>`, { open: "The vendor hasn't been reached yet.", called: "Confirmed by phone. A second person decides.", verified: "Verified.", refused: "Refused." }[c.status], ""));
  const list = [...items, ...cases, wait, odd, ...accepted, ...notes].filter(Boolean);
  return list.length ? html`<section class="card flush checks" aria-label="Checks">${list}</section>` : "";
}
const whoCan = cid => { const u = Object.values(M().users).filter(u => u.can_override.includes(cid)).map(u => u.name.split(" ")[0]); return u.length ? `ask ${u.join(" or ")}` : "not possible"; };

function sheet(it, fixes) {
  const f = it.ex.fields, cur = f.currency.value || "USD", edit = ["exception", "needs_approval"].includes(it.status) && acting(), bad = new Set(desk.open(it).map(c => c.field));
  const match = desk.match(it.id), sug = {};
  for (const g of (SV.gl_suggestions || []).concat((SV.gl_batches || []).flatMap(b => b.changes))) if (g.doc === it.id && it.ex.lines[g.index] && desk.gl(it, it.ex.lines[g.index]) !== g.gl) sug[g.index] = g.gl;
  const fields = FIELDS.map(([k, l]) => {
    const x = f[k], v = R.MONEY.includes(k) ? cents(x.value) : x.value ?? "";
    return html`<div data-field="${k}" class="${bad.has(k) ? "bad" : ""} ${k === "vendor_name" || k === "bank_account" ? "wide" : ""}"><label for="f-${k}">${l}${x.edited ? html`<span class="mark">Edited</span>` : (x.confidence ?? 1) < M().policy.confidence_floor ? html`<span class="mark">${Math.round(x.confidence * 100)}% sure</span>` : ""}</label><input id="f-${k}" data-change="field" data-arg="${k}" value="${v}" ${edit ? "" : "readonly"} autocomplete="off" spellcheck="false" ${bad.has(k) ? html`aria-invalid="true"` : ""}></div>`;
  });
  const cell = (i, k, v, l) => html`<input id="l-${i}-${k}" data-change="line" data-arg="${i}:${k}" value="${v}" ${edit ? "" : "readonly"} aria-label="Line ${i + 1} ${l}" title="${l}" autocomplete="off">`;
  const lines = it.ex.lines.map((l, i) => { const gl = desk.gl(it, l); return html`<li class="${bad.has("line:" + i) ? "bad" : ""}"><b>${l.description}</b><div class="cells">${cell(i, "qty", l.qty, "quantity")}${cell(i, "unit_price", cents(l.unit_price), "unit price")}${cell(i, "amount", cents(l.amount), "amount")}<select id="l-${i}-gl" data-change="line" data-arg="${i}:gl" ${edit ? "" : "disabled"} aria-label="Line ${i + 1} account">${Object.entries(M().gl).map(([c, n]) => html`<option value="${c}" ${c === gl ? "selected" : ""}>${c} ${n}</option>`)}</select></div>${sug[i] && edit ? html`<span class="small"><button class="link" data-act="use-gl" data-arg="${i}:${sug[i]}">Usually ${sug[i]} ${M().gl[sug[i]]}</button></span>` : ""}</li>`; });
  return html`<div class="stack">
    <section class="card sum"><div><span class="lab">${it.ex.doc_type === "invoice" ? "Total" : label(it.ex.doc_type)}</span><span class="big num">${fmt(f.total.value, cur)}</span></div>${pill(it.status)}${cur !== "USD" ? badge(fmt(R.amountUsd(it.ex, M()))) : ""}${f.due_date.value && it.ex.doc_type === "invoice" ? badge(`Due ${day(f.due_date.value)}`, "", "calendar-days") : ""}${f.po_number.value && M().pos[f.po_number.value] ? html`<a class="badge" href="#orders/${f.po_number.value}">${icon("package")}${f.po_number.value}</a>` : ""}</section>
    ${problems(it, fixes)}
    <section class="card"><div class="card-head">${chip("scan-line", "Fields")}</div><div class="fields">${fields}</div></section>
    ${lines.length ? html`<section class="card flush"><div class="card-head">${chip("receipt", "Lines")}<span class="muted small">${lines.length}</span></div><ul class="lines">${lines}</ul></section>` : ""}
    ${match.length ? html`<section class="card flush"><div class="card-head">${chip("package", "Order match")}<a class="end small" href="#orders/${f.po_number.value}">${f.po_number.value}</a></div><div class="scroll"><table><thead><tr><th>Item</th><th class="r">Received</th><th class="r">This bill</th><th class="r">Agreed price</th></tr></thead><tbody>${match.map(r => { const over = r.billed > r.received - r.before; return html`<tr><td><b>${r.sku}</b><span class="sub">${r.ordered} ordered${r.before ? `, ${r.before} billed before` : ""}</span></td><td class="r ${over ? "off" : ""}">${r.received}</td><td class="r ${over ? "off" : ""}">${r.billed}</td><td class="r ${r.pay_price < r.price ? "off" : ""}">${cents(r.po_price)}</td></tr>`; })}</tbody></table></div></section>` : ""}
    <details class="card log" ${ui.log ? "open" : ""}><summary>${chip("history", "History")}<span class="muted small">${it.log.length}</span>${icon("chevron-right")}</summary><ol class="trail">${it.log.map(e => html`<li><b>${e.who === "system" ? "System" : e.who === "model" ? "Sample reading" : first(e.who)}</b> ${e.action.replace(/_/g, " ")}${e.detail ? html`<br><span>${e.detail}</span>` : ""}</li>`)}</ol></details></div>`;
}
function deskBar(it) {
  if (picked.size) return bulk();
  if (ask && ask.kind !== "override") return html`<form data-form="${ask.kind}"><label class="say" for="why">${ask.kind === "reject" ? "Reason, sent to the vendor" : "Waiting for what?"}</label><input id="why" name="reason" ${ask.kind === "reject" ? "required" : ""} maxlength="300" autocomplete="off"><button class="btn go">${ask.kind === "reject" ? "Reject" : "Hold"}</button><button type="button" class="btn" data-act="cancel-ask">Cancel</button></form>`;
  if (!acting()) return html`<span class="say">${me().role}s can read, not change.</span>`;
  const no = html`<button class="btn" data-act="ask-reject">Reject <kbd>R</kbd></button>`, hold = html`<button class="btn" data-act="ask-hold">Hold <kbd>H</kbd></button>`, back = it.before && it.before.by === person() && it.status !== "posted" ? html`<button class="btn" data-act="undo-this">Undo <kbd>U</kbd></button>` : "";
  if (it.status === "exception") return html`${back}${hold}${no}`;
  if (it.status === "needs_approval") { const why = desk.approveBlock(it.id, person()); return html`${why ? html`<span class="say">${why}</span>` : ""}${back}${hold}${no}<button class="btn go" data-act="approve" ${why ? "disabled" : ""}>Approve <kbd>A</kbd></button>`; }
  if (it.status === "approved") return html`<span class="say">${timers[it.id] ? "Posting in a few seconds." : "The ledger is offline."}</span>${back}${timers[it.id] ? "" : html`<button class="btn go" data-act="post" data-arg="${it.id}">Post</button>`}`;
  if (it.status === "on_hold") return html`${back}${no}<button class="btn ${it.waiting ? "" : "go"}" data-act="release">Release <kbd>H</kbd></button>`;
  return html`${it.status === "posted" ? html`<span class="say">${M().policy.ledger} ${it.posted_ref}</span>` : ""}${back}`;
}
function docView(id) {
  const list = visible().map(x => x.id), at = list.indexOf(id), it = desk.get(id), doc = desk.doc[id], fixes = acting() ? fixList(it) : [], f = it.ex.fields;
  if (current !== id) { current = id; active = null; zoom = 1; }
  const step = (n, l, i) => list[n] ? html`<a class="btn icon sm ghost" href="#doc/${list[n]}" aria-label="${l}">${icon(i)}</a>` : html`<button class="btn icon sm ghost" disabled aria-label="${l}">${icon(i)}</button>`;
  return { title: id, main: html`<div class="doc"><div class="head"><a class="btn icon" href="#queue" aria-label="Back to the list">${icon("arrow-left")}</a><div class="grow"><h1 class="clip">${f.vendor_name.value || "No vendor"}</h1><p class="clip small">${id}${f.invoice_number.value ? ` · ${f.invoice_number.value}` : ""}</p></div><span class="pager">${step(at < 0 ? -1 : at - 1, "Previous document", "chevron-left")}${at < 0 ? "" : html`<span>${at + 1} of ${list.length}</span>`}${step(at + 1, "Next document", "chevron-right")}</span></div>
    <section class="card flush stage" aria-label="Page"><div class="card-head"><span class="clip" style="flex:1"><b>${doc.file}</b><span class="sub clip">${doc.sender} · ${day(doc.received_at)}</span></span><button class="btn icon sm ghost" data-act="zoom" data-arg="-1" aria-label="Zoom out" ${zoom <= 1 ? "disabled" : ""}>${icon("zoom-out")}</button><button class="btn icon sm ghost" data-act="zoom" data-arg="1" aria-label="Zoom in" ${zoom >= 2 ? "disabled" : ""}>${icon("zoom-in")}</button><a class="btn icon sm ghost" href="pdf/${doc.file}" target="_blank" rel="noopener" aria-label="Open the PDF">${icon("external-link")}</a></div>
      <div class="paper ${active ? "capture" : ""}" data-scroll="${"stage" + id}" style="--zoom:${zoom}">${doc.pages.map((_, n) => pageSvg(it, doc, n))}</div></section>
    ${isStatement(it) ? statementSheet(it) : sheet(it, fixes)}<div class="acts" role="group" aria-label="Actions">${deskBar(it)}</div></div>` };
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
  if (route().view === "doc" && ok.includes(current)) advance(current, list); else render();
}
const askFor = kind => { const s = desk.get(current).status; if (!acting() || !(kind === "reject" ? ["exception", "needs_approval", "on_hold"] : ["exception", "needs_approval"]).includes(s)) return; ask = { kind }; $("#toasts").replaceChildren(); render(); $("#why").focus(); };
const pick = (id, on) => { if (on) picked.add(id); else picked.delete(id); render(); };
Object.assign(ACTS, {
  zoom: d => { zoom = Math.max(1, Math.min(2, zoom + d * .25)); render(); },
  fix: n => fix(+n), approve, "ask-reject": () => askFor("reject"), "ask-hold": () => askFor("hold"), "cancel-ask": () => { ask = null; render(); },
  release: () => step(current, () => { desk.release(current, person()); }),
  post: id => { if (postNow(id)) toast(`${id} posted.`); render(); },
  "undo-this": () => { ui.last = { ids: [current], who: person() }; undo(); },
  unpick: () => { picked.clear(); render(); }, "show-all": () => { search = ""; go("queue/all"); },
  "use-gl": a => { const [i, gl] = a.split(":"); step(current, () => { desk.correctLine(current, person(), +i, { gl }); }); }
});
Object.assign(FORMS, {
  override: v => { const cid = ask.cid; step(current, () => { desk.override(current, person(), cid, v.reason); }); },
  reject: v => step(current, () => { desk.reject(current, person(), v.reason); }),
  hold: v => step(current, () => { desk.hold(current, person(), v.reason); })
});
Object.assign(CHANGES, {
  pick: (on, id) => pick(id, on),
  field: (v, k) => correct(k, v),
  line: (v, a) => { const [i, k] = a.split(":"); step(current, () => { desk.correctLine(current, person(), +i, { [k]: v }); }); }
});
function deskKey(k, on) {
  const list = visible().map(x => x.id), i = list.indexOf(current), inList = route().view === "queue";
  if (k === "/") { if (!inList) go("queue"); $("#q").focus(); return true; }
  if (!current) return false;
  if (k === "j" || k === "k") { const n = list[i + (k === "j" ? 1 : -1)] || (i < 0 ? list[0] : null); if (n && inList) { current = n; render(); $(".queue .at").scrollIntoView({ block: "nearest" }); } else if (n) go("doc/" + n); return true; }
  if (k === "x") { if (desk.get(current).status === "needs_approval") pick(current, !picked.has(current)); return true; }
  if (k === "Enter" && inList && !on.closest("a, button, input")) { go("doc/" + current); return true; }
  if (k === "a" && (picked.size || !inList)) { approve(); return true; }
  if (inList) return false;  // the rest needs the document open
  const it = desk.get(current);
  if (/^[1-9]$/.test(k)) fix(+k);
  else if (k === "r") askFor("reject");
  else if (k === "h") { if (it.status === "on_hold" && acting()) ACTS.release(); else askFor("hold"); }
  else if (k === "e") { const c = desk.open(it).find(c => c.field), el = c && document.getElementById(c.field.startsWith("line:") ? `l-${c.field.slice(5)}-qty` : "f-" + c.field); if (el) { el.focus(); el.select(); } }
  else return false;
  return true;
}
