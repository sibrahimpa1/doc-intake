/* Contracts and tax forms, and Settings. The jobs, keys, webhooks and logs shown here are a recorded run of the service. */
const OST = { exception: "Problem", needs_review: "To review", filed: "Filed", rejected: "Rejected", needs_type: "Pick a type" };
const otherStatus = d => ui.files[d.id] || d.status, showValue = (k, v) => Array.isArray(v) ? v.map(l => `${l.qty} × ${l.desc} at ${fmt(l.unit_price)}`).join("; ") : typeof v === "number" && /cap|total/.test(k) ? fmt(v) : v === null || v === "" ? "Not found" : v === true ? "Yes" : v === false ? "No" : String(v);
const plain = s => { const t = s.replace(/_/g, " ").replace(/^apikey/, "API key").replace(/^gl\b/, "coding"); return t[0].toUpperCase() + t.slice(1); };
const FAMILY = { Legal: "scale", "Vendor onboarding": "building-2", Procurement: "package" };
function contractsView(arg) {
  const docs = SV.other, cur = docs.find(d => d.id === arg), type = d => SV.types[d.type] || {}, tag = d => badge(OST[otherStatus(d)], { exception: "bad", needs_review: "warn", needs_type: "warn", filed: "good" }[otherStatus(d)] || "");
  if (!cur) return { title: "Contracts", main: html`${head("Contracts and forms")}<div class="grid g3">${Object.keys(FAMILY).map(fam => { const g = docs.filter(d => type(d).family === fam), open = g.filter(d => !["filed", "rejected"].includes(otherStatus(d))).length; return html`<section class="card flush"><div class="card-head">${chip(FAMILY[fam], fam)}<span class="end">${open ? badge(`${open} open`, "warn") : badge("Done", "good")}</span></div><div class="list">${g.map(d => html`<a class="row" href="#contracts/${d.id}" style="min-height:92px"><span class="fill"><span style="display:block;font-weight:600;margin-bottom:6px">${d.title}</span>${tag(d)}<span class="small muted" style="margin-left:10px">${d.id}</span></span>${icon("chevron-right")}</a>`)}</div></section>`; })}</div>` };
  const st = otherStatus(cur), errs = cur.checks.filter(c => c.level === "error"), done = st === "filed" || st === "rejected", i = docs.indexOf(cur), T = type(cur);
  const bar = ask && ask.kind === "file-reject" ? html`<form data-form="file-reject"><label class="say" for="why">Reason, sent to the sender</label><input id="why" name="reason" required maxlength="300" autocomplete="off"><button class="btn go">Reject</button><button type="button" class="btn" data-act="cancel-ask">Cancel</button></form>` :
    done ? ui.files[cur.id] ? html`<button class="btn" data-act="unfile" data-arg="${cur.id}">${icon("undo-2")}Undo</button>` : "" : !can("document.approve") ? html`<span class="say">Filing needs a manager or the Controller.</span>` :
      html`${errs.length ? html`<span class="say">Can't be filed with an open problem.</span>` : ""}<button class="btn" data-act="ask-file-reject">Reject</button><button class="btn go" data-act="file" data-arg="${cur.id}" ${errs.length ? "disabled" : ""}>File</button>`;
  const step = (n, l, ic) => docs[n] ? html`<a class="btn icon sm ghost" href="#contracts/${docs[n].id}" aria-label="${l}">${icon(ic)}</a>` : html`<button class="btn icon sm ghost" disabled aria-label="${l}">${icon(ic)}</button>`;
  return { title: cur.title, main: html`<div class="doc"><div class="head"><a class="btn icon" href="#contracts" aria-label="Back to the list">${icon("arrow-left")}</a><div class="grow"><h1 class="long">${cur.title}</h1><p class="small">${cur.id} · ${T.label || "Unknown type"} <span style="margin-left:6px">${tag(cur)}</span></p></div><span class="pager">${step(i - 1, "Previous document", "chevron-left")}<span>${i + 1} of ${docs.length}</span>${step(i + 1, "Next document", "chevron-right")}</span></div>
    <section class="card flush stage" aria-label="Page"><div class="card-head"><span class="clip"><b>${T.label || "Document"}</b><span class="sub clip">${cur.sender} · ${day(cur.received_at)}</span></span></div><div class="paper" data-scroll="${"s" + cur.id}"><div class="page textpage">${cur.text.split("\n").map((l, i) => i ? html`<p>${l}</p>` : html`<h2>${l}</h2>`)}</div></div></section>
    <div class="stack">${cur.checks.length ? html`<section class="card flush checks">${cur.checks.map(c => html`<div class="prob"><span class="tile ${{ error: "bad", warn: "", info: "plain" }[c.level]}">${icon({ error: "circle-alert", warn: "triangle-alert", info: "info" }[c.level])}</span><div><h3>${plain(c.id)}</h3><p>${c.detail}</p></div></div>`)}</section>` : ""}
      <section class="card"><div class="card-head">${chip("scan-line", "Fields")}</div><dl class="facts">${Object.entries(cur.fields).map(([k, f]) => html`<div class="${k === "lines" || k === "title" || k === "address" ? "wide" : ""}"><dt>${plain(k)}</dt><dd>${showValue(k, f.value)}</dd></div>`)}</dl></section>
      <section class="card flush"><div class="prob"><span class="tile plain">${icon("send")}</span><div><h3>Goes to</h3><p>${cur.route}</p></div></div></section></div>
    <div class="acts" role="group" aria-label="Actions">${bar}</div></div>` };
}
Object.assign(ACTS, {
  file(id) { ui.files[id] = "filed"; audit("document.filed", id); save(); toast(`${id} filed.`); render(); },
  unfile(id) { delete ui.files[id]; audit("document.reopened", id); save(); render(); },
  "ask-file-reject": () => { ask = { kind: "file-reject" }; render(); $("#why").focus(); }
});
FORMS["file-reject"] = v => { const cur = SV.other.find(d => d.id === route().arg); ui.files[cur.id] = "rejected"; ask = null; audit("document.rejected", cur.id, v.reason); save(); toast(`${cur.id} rejected.`); render(); };

/* ---------- settings ---------- */
const PAGES = [["policy", "Policy", "scale"], ["people", "People", "users"], ["ledger", "Ledger", "book-open"], ["accuracy", "Accuracy", "target"], ["learning", "Learning", "graduation-cap"], ["audit", "Audit trail", "shield-check"], ["jobs", "Jobs", "layers"], ["digest", "Morning digest", "mail"], ["access", "API access", "key-round"], ["integrations", "Integrations", "plug"], ["logs", "Logs", "terminal"]];
const table = (head, rows, none) => rows.length ? html`<div class="scroll"><table><thead><tr>${head.map(h => html`<th class="${h[0] === ">" ? "r" : ""}">${h.replace(/^>/, "")}</th>`)}</tr></thead><tbody>${rows.map(r => html`<tr>${r.map((c, i) => html`<td class="${head[i][0] === ">" ? "r" : ""}">${c}</td>`)}</tr>`)}</tbody></table></div>` : empty(none || "Nothing yet");
const box2 = (i, title, body, right, pad) => html`<section class="card ${pad ? "" : "flush"}"><div class="card-head">${chip(i, title)}${right || ""}</div>${body}</section>`;
const docLink = id => /^D-/.test(id || "") ? html`<a href="#doc/${id}">${id}</a>` : /^C-|^W-|^P-/.test(id || "") ? html`<a href="#contracts/${id}">${id}</a>` : /^PR-/.test(id || "") ? html`<a href="#payments/${id}">${id}</a>` : id || "";
const clock = t => new Date(t * 1000).toISOString().slice(11, 16);
const RECORDED = html`<span class="muted small end">Recorded run, ${day(D.master.policy.today)}</span>`;
const POLICY = [["auto_post_limit_cents", "Post without approval up to", "$", 100], ["price_tolerance_bps", "Price above the PO allowed", "%", 100], ["confidence_floor", "Ask a person below model confidence", "", 1], ["split_days", "Look for split bills within", "days", 1], ["stale_days", "Flag invoices older than", "days", 1], ["bank_cooloff_days", "Wait before paying a new account", "days", 1], ["cash_buffer_cents", "Cash reserve", "$", 100], ["capital_bps", "Cost of capital a year", "%", 100]];
const JOB_TONE = { done: "good", dead: "bad", queued: "warn", running: "warn" };
const SETTINGS = {
  policy() {
    const P = M().policy, ed = can("settings.edit"), dis = ed ? "" : "disabled";
    return html`${box2("scale", "Policy", html`<div class="form">${POLICY.map(([k, l, unit, div]) => html`<label for="p-${k}">${l}</label><span class="unit"><input id="p-${k}" type="number" min="0" step="any" value="${P[k] / div}" data-change="policy" data-arg="${k}" ${dis}><i>${unit}</i></span>`)}
      <label for="p-closed_through">Books closed through</label><span><input id="p-closed_through" type="date" value="${P.closed_through}" data-change="policy" data-arg="closed_through" ${dis}></span>
      <label for="p-ledger">Accounting system</label><span><select id="p-ledger" data-change="policy" data-arg="ledger" ${dis}>${["QuickBooks Online", "Xero"].map(x => html`<option ${P.ledger === x ? "selected" : ""}>${x}</option>`)}</select></span></div>`, ed ? "" : html`<span class="end">${badge("Only the Controller edits", "warn")}</span>`, true)}
      <section class="card"><div class="card-head" style="margin:0">${chip("rotate-ccw", "Demo")}<button class="btn end" data-act="reset">Reset the demo</button></div></section>`;
  },
  people: () => html`${box2("users", "People", html`<div class="list">${Object.entries(SV.users).map(([k, u]) => { const m = M().users[k]; return html`<div>${avatar(u.name)}<span class="fill"><b>${u.name}</b><span class="sub">${u.role}</span></span><span style="text-align:right"><b class="num">${m && m.limit_cents ? money0(m.limit_cents) : "No approvals"}</b><span class="sub">${m && m.can_override.length ? `can accept ${plural(m.can_override.length, "kind")} of problem` : "can't accept problems"}</span></span></div>`; })}</div>`)}
    ${box2("shield-check", "Permissions", table(["Action", ...SV.roles.roles], Object.entries(SV.roles.actions).map(([a, v]) => [plain(a.replace(".", ": ")), ...v.map(x => x ? html`<span style="color:var(--good)">${icon("check")}<span class="skip">Yes</span></span>` : "")])))}`,
  ledger() {
    const xs = desk.items.filter(x => x.status === "posted" || x.status === "approved").reverse(), sel = xs.find(x => x.id === ui.sent) || xs[0];
    return html`${box2("book-open", "Ledger", table(["Reference", "Vendor", "Approved by", ">Amount", ""], xs.map(x => { const f = x.ex.fields; return [html`<b class="nw">${x.posted_ref || STATUS[x.status]}</b><span class="sub">${docLink(x.id)}</span>`, html`${f.vendor_name.value}<span class="sub">${f.invoice_number.value}</span>`, x.approved_by === "auto" ? badge("Policy") : first(x.approved_by), html`<b>${fmt(x.ex.short ? x.ex.short.payable : f.total.value, f.currency.value)}</b>`, html`<button class="btn sm" data-act="sent" data-arg="${x.id}" ${sel === x ? html`aria-pressed="true"` : ""}>Request</button>`]; }), "Nothing posted yet"), html`<div class="acts end"><label class="tick"><input id="outage" type="checkbox" data-change="outage" ${ui.outage ? "checked" : ""}> Ledger offline</label><button class="btn sm" data-act="csv">${icon("download")}CSV</button></div>`)}
      ${sel ? box2("terminal", `Request for ${sel.id}`, html`<pre tabindex="0">${JSON.stringify(desk[ui.payload](sel), null, 2)}</pre>`, html`<select id="payload" class="end" data-change="payload" aria-label="Format" style="width:190px"><option value="qbo" ${ui.payload === "qbo" ? "selected" : ""}>QuickBooks Online</option><option value="xero" ${ui.payload === "xero" ? "selected" : ""}>Xero</option></select>`, true) : ""}`;
  },
  accuracy() {
    const s = D.score, lab = k => (FIELDS.find(x => x[0] === k) || [k, k])[1], stat = (l, v, c) => html`<div class="card kpi"><span class="label"><span class="dot" style="--c:var(${c})"></span>${l}</span><span class="big">${v}</span></div>`;
    return html`<div class="grid g4">${stat("Planted problems caught", `${s.planted_caught} of ${s.planted}`, "--good")}${stat("Clean bills stopped", `${s.false_alarms} of ${s.clean}`, "--a2")}${stat("Wrong readings that could post", s.wrong_through, "--bad")}${stat("Bills that needed nobody", `${s.straight_through} of ${s.bills}`, "--line-a")}</div>
      ${box2("target", "Sample readings that match", html`<div class="kinds">${Object.entries(s.field_accuracy).sort((a, b) => a[1] - b[1]).map(([k, v]) => html`<div><div class="t"><b>${lab(k)}</b><span class="num">${(v * 100).toFixed(1)}%</span></div><div class="bar"><i style="width:${v * 100}%"></i></div></div>`)}</div>`, html`<span class="muted small end">${s.documents} documents, scored on every build</span>`, true)}
      ${box2("file-check", "Documents", table(["Case", "Result", "Sample reading"], s.rows.map(r => [html`<b>${r.title}</b><span class="sub">${docLink(r.id)}</span>`, r.ok ? pill(r.got) : badge(`Wrong: ${STATUS[r.got]}`, "bad"), r.model_wrong.length ? `Misread ${r.model_wrong.map(lab).join(", ").toLowerCase()}` : ""])))}`;
  },
  learning() {
    const vn = v => (M().vendors[v] || {}).name || v, odd = Object.entries(SV.signals).filter(([, g]) => g.unusual), rules = SV.gl_rules.filter(r => r.weight >= 4 && r.gl !== (M().vendors[r.vendor] || {}).gl), top = Math.max(1, ...Object.values(SV.spend).map(x => x.high));
    return html`${box2("trending-down", "Unusual amounts", table(["Document", "Reason", ">Usual range"], odd.map(([id, g]) => [docLink(id), g.why, html`<span class="nw">${fmt(g.low)} to ${fmt(g.high)}</span>`])), RECORDED)}
      ${box2("sparkles", "Coding from past corrections", table(["Line", "From", "To", "By", ""], SV.gl_batches.flatMap(b => b.changes.map(c => [html`<b>${c.description}</b><span class="sub">${docLink(c.doc)}</span>`, `${c.from} ${M().gl[c.from]}`, `${c.gl} ${M().gl[c.gl]}`, first(b.by), ui.glUndo[b.id] ? badge("Undone") : acting() ? html`<button class="btn sm" data-act="gl-undo" data-arg="${b.id}">Undo</button>` : ""]))))}
      ${box2("graduation-cap", "Words that decide the account", table(["Vendor", "Word", "Account", ">Times seen"], rules.map(r => [vn(r.vendor), html`<b>${r.token}</b>`, `${r.gl} ${M().gl[r.gl]}`, r.weight])))}
      ${box2("receipt", "Usual bills", html`<div class="kinds">${Object.entries(SV.spend).sort((a, b) => b[1].usual - a[1].usual).map(([v, x]) => html`<div data-tip="${`${vn(v)}\n${fmt(x.low)} to ${fmt(x.high)}\n${x.bills} bills`}"><div class="t"><b>${vn(v)}</b><span class="num">${fmt(x.usual)}</span></div><div class="bar"><i style="width:${Math.max(1, (x.high - x.low) / top * 100)}%;margin-left:${Math.min(98, x.low / top * 100)}%"></i></div></div>`)}</div>`, "", true)}`;
  },
  audit() {
    const mine = desk.items.flatMap(x => x.log.filter(e => e.who !== "system" && e.who !== "model").map(e => ({ at: e.at, who: e.who, action: e.action, target: x.id, detail: e.detail }))).concat(ui.audit).sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0));
    return html`${box2("history", "This browser", table(["Who", "Action", "On", "Detail"], mine.map(e => [html`<b>${nameOf(e.who)}</b><span class="sub nw">${(e.at || "").replace("T", " ")}</span>`, plain(e.action.replace(".", ": ")), docLink(e.target), e.detail]), "No changes yet"))}
      ${box2("shield-check", "Service", html`<div class="prob"><span class="tile good">${icon("link")}</span><div><h3>Hash chain ${SV.audit_ok.ok ? "intact" : "broken"}</h3><p>On a copy with entry ${SV.tamper.edited} edited, the check stops at entry ${SV.tamper.broken_at}.</p></div></div>${table(["Time", "Who", "Action", "On", "Hash"], SV.audit.map(e => [clock(e.at), html`<b>${nameOf(e.actor)}</b>`, plain(e.action.replace(".", ": ")), docLink(e.target), html`<code>${e.hash.slice(0, 10)}</code>`]))}`, RECORDED)}`;
  },
  jobs() {
    const jobs = SV.jobs.map(j => ({ ...j, status: ui.jobs[j.id] || j.status })), dead = jobs.filter(j => j.status === "dead"), again = jobs.filter(j => j.attempts > 1 && j.status === "done");
    const cols = ["Job", "On", ">Tries", "Status"], row = j => [html`<b>${plain(j.kind.replace(".", ": "))}</b><span class="sub">No. ${j.id}</span>`, docLink(j.payload.id) || j.payload.source || "", j.attempts, badge(plain(j.status), JOB_TONE[j.status] || "")];
    return html`${dead.length ? html`<section class="card flush">${dead.map(j => html`<div class="prob"><span class="tile bad">${icon("circle-alert")}</span><div><h3>${plain(j.kind.replace(".", ": "))} ${docLink(j.payload.id)}</h3><p>${j.last_error}. Tried ${plural(j.attempts, "time")}.</p><div class="fixes">${can("jobs.manage") ? html`<button class="btn" data-act="drop-job" data-arg="${j.id}">Drop</button>` : badge("Only the Controller drops jobs")}</div></div></div>`)}</section>` : ""}
      ${again.length ? box2("rotate-ccw", "Recovered after a failure", table(cols, again.map(row))) : ""}${box2("layers", "All jobs", table(cols, jobs.map(row)), RECORDED)}`;
  },
  digest() {
    const d = SV.digest, bits = d ? d.text.split("\n").filter(Boolean) : [], link = s => s.replace(/\*/g, "").split(/(\bD-\d{4}\b|\bC-\d{3}\b)/).map(x => /^[DC]-\d+$/.test(x) ? docLink(x) : x);
    return box2("mail", "Morning digest", d ? html`<div class="letter">${bits.map(l => html`<p>${link(l)}</p>`)}</div>` : empty("No digest yet today"), d ? html`<span class="muted small end">${SV.settings.notify_channel}, ${day(d.date)}</span>` : "", true);
  },
  access() {
    const keys = SV.keys.map(k => ({ ...k, revoked_at: ui.revoked[k.id] ? 1 : k.revoked_at })).concat(ui.keys), ed = can("settings.edit");
    return html`${newKey ? box2("key-round", "New key", html`<p style="margin-bottom:12px">Copy it now. It isn't shown again.</p><pre tabindex="0">${newKey}</pre>`, html`<button class="btn sm end" data-act="key-done">Done</button>`, true) : ""}
      ${box2("key-round", "API keys", html`${table(["Used by", "Key", "Acts as", "Status", ""], keys.map(k => [html`<b>${k.label}</b><span class="sub">by ${first(k.created_by)}</span>`, html`<code>${k.prefix}…</code>`, nameOf(k.user_id), k.revoked_at ? badge("Revoked") : badge("Active", "good"), !k.revoked_at && ed ? html`<button class="btn sm" data-act="revoke" data-arg="${k.id}">Revoke</button>` : ""]))}
      ${ed ? html`<form data-form="key" class="formrow" style="padding:18px 24px;border-top:1px solid var(--line)"><div><label class="lab" for="kl">Used by</label><input id="kl" name="label" required maxlength="80" autocomplete="off"></div><div><label class="lab" for="ku">Acts as</label><select id="ku" name="user">${Object.entries(SV.users).map(([k, u]) => html`<option value="${k}">${u.name}</option>`)}</select></div><button class="btn go">Create key</button></form>` : ""}`, ed ? "" : html`<span class="end">${badge("Only the Controller edits", "warn")}</span>`)}
      ${box2("link", "Webhooks received", table(["Event", "Source", "Outcome", "Reason"], SV.webhooks.map(w => [html`<b>${w.event_id || "None"}</b>`, plain(w.source), badge(plain(w.outcome), { accepted: "good", rejected: "bad" }[w.outcome] || ""), w.reason || (w.outcome === "duplicate" ? "Already accepted" : "")])))}
      ${box2("terminal", "Example", html`<pre tabindex="0">curl -H "X-API-Key: dk_…" "http://localhost:8000/api/documents?status=exception&limit=20"
curl -X POST -H "X-API-Key: dk_…" -H "If-Match: 3" -H "Content-Type: application/json" \\
  -d '{"field":"total","value":"1,183.00"}' http://localhost:8000/api/documents/D-1035/correct</pre>`, "", true)}`;
  },
  integrations: () => box2("plug", "Integrations", html`<div class="list">${SV.integrations.map(a => html`<div>${avatar(a.name, "sq")}<span class="fill"><b>${a.name}</b><span class="sub">${a.needs.length ? a.needs.join(", ") : "No credentials"}</span></span>${badge(plural(a.calls, "recorded call"))}</div>`)}</div>`, html`<span class="end">${badge("Stand-ins", "warn")}</span>`),
  logs: () => box2("terminal", "Logs", html`<pre tabindex="0">${SV.logs.map(l => JSON.stringify(l)).join("\n")}</pre>`, RECORDED, true)
};
function settingsView(arg) {
  const at = has(SETTINGS, arg) ? arg : "policy";
  return { title: PAGES.find(p => p[0] === at)[1], main: html`${head("Settings")}<div class="split set"><nav class="card pick" data-scroll="set" aria-label="Settings"><ul>${PAGES.map(([k, l, i]) => html`<li><a href="#settings/${k}" ${k === at ? html`aria-current="true"` : ""}><span class="tile plain">${icon(i)}</span><b>${l}</b></a></li>`)}</ul></nav><div class="stack">${SETTINGS[at]()}</div></div>` };
}
Object.assign(ACTS, {
  csv() {
    const rows = [["reference", "document", "vendor", "invoice", "date", "due", "currency", "total"]].concat(desk.items.filter(x => x.status === "posted").map(x => { const f = x.ex.fields; return [x.posted_ref, x.id, f.vendor_name.value, f.invoice_number.value, f.invoice_date.value, f.due_date.value, f.currency.value, (x.ex.short ? x.ex.short.payable : f.total.value) / 100]; }));
    download("posted-bills.csv", rows.map(r => r.map(c => `"${E.cell(c).replace(/"/g, '""')}"`).join(",")).join("\r\n"), "text/csv");
  },
  sent: id => { ui.sent = id; save(); render(); },
  "drop-job": id => { ui.jobs[id] = "dropped"; audit("job.drop", "job " + id); save(); toast(`Job ${id} dropped.`); render(); },
  "gl-undo": id => { const b = SV.gl_batches.find(x => x.id === id); if (attempt(() => { for (const c of b.changes) desk.correctLine(c.doc, person(), c.index, { gl: c.from }); })) { ui.glUndo[id] = true; audit("gl.undone", id); save(); toast("Coding undone."); } render(); },
  revoke: id => { if (SV.keys.some(k => String(k.id) === id)) ui.revoked[id] = true; ui.keys = ui.keys.map(k => String(k.id) === id ? { ...k, revoked_at: 1 } : k); audit("apikey.revoked", "key " + id); save(); toast("Key revoked."); render(); },
  "key-done": () => { newKey = null; render(); }
});
FORMS.key = v => {
  const abc = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789", id = 100 + ui.keys.length;
  newKey = "dk_" + [...crypto.getRandomValues(new Uint8Array(24))].map(x => abc[x % abc.length]).join("");
  ui.keys = ui.keys.concat([{ id, prefix: newKey.slice(0, 7), label: v.label.trim(), user_id: v.user, created_by: person(), revoked_at: null }]); audit("apikey.created", "key " + id, v.label); save(); render();
};
Object.assign(CHANGES, {
  outage(v) { ui.outage = v; if (!v) { const xs = desk.items.filter(x => x.status === "approved" && !timers[x.id]); xs.forEach(x => postNow(x.id)); if (xs.length) toast(`${plural(xs.length, "bill")} posted.`); } save(); render(); },
  payload: v => { ui.payload = v; save(); render(); },
  policy(v, k) {
    const row = POLICY.find(p => p[0] === k), old = M().policy[k];
    if (row) { v = +v * row[3]; if (!(v >= 0) || (k === "confidence_floor" && v > 1)) { toast("Enter a number that makes sense here.", { bad: true }); return render(); } if (k !== "confidence_floor") v = Math.round(v); }
    else if (k === "closed_through" && !R.day(v)) return render();
    M().policy[k] = v; if (k === "cash_buffer_cents") ui.buffer = null;
    desk.recheck(); audit("settings.changed", k, `${old} → ${v}`); save();
    for (const it of desk.items) if (it.status === "approved" && !timers[it.id]) postSoon(it.id);
    toast("Saved. Open documents were checked again."); render();
  }
});
start();
