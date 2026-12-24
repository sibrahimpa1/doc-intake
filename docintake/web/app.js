/* Docket in the browser: state, shell, routing and events. The rules and the workflow are in rules.js and engine.js;
   the views are in desk.js (the review desk), books.js (payments, vendors, orders) and admin.js (contracts, settings). */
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
let seeding = false;
const now = () => seeding ? `${D.master.policy.today}T08:12` : new Date().toISOString().slice(0, 16);

/* ---------- words and numbers ---------- */
const STATUS = { exception: "Problem", needs_approval: "To approve", approved: "Ready to post", on_hold: "On hold", posted: "Posted", routed: "Filed", rejected: "Rejected" };
const fmt = (c, cur) => R.fmt(c || 0, cur);
const cents = v => v === null || v === undefined ? "" : R.fmt(v).replace("$", "");
const day = (s, long) => s ? new Date(s.slice(0, 10) + "T12:00:00Z").toLocaleDateString("en-US", { weekday: long ? "short" : undefined, month: "short", day: "numeric", timeZone: "UTC" }) : "";
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const M = () => desk.m, me = () => M().users[ui.user] || SV.users[ui.user], nameOf = u => (SV.users[u] || {}).name || u, first = u => nameOf(u).split(" ")[0];
const can = perm => (SV.perms[perm] || []).includes((SV.users[ui.user] || {}).role);
const person = () => ui.user;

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
  t.innerHTML = html`<span>${msg}</span>${opts.undo ? html`<button data-act="undo">Undo <kbd>U</kbd></button>` : ""}`;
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
  if (it.status !== was && location.hash.startsWith("#doc") || it.status !== was && route().view === "desk") advance(id, list); else render();
}
/* The next document in the list as it was before this one left its group. */
function advance(id, list) {
  const now = new Set(visible().map(x => x.id)), i = list.indexOf(id), next = list.slice(i + 1).concat(list.slice(0, Math.max(0, i)).reverse()).find(x => x !== id && now.has(x) && ["exception", "needs_approval"].includes(desk.get(x).status));
  if (next && !matchMedia("(max-width: 800px)").matches) go("doc/" + next); else if (next || !now.size) go("queue"); else render();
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
  if (done.length === 1 && route().view === "desk") go("doc/" + done[0]); else render();
}

/* ---------- routes ---------- */
const TABS = [["queue", "Desk", "desk"], ["payments", "Payments", "payments"], ["vendors", "Vendors", "vendors"], ["orders", "Orders", "orders"], ["contracts", "Contracts", "contracts"], ["settings", "Settings", "settings"]];
/* Addresses from earlier versions of the app keep working. */
const OLD = { ledger: "settings/ledger", pos: "orders", library: "contracts", accuracy: "settings/accuracy", audit: "settings/audit", admin: "settings/jobs", "admin/settings": "settings/policy", "admin/access": "settings/access", "admin/roles": "settings/people" };
function route() {
  let h = decodeURIComponent(location.hash.slice(1)) || "queue";
  const [head, ...rest] = h.split("/");
  if (OLD[h]) h = OLD[h]; else if (head === "admin") h = "settings/" + rest.join("/"); else if (OLD[head]) h = [OLD[head], ...rest].join("/");
  const [a, b] = h.split("/");
  if (a === "doc") return { view: "desk", arg: b, tab: "queue" };
  if (a === "queue") return { view: "desk", filter: b, tab: "queue" };
  const t = TABS.find(t => t[0] === a);
  return t ? { view: t[2], arg: b, tab: a } : { view: "desk", tab: "queue" };
}
/* Draws at once: the hashchange event comes later, and a key pressed in between must not act on the old document. */
function go(h) { if (location.hash !== "#" + h) { active = null; ask = null; location.hash = h; } render(); }

/* ---------- shell ---------- */
function shell(r, bar) {
  const open = desk.items.filter(x => x.status === "exception" || x.status === "needs_approval").length, dark = isDark();
  $("#top").innerHTML = html`<a class="brand" href="#queue">Docket</a>
    <nav aria-label="Main">${TABS.map(([k, l]) => html`<a href="#${k}" ${r.tab === k ? html`aria-current="page"` : ""}>${l}${k === "queue" && open ? html` <span class="n">${open}</span>` : ""}</a>`)}</nav>
    <div class="side"><a href="${REPO}" title="A made-up company with synthetic documents and sample readings. The source is on GitHub.">Demo data</a><button data-act="keys">Keys</button><button data-act="theme">${dark ? "Light" : "Dark"}</button></div>`;
  $("#bar").innerHTML = html`<label class="who"><span>Working as</span><select id="user">${Object.entries(SV.users).map(([k, u]) => html`<option value="${k}" ${k === ui.user ? "selected" : ""}>${u.name}, ${u.role}</option>`)}</select></label><div class="acts">${bar || ""}</div>`;
}
let shown = "";
function render() {
  const r = route(), here = location.hash, same = shown === here, focus = document.activeElement && document.activeElement.id, keep = {};
  if (r.filter && FILTERS[r.filter]) ui.filter = r.filter;
  if (same) for (const el of $$("[data-scroll]")) keep[el.dataset.scroll] = el.scrollTop;
  const v = { desk: deskView, payments: paymentsView, vendors: vendorsView, orders: ordersView, contracts: contractsView, settings: settingsView }[r.view](r.arg, r);
  document.body.dataset.view = r.view; document.body.dataset.open = r.arg ? "yes" : "no";
  $("#main").innerHTML = v.main; shell(r, v.bar);
  for (const el of $$("[data-scroll]")) if (keep[el.dataset.scroll]) el.scrollTop = keep[el.dataset.scroll];
  const on = $(".list [aria-current]"); if (on) on.scrollIntoView({ block: "nearest" });
  const tab = $("#top [aria-current]"); if (tab) { const nav = tab.parentNode; nav.scrollLeft = tab.offsetLeft - nav.offsetLeft - 40; nav.scrollTop = tab.offsetTop - nav.offsetTop - 40; }
  const el = focus && (same || ["q", "flt", "user"].includes(focus)) && document.getElementById(focus); if (el && el !== document.body) el.focus({ preventScroll: true });
  document.title = (v.title ? v.title + " · " : "") + "Docket"; shown = here;
}
const isDark = () => { const t = document.documentElement.dataset.theme; return t ? t === "dark" : matchMedia("(prefers-color-scheme: dark)").matches; };

/* ---------- events: buttons carry data-act="name" and data-arg, forms carry data-form ---------- */
const ACTS = {
  skip: () => $("#main").focus(),
  undo, keys: keysPop, "close-pop": closePop,
  theme() { const t = isDark() ? "light" : "dark"; document.documentElement.dataset.theme = t; store.set("docket-theme", t); render(); },
  reset() { Object.values(timers).forEach(clearTimeout); timers = {}; store.del(KEY); fresh(); picked.clear(); search = ""; go("queue"); toast("Demo reset."); }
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
  if (e.target.id === "scrim") closePop();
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
  if (e.key === "Escape") { if ($("#pop").innerHTML) return closePop(); if (ask) { ask = null; return render(); } if (typing) e.target.blur(); active = null; return markField(null); }
  if (typing) { if (e.key === "Enter" && e.target.dataset.change === "field") e.target.blur(); return; }
  if (e.metaKey || e.ctrlKey || e.altKey || $("#pop").innerHTML) return;
  if (e.key === "?") return keysPop();
  if (e.key === "u") return undo();
  if (route().view === "desk" && deskKey(e.key)) e.preventDefault();
});
const KEYS = [["J  K", "Next, previous document"], ["1 to 9", "Use that fix"], ["E", "Edit the problem field"], ["A", "Approve"], ["R", "Reject"], ["H", "Hold, or release"], ["U", "Undo"], ["X", "Select for approval"], ["/", "Search"], ["Click a field, then a word", "Copy it from the page"], ["Shift and click", "Add another word"], ["Esc", "Cancel"]];
function keysPop() {
  $("#pop").innerHTML = html`<div id="scrim"><div class="pop" role="dialog" aria-modal="true" aria-labelledby="kt"><h2 id="kt">Keys</h2><dl>${KEYS.map(([k, d]) => html`<div><dt>${k}</dt><dd>${d}</dd></div>`)}</dl><button class="btn" data-act="close-pop" id="kx">Close</button></div></div>`;
  $("#kx").focus();
}
function closePop() { $("#pop").innerHTML = ""; const b = $('[data-act="keys"]'); if (b) b.focus(); }
function start() {
  const t = store.get("docket-theme"); if (t) document.documentElement.dataset.theme = t;
  window.addEventListener("hashchange", () => { if (shown === location.hash) return; active = null; ask = null; render(); });
  let w = innerWidth; window.addEventListener("resize", () => { if (innerWidth !== w && route().view === "payments") { w = innerWidth; render(); } });
  load(); render();
}
