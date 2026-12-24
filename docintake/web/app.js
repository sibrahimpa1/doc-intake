/* Docket in the browser: state, shell, routing and events. The rules and the workflow are in rules.js and engine.js;
   the views are in home.js (overview), desk.js (review), books.js (payments, vendors, orders) and admin.js (contracts, settings). */
const D = JSON.parse(document.getElementById("data").textContent), R = window.Rules, E = window.Engine, SV = D.svc;
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const KEY = "docket-v2", REPO = "https://github.com/sibrahimpa1/doc-intake", POST_DELAY = 6000;

/* html`...` escapes everything it is given, except other html`...` pieces. */
class Html { constructor(s) { this.s = s; } toString() { return this.s; } }
const esc = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const part = v => v === null || v === undefined || v === false || v === true ? "" : v instanceof Html ? v.s : Array.isArray(v) ? v.map(part).join("") : esc(v);
const html = (t, ...v) => new Html(t.reduce((a, s, i) => a + part(v[i - 1]) + s));

const store = { get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch (e) { return null; } }, set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* private mode: the page still works */ } }, del(k) { try { localStorage.removeItem(k); } catch (e) { /* same */ } } };
const FRESH_UI = () => ({ user: "maya", filter: "mine", outage: false, last: null, pins: {}, buffer: null, discounts: true, files: {}, jobs: {}, audit: [], revoked: {}, keys: [], glUndo: {}, payload: "qbo" });
let ui, desk, search = "", picked = new Set(), active = null, ask = null, timers = {}, newKey = null;
let seeding = false, zoom = 1;
const now = () => seeding ? `${D.master.policy.today}T08:12` : new Date().toISOString().slice(0, 16);

/* ---------- words and numbers ---------- */
const STATUS = { exception: "Problem", needs_approval: "To approve", approved: "Ready to post", on_hold: "On hold", posted: "Posted", routed: "Filed", rejected: "Rejected" };
const fmt = (c, cur) => R.fmt(c || 0, cur);
const has = (o, k) => k !== undefined && Object.prototype.hasOwnProperty.call(o, k);
const cents = v => v === null || v === undefined ? "" : R.fmt(v).replace("$", "");
const day = (s, long) => s ? new Date(s.slice(0, 10) + "T12:00:00Z").toLocaleDateString("en-US", { weekday: long ? "short" : undefined, month: "short", day: "numeric", timeZone: "UTC" }) : "";
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const money0 = c => fmt(c).replace(/\.\d\d$/, ""), short$ = c => { const d = Math.abs(c) / 100; return d >= 1e6 ? `$${+(d / 1e6).toFixed(1)}M` : d >= 1e4 ? `$${+(d / 1e3).toFixed(1)}k` : money0(c); };
const usd = it => Math.abs(R.amountUsd(it.ex, M())), sum = (xs, f) => xs.reduce((a, x) => a + f(x), 0);
const M = () => desk.m, me = () => M().users[ui.user] || SV.users[ui.user], nameOf = u => (SV.users[u] || {}).name || (u === "system" ? "System" : u), first = u => nameOf(u).split(" ")[0];
const can = perm => (SV.perms[perm] || []).includes((SV.users[ui.user] || {}).role);
const person = () => ui.user;

/* ---------- pieces every view uses ---------- */
const icon = n => html`<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${new Html(ICONS[n])}</svg>`;
const chip = (i, label) => html`<h2 class="chip"><span class="ico">${icon(i)}</span>${label}</h2>`;
const badge = (label, tone = "", i) => html`<span class="badge ${tone}">${i ? icon(i) : ""}${label}</span>`;
const TONE = { exception: "bad", needs_approval: "warn", approved: "good", posted: "good", filed: "good", needs_review: "warn" };
const pill = s => badge(STATUS[s], TONE[s] || "");
const initials = n => String(n || "?").split(/[^\p{L}\p{N}]+/u).filter(Boolean).slice(0, 2).map(w => w[0]).join("").toUpperCase() || "?";
const avatar = (n, k = "") => html`<span class="avatar ${k}" aria-hidden="true">${initials(n)}</span>`;
const empty = (title, more) => html`<div class="empty"><span class="tile">${icon("inbox")}</span><b>${title}</b>${more || ""}</div>`;
const head = (title, sub, right) => html`<div class="head"><div class="grow"><h1>${title}</h1>${sub ? html`<p>${sub}</p>` : ""}</div>${right || ""}</div>`;
const seg = (items, label) => html`<nav class="seg" aria-label="${label}">${items.map(([h, l, on, n]) => html`<a href="#${h}" ${on ? html`aria-current="true"` : ""}>${l}${n !== undefined ? html` <span>${n}</span>` : ""}</a>`)}</nav>`;

/* ---------- state ---------- */
/* A bill far above the vendor's usual amount isn't posted without a person, as service.py does it. */
function spendWatch(it) {
  const m = D.master;
  const sig = (SV.signals || {})[it.id];
  if (!sig || !sig.unusual || it.status !== "approved" || it.approved_by !== "auto") return;
  const usd = Math.abs(R.amountUsd(it.ex, m)), tiers = Object.entries(m.users).filter(([, u]) => u.limit_cents > 0).sort((a, b) => a[1].limit_cents - b[1].limit_cents);
  it.status = "needs_approval"; it.approved_by = null; it.approver = (tiers.find(([, u]) => usd <= u.limit_cents) || tiers[tiers.length - 1])[0];
  it.log.push({ seq: it.log.length + 1, who: "system", action: "held for a second look", detail: sig.why, at: "" });
}
function fresh() {
  ui = FRESH_UI(); seeding = true;
  desk = new E.Desk({ master: D.master, docs: D.docs, payables: D.payables }, { now, watch: spendWatch });
  for (const b of SV.gl_batches || []) for (const c of b.changes) desk.correctLine(c.doc, b.by, c.index, { gl: c.gl });
  for (const it of desk.items) it.before = null;
  for (const it of desk.items) if (it.status === "approved") desk.post(it.id, "system", nextRef());
  seeding = false;
}
function load() {
  fresh();
  const o = store.get(KEY);
  if (o && o.build === D.build) { ui = { ...ui, ...o.ui }; desk.s = o.s; }
  for (const it of desk.items) if (it.status === "approved" && !ui.outage) desk.post(it.id, "system", nextRef());
}
const save = () => store.set(KEY, { build: D.build, ui, s: desk.s });
const nextRef = () => "BILL-" + (9001 + desk.items.filter(x => x.posted_ref).length);
function audit(action, target, detail) { ui.audit.unshift({ who: person(), action, target, detail: detail || "", at: now() }); }

/* ---------- doing things ---------- */
function toast(msg, opts = {}) {
  const t = document.createElement("div");
  t.className = "toast" + (opts.bad ? " bad" : "");
  t.innerHTML = html`${icon(opts.bad ? "circle-alert" : "circle-check")}<span>${msg}</span>${opts.undo ? html`<button data-act="undo">Undo <kbd>U</kbd></button>` : ""}`;
  $("#toasts").replaceChildren(t);
  clearTimeout(toast.t); toast.t = setTimeout(() => t.remove(), opts.bad || opts.undo ? POST_DELAY : 3500);
}
/* Runs an action. A refusal becomes a message; anything else is a bug and is thrown. */
function attempt(fn) {
  try { const r = fn(); save(); return r === undefined ? true : r; } catch (e) { if (!(e instanceof E.Denied)) throw e; toast(e.message, { bad: true }); return null; }
}
function step(id, fn, said) {
  const list = visible().map(x => x.id), was = desk.get(id).status;
  if (!attempt(fn)) return render();
  ask = null;
  const it = desk.get(id);
  ui.last = { ids: [id], who: person() }; save();
  if (it.status === "approved") postSoon(id);
  toast(said ? said(it) : `${id}: ${STATUS[it.status].toLowerCase()}.`, { undo: true });
  if (it.status !== was && route().view === "doc") advance(id, list); else render();
}
/* The next document in the list as it was before this one left its group. */
function advance(id, list) {
  const now = new Set(visible().map(x => x.id)), i = list.indexOf(id), next = list.slice(i + 1).concat(list.slice(0, Math.max(0, i)).reverse()).find(x => x !== id && now.has(x) && ["exception", "needs_approval"].includes(desk.get(x).status));
  if (next) go("doc/" + next); else go("queue");
}
function postSoon(id) { clearTimeout(timers[id]); timers[id] = setTimeout(() => { delete timers[id]; postNow(id); render(); }, POST_DELAY); }
function postNow(id) {
  if (desk.get(id).status !== "approved") return false;
  if (ui.outage) { desk.log(desk.get(id), "system", "posting failed", "the ledger is offline"); save(); toast(`${id} is approved but the ledger is offline. It stays ready to post.`, { bad: true }); return false; }
  desk.post(id, "system", nextRef()); save();
  return true;
}
function undo() {
  const l = ui.last;
  if (!l) return toast("Nothing to undo.");
  const done = [];
  for (const id of l.ids) if (attempt(() => { desk.undo(id, person()); clearTimeout(timers[id]); delete timers[id]; })) done.push(id);
  if (done.length) { ui.last = null; save(); toast(`${done.join(", ")}: last step undone.`); }
  if (done.length === 1 && ["doc", "queue"].includes(route().view)) go("doc/" + done[0]); else render();
}

/* ---------- routes ---------- */
const TABS = [["overview", "Overview", "layout-dashboard"], ["queue", "Review", "file-search"], ["payments", "Payments", "wallet"], ["vendors", "Vendors", "building-2"], ["contracts", "Contracts", "scroll-text"], ["settings", "Settings", "settings"]];
/* Addresses from earlier versions of the app keep working. */
const OLD = { ledger: "settings/ledger", pos: "orders", library: "contracts", accuracy: "settings/accuracy", audit: "settings/audit", admin: "settings/jobs", "admin/settings": "settings/policy", "admin/access": "settings/access", "admin/roles": "settings/people" };
function route() {
  let h = "";
  try { h = decodeURIComponent(location.hash.slice(1)); } catch (e) { /* a broken address opens the overview */ }
  const [head, ...rest] = h.split("/");
  if (has(OLD, h)) h = OLD[h]; else if (head === "admin") h = "settings/" + rest.join("/"); else if (has(OLD, head)) h = [OLD[head], ...rest].join("/");
  const [a, b] = h.split("/");
  if (a === "doc") return has(desk.s.items, b) ? { view: "doc", arg: b, tab: "queue" } : { view: "queue", tab: "queue" };
  if (a === "queue") return { view: "queue", filter: b, tab: "queue" };
  if (a === "orders") return { view: "orders", arg: b, tab: "vendors" };
  return TABS.some(t => t[0] === a) ? { view: a, arg: b, tab: a } : { view: "overview", tab: "overview" };
}
/* Draws at once: the hashchange event comes later, and a key pressed in between must not act on the old document. */
function go(h) { if (location.hash !== "#" + h) { active = null; ask = null; location.hash = h; } render(); }

/* ---------- shell ---------- */
function shell(r) {
  const n = desk.items.filter(x => x.status === "exception" || x.status === "needs_approval").length, u = SV.users[ui.user], dark = isDark();
  $("#side").innerHTML = html`<a class="logo" href="#overview"><span class="mark-logo">${icon("receipt")}</span>Docket</a>
    <nav class="nav" aria-label="Main">${TABS.map(([k, l, i]) => html`<a href="#${k}" ${r.tab === k ? html`aria-current="page"` : ""}><span class="ico">${icon(i)}</span>${l}${k === "queue" && n ? html`<span class="count">${n}</span>` : ""}</a>`)}</nav>
    <div class="side-foot"><div class="who">${avatar(u.name)}<div><b class="clip">${u.name}</b><small>${u.role}</small></div>${icon("chevron-right")}<select id="user" aria-label="Working as">${Object.entries(SV.users).map(([k, x]) => html`<option value="${k}" ${k === ui.user ? "selected" : ""}>${x.name}, ${x.role}</option>`)}</select></div>
      <div class="side-links"><a href="${REPO}" title="A made-up company with synthetic documents and sample readings. The source is on GitHub.">Demo data</a><button class="btn icon sm ghost" data-act="keys" aria-label="Keyboard shortcuts">${icon("keyboard")}</button><button class="btn icon sm ghost" data-act="theme" aria-label="${dark ? "Light theme" : "Dark theme"}">${icon(dark ? "sun" : "moon")}</button></div></div>`;
}
const VIEWS = { overview: () => homeView(), queue: () => queueView(), doc: a => docView(a), payments: a => paymentsView(a), vendors: a => vendorsView(a), orders: a => ordersView(a), contracts: a => contractsView(a), settings: a => settingsView(a) };
let shown = "";
function render() {
  const r = route(), here = location.hash, same = shown === here, focus = document.activeElement && document.activeElement.id, keep = {}, top = scrollY;
  if (r.filter && has(FILTERS, r.filter)) ui.filter = r.filter;
  if (same) for (const el of $$("[data-scroll]")) keep[el.dataset.scroll] = [el.scrollTop, el.scrollLeft];
  const v = VIEWS[r.view](r.arg);
  document.body.dataset.view = r.view; document.body.dataset.open = r.arg ? "yes" : "no";
  tip(null); $("#main").innerHTML = v.main; shell(r);
  if (v.after) v.after();
  for (const el of $$("[data-scroll]")) if (keep[el.dataset.scroll]) [el.scrollTop, el.scrollLeft] = keep[el.dataset.scroll];
  scrollTo(0, same ? top : 0);
  for (const on of $$("#main .seg [aria-current], #main .pick [aria-current]")) { const box = on.closest(".seg, .pick ul, .pick"); if (box.scrollWidth > box.clientWidth) box.scrollLeft = on.offsetLeft - box.offsetLeft - 40; }
  const el = focus && (same || ["q", "user"].includes(focus)) && document.getElementById(focus); if (el && el !== document.body) el.focus({ preventScroll: true });
  document.title = (v.title ? v.title + " · " : "") + "Docket"; shown = here;
}
/* The value under the pointer or the focus, for charts. */
function tip(el) {
  const t = $("#tip");
  if (!el) { t.hidden = true; return; }
  t.textContent = el.dataset.tip; t.hidden = false;
  const a = el.getBoundingClientRect(), b = t.getBoundingClientRect(), y = Math.max(a.top, 0) - b.height - 8;
  t.style.left = Math.max(8, Math.min(innerWidth - b.width - 8, a.left + a.width / 2 - b.width / 2)) + "px"; t.style.top = (y < 8 ? a.top + 12 : y) + "px";
}
for (const ev of ["mouseover", "focusin"]) document.addEventListener(ev, e => tip(e.target.closest && e.target.closest("[data-tip]")));
const isDark = () => document.documentElement.dataset.theme === "dark";

/* ---------- events: buttons carry data-act="name" and data-arg, forms carry data-form ---------- */
const ACTS = {
  skip: () => $("#main").focus(),
  undo, keys: keysPop, "close-pop": closePop,
  theme() { const t = isDark() ? "light" : "dark"; document.documentElement.dataset.theme = t; store.set("docket-theme", t); render(); },
  reset() { Object.values(timers).forEach(clearTimeout); timers = {}; store.del(KEY); fresh(); picked.clear(); search = ""; go("overview"); toast("Demo reset."); }
};
const FORMS = {}, CHANGES = {
  user(v) { ui.user = v; picked.clear(); ask = null; save(); render(); toast(`Working as ${me().name}, ${me().role}.`); }
};
/* An edit that ends with a click on something else is saved first. A button pressed that way does nothing yet:
   the edit may have changed what it would do. */
let edit = null, pressed = false;
const settle = () => { if (edit && !pressed) edit(); };
document.addEventListener("pointerdown", () => { pressed = true; });
for (const up of ["pointerup", "pointercancel"]) document.addEventListener(up, () => { pressed = false; setTimeout(settle, 60); });
document.addEventListener("click", e => {
  if (edit) { edit(); if (e.target.closest("[data-act], button")) return e.preventDefault(); }
  const b = e.target.closest("[data-act]");
  if (b) { if (b.tagName === "A") e.preventDefault(); if (!b.disabled) ACTS[b.dataset.act](b.dataset.arg, b, e); return; }
  if (e.target.closest(".hit")) pickWord(e);
  if (e.target.id === "pop") closePop();
});
document.addEventListener("submit", e => { const f = e.target.dataset.form; if (!f) return; e.preventDefault(); FORMS[f](Object.fromEntries(new FormData(e.target)), e.target); });
document.addEventListener("change", e => {
  const t = e.target, k = t.id === "user" ? "user" : t.dataset.change;
  if (!k) return;
  const v = t.type === "checkbox" ? t.checked : t.value;
  if (k !== "field" && k !== "line") return CHANGES[k](v, t.dataset.arg);
  edit = () => { edit = null; CHANGES[k](v, t.dataset.arg); };
  setTimeout(settle, 0);  // by then the next field has the focus, and keeps it
});
document.addEventListener("input", e => { if (e.target.id === "q") { search = e.target.value; const n = e.target.selectionStart; render(); $("#q").setSelectionRange(n, n); } });
document.addEventListener("keydown", e => {
  const typing = /INPUT|TEXTAREA|SELECT/.test(e.target.tagName) && e.target.type !== "checkbox";
  if (e.key === "Escape") { if ($("#pop").open) return; if (ask) { ask = null; return render(); } if (typing) e.target.blur(); active = null; return markField(null); }
  if (typing) { if (e.key === "Enter" && e.target.dataset.change === "field") e.target.blur(); return; }
  if (e.metaKey || e.ctrlKey || e.altKey || $("#pop").open) return;
  if (e.key === "?") return keysPop();
  if (e.key === "u") return undo();
  if (["doc", "queue"].includes(route().view) && deskKey(e.key, e.target)) e.preventDefault();
});
const KEYS = [["J  K", "Next, previous document"], ["1 to 9", "Use that fix"], ["E", "Edit the problem field"], ["A", "Approve"], ["R", "Reject"], ["H", "Hold, or release"], ["U", "Undo"], ["X", "Select for approval"], ["Enter", "Open the marked row"], ["/", "Search"], ["Click a field, then a word", "Copy it from the page"], ["Shift and click", "Add another word"], ["Esc", "Cancel"]];
function keysPop() {
  $("#pop").innerHTML = html`<h2>Keyboard shortcuts</h2><dl class="keys">${KEYS.map(([k, d]) => html`<div><dt><kbd>${k}</kbd></dt><dd>${d}</dd></div>`)}</dl><button class="btn go" data-act="close-pop">Close</button>`;
  $("#pop").showModal();
}
function closePop() { $("#pop").close(); }
function start() {
  const t = store.get("docket-theme"); if (["light", "dark"].includes(t)) document.documentElement.dataset.theme = t;
  window.addEventListener("hashchange", () => { if (shown === location.hash) return; active = null; ask = null; render(); });
  let w = innerWidth; window.addEventListener("resize", () => { if (innerWidth !== w && ["payments", "overview"].includes(route().view)) { w = innerWidth; render(); } });
  load(); render();
  /* A second tab: take over what it saved, so the next click here doesn't write over it. */
  window.addEventListener("storage", e => {
    const o = e.key === KEY && store.get(KEY);
    if (!o || o.build !== D.build) return;
    ui = { ...ui, ...o.ui, user: ui.user }; desk.s = o.s;
    if (!ask) render();
  });
}
