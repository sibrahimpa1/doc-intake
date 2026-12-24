/* Contracts and tax forms, and Settings. The jobs, keys, webhooks and logs shown here are a recorded run of the service. */
const OST = { exception: "Problem", needs_review: "To review", filed: "Filed", rejected: "Rejected", needs_type: "Pick a type" };
const otherStatus = d => ui.files[d.id] || d.status, showValue = (k, v) => Array.isArray(v) ? v.map(l => `${l.qty} × ${l.desc} at ${fmt(l.unit_price)}`).join("; ") : typeof v === "number" && /cap|total/.test(k) ? fmt(v) : v === null || v === "" ? "Not found" : v === true ? "Yes" : v === false ? "No" : String(v);
const plain = s => { const t = s.replace(/_/g, " ").replace(/^apikey/, "API key").replace(/^gl\b/, "coding"); return t[0].toUpperCase() + t.slice(1); };
function contractsView(arg) {
  const docs = SV.other, cur = docs.find(d => d.id === arg) || docs.find(d => otherStatus(d) === "exception") || docs[0], T = SV.types[cur.type] || {}, st = otherStatus(cur), errs = cur.checks.filter(c => c.level === "error"), done = st === "filed" || st === "rejected";
  const bar = ask && ask.kind === "file-reject" ? html`<form data-form="file-reject" class="say"><label for="why">Reason, sent to the sender</label><input id="why" name="reason" required maxlength="300" autocomplete="off"><button class="btn go">Reject</button><button type="button" class="btn" data-act="cancel-ask">Cancel</button></form>` :
    done ? html`<span class="say">${OST[st]}</span>${ui.files[cur.id] ? html`<button class="btn" data-act="unfile" data-arg="${cur.id}">Undo</button>` : ""}` : !can("document.approve") ? html`<span class="say">Filing needs a manager or the Controller.</span>` :
      html`${errs.length ? html`<span class="say">Can't be filed with an open problem.</span>` : ""}<button class="btn" data-act="ask-file-reject">Reject</button><button class="btn go" data-act="file" data-arg="${cur.id}" ${errs.length ? "disabled" : ""}>File</button>`;
  return { title: arg ? cur.title : "Contracts", bar, main: html`<div class="desk"><section class="tray" aria-label="Contracts and forms"><div class="list" data-scroll="c">${["Legal", "Vendor onboarding", "Procurement"].map(fam => { const g = docs.filter(d => (SV.types[d.type] || {}).family === fam); return g.length ? html`<h2>${fam}</h2><ul>${g.map(d => html`<li><a href="#contracts/${d.id}" ${d.id === cur.id ? html`aria-current="true"` : ""}><span class="v">${d.title}</span><span class="s">${d.id}</span><span class="s w">${OST[otherStatus(d)]}</span></a></li>`)}</ul>` : ""; })}</div></section>
    <section class="stage" data-scroll="${"s" + cur.id}" aria-label="Page"><p class="src"><span>${cur.id}</span><span>${cur.sender}</span><span>${day(cur.received_at)}</span></p><div class="page textpage">${cur.text.split("\n").map((l, i) => i ? html`<p>${l}</p>` : html`<h2>${l}</h2>`)}</div></section>
    <section class="sheet" aria-label="Details"><header><a class="back" href="#contracts">Contracts</a><h1>${cur.title}</h1><p><span>${T.label || "Unknown type"}</span> <span>${OST[st]}</span></p></header><div class="body" data-scroll="${"d" + cur.id}">
      ${cur.checks.length ? html`<ul class="probs">${cur.checks.map(c => html`<li class="${{ error: "block", warn: "warn", info: "note" }[c.level]}"><h3>${plain(c.id)}</h3><p>${c.detail}</p></li>`)}</ul>` : ""}
      <dl class="facts">${Object.entries(cur.fields).map(([k, f]) => html`<div><dt>${plain(k)}</dt><dd>${showValue(k, f.value)}</dd></div>`)}<div><dt>Goes to</dt><dd>${cur.route}</dd></div></dl></div></section></div>` };
}
Object.assign(ACTS, {
  file(id) { ui.files[id] = "filed"; audit("document.filed", id); save(); toast(`${id} filed.`); render(); },
  unfile(id) { delete ui.files[id]; audit("document.reopened", id); save(); render(); },
  "ask-file-reject": () => { ask = { kind: "file-reject" }; render(); $("#why").focus(); }
});
FORMS["file-reject"] = v => { const cur = SV.other.find(d => d.id === route().arg) || SV.other.find(d => otherStatus(d) === "exception") || SV.other[0]; ui.files[cur.id] = "rejected"; ask = null; audit("document.rejected", cur.id, v.reason); save(); toast(`${cur.id} rejected.`); render(); };

/* ---------- settings ---------- */
const PAGES = [["policy", "Policy"], ["people", "People"], ["ledger", "Ledger"], ["accuracy", "Accuracy"], ["learning", "Learning"], ["audit", "Audit trail"], ["jobs", "Jobs"], ["digest", "Morning digest"], ["access", "API access"], ["integrations", "Integrations"], ["logs", "Logs"]];
const table = (head, rows, empty) => rows.length ? html`<div class="wide"><table><thead><tr>${head.map(h => html`<th class="${h[0] === ">" ? "r" : ""}">${h.replace(/^>/, "")}</th>`)}</tr></thead><tbody>${rows.map(r => html`<tr>${r.map((c, i) => html`<td class="${head[i][0] === ">" ? "r num" : ""}">${c}</td>`)}</tr>`)}</tbody></table></div>` : html`<p class="empty">${empty || "Nothing yet."}</p>`;
const docLink = id => /^D-/.test(id || "") ? html`<a href="#doc/${id}">${id}</a>` : /^C-/.test(id || "") ? html`<a href="#contracts/${id}">${id}</a>` : /^PR-/.test(id || "") ? html`<a href="#payments/${id}">${id}</a>` : id || "";
const clock = t => new Date(t * 1000).toISOString().slice(11, 16);
const RECORDED = html`<p class="sub">Recorded run of the service, ${day(D.master.policy.today)}</p>`;
const POLICY = [["auto_post_limit_cents", "Post without approval up to", "$", 100], ["price_tolerance_bps", "Price above the PO allowed", "%", 100], ["confidence_floor", "Ask a person below model confidence", "", 1], ["split_days", "Look for split bills within", "days", 1], ["stale_days", "Flag invoices older than", "days", 1], ["bank_cooloff_days", "Wait before paying a new account", "days", 1], ["cash_buffer_cents", "Cash reserve", "$", 100], ["capital_bps", "Cost of capital a year", "%", 100]];
const SETTINGS = {
  policy() {
    const P = M().policy, ed = can("settings.edit"), dis = ed ? "" : "disabled";
    return html`<h1>Policy</h1>${ed ? "" : html`<p class="say">Only the Controller changes policy.</p>`}<div class="form">${POLICY.map(([k, l, unit, div]) => html`<label for="p-${k}">${l}</label><span><input id="p-${k}" type="number" min="0" step="any" value="${P[k] / div}" data-change="policy" data-arg="${k}" ${dis}> ${unit}</span>`)}
      <label for="p-closed_through">Books closed through</label><span><input id="p-closed_through" type="date" value="${P.closed_through}" data-change="policy" data-arg="closed_through" ${dis}></span>
      <label for="p-ledger">Accounting system</label><span><select id="p-ledger" data-change="policy" data-arg="ledger" ${dis}>${["QuickBooks Online", "Xero"].map(x => html`<option ${P.ledger === x ? "selected" : ""}>${x}</option>`)}</select></span></div>
      <h2>Demo</h2><button class="btn" data-act="reset">Reset the demo</button>`;
  },
  people: () => html`<h1>People</h1>${table(["Name", "Role", ">Approval limit", "Can accept"], Object.entries(SV.users).map(([k, u]) => { const m = M().users[k]; return [u.name, u.role, m && m.limit_cents ? fmt(m.limit_cents) : "None", m && m.can_override.length ? m.can_override.map(plain).join(", ") : "Nothing"]; }))}
    <h2>Permissions</h2>${table(["Action", ...SV.roles.roles], Object.entries(SV.roles.actions).map(([a, v]) => [plain(a.replace(".", ": ")), ...v.map(x => x ? "Yes" : "")]))}`,
  ledger(arg) {
    const xs = desk.items.filter(x => x.status === "posted" || x.status === "approved").reverse(), sel = xs.find(x => x.id === ui.sent) || xs[0];
    return html`<h1>Ledger</h1><div class="acts start"><button class="btn" data-act="csv">Export CSV</button><label class="tick"><input id="outage" type="checkbox" data-change="outage" ${ui.outage ? "checked" : ""}> Ledger offline</label></div>
      ${table(["Reference", "Vendor", "Invoice", "Approved by", ">Amount", ""], xs.map(x => { const f = x.ex.fields; return [html`<span class="nw">${x.posted_ref || STATUS[x.status]}</span>`, f.vendor_name.value, html`<a href="#doc/${x.id}">${f.invoice_number.value}</a>`, x.approved_by === "auto" ? "Policy" : first(x.approved_by), fmt(x.ex.short ? x.ex.short.payable : f.total.value, f.currency.value), html`<button class="link" data-act="sent" data-arg="${x.id}" ${sel === x ? html`aria-pressed="true"` : ""}>Request</button>`]; }), "Nothing posted yet.")}
      ${sel ? html`<h2>Request for ${sel.id}</h2><select id="payload" data-change="payload" aria-label="Format"><option value="qbo" ${ui.payload === "qbo" ? "selected" : ""}>QuickBooks Online</option><option value="xero" ${ui.payload === "xero" ? "selected" : ""}>Xero</option></select><pre tabindex="0">${JSON.stringify(desk[ui.payload](sel), null, 2)}</pre>` : ""}`;
  },
  accuracy() {
    const s = D.score, lab = k => (FIELDS.find(x => x[0] === k) || [k, k])[1];
    return html`<h1>Accuracy</h1><p class="sub">${s.documents} documents with hand-set answers and sample readings, scored on every build</p>${table(["Measure", ">Result"], [["Planted problems caught", `${s.planted_caught} of ${s.planted}`], ["Clean bills stopped by mistake", `${s.false_alarms} of ${s.clean}`], ["Wrong readings that could be posted", String(s.wrong_through)], ["Bills that needed nobody", `${s.straight_through} of ${s.bills}`]])}
      <h2>Sample readings that match</h2>${table(["Field", ">Correct"], Object.entries(s.field_accuracy).sort((a, b) => a[1] - b[1]).map(([k, v]) => [lab(k), (v * 100).toFixed(1) + "%"]))}
      <h2>Documents</h2>${table(["Document", "Case", "Result", "Sample reading"], s.rows.map(r => [docLink(r.id), r.title, r.ok ? STATUS[r.got] : `Wrong: ${STATUS[r.got]}`, r.model_wrong.length ? `Misread ${r.model_wrong.map(lab).join(", ").toLowerCase()}` : ""]))}`;
  },
  learning() {
    const vn = v => (M().vendors[v] || {}).name || v, odd = Object.entries(SV.signals).filter(([, g]) => g.unusual), rules = SV.gl_rules.filter(r => r.weight >= 4 && r.gl !== (M().vendors[r.vendor] || {}).gl);
    return html`<h1>Learning</h1>${RECORDED}<h2>Unusual amounts</h2>${table(["Document", "Reason", ">Usual low", ">Usual high"], odd.map(([id, g]) => [docLink(id), g.why, fmt(g.low), fmt(g.high)]))}
      <h2>Coding applied from past corrections</h2>${table(["Document", "Line", "From", "To", "By", ""], SV.gl_batches.flatMap(b => b.changes.map(c => [docLink(c.doc), c.description, `${c.from} ${M().gl[c.from]}`, `${c.gl} ${M().gl[c.gl]}`, first(b.by), ui.glUndo[b.id] ? "Undone" : acting() ? html`<button class="link" data-act="gl-undo" data-arg="${b.id}">Undo</button>` : ""])))}
      <h2>Words that decide the account</h2>${table(["Vendor", "Word", "Account", ">Times seen"], rules.map(r => [vn(r.vendor), r.token, `${r.gl} ${M().gl[r.gl]}`, r.weight]))}
      <h2>Usual bills</h2>${table(["Vendor", ">Usual", ">Lowest", ">Highest", ">Bills"], Object.entries(SV.spend).map(([v, x]) => [vn(v), fmt(x.usual), fmt(x.low), fmt(x.high), x.bills]))}`;
  },
  audit() {
    const mine = desk.items.flatMap(x => x.log.filter(e => e.who !== "system" && e.who !== "model").map(e => ({ at: e.at, who: e.who, action: e.action, target: x.id, detail: e.detail }))).concat(ui.audit).sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0));
    return html`<h1>Audit trail</h1><h2>This browser</h2>${table(["When", "Who", "Action", "On", "Detail"], mine.map(e => [(e.at || "").replace("T", " "), nameOf(e.who), plain(e.action.replace(".", ": ")), docLink(e.target), e.detail]), "No changes yet.")}
      <h2>Service</h2><p class="sub">Recorded run, ${day(D.master.policy.today)}. Hash chain ${SV.audit_ok.ok ? "intact" : "broken"}. On a copy with entry ${SV.tamper.edited} edited, the check stops at entry ${SV.tamper.broken_at}.</p>${table(["Time", "Who", "Action", "On", "Hash"], SV.audit.map(e => [clock(e.at), nameOf(e.actor), plain(e.action.replace(".", ": ")), docLink(e.target), html`<code>${e.hash.slice(0, 10)}</code>`]))}`;
  },
  jobs() {
    const jobs = SV.jobs.map(j => ({ ...j, status: ui.jobs[j.id] || j.status })), dead = jobs.filter(j => j.status === "dead"), again = jobs.filter(j => j.attempts > 1 && j.status === "done");
    const row = j => [j.id, plain(j.kind.replace(".", ": ")), docLink(j.payload.id) || j.payload.source || "", j.attempts, plain(j.status)];
    return html`<h1>Jobs</h1>${RECORDED}${dead.length ? html`<h2>Need a person</h2><ul class="probs">${dead.map(j => html`<li class="block"><h3>${plain(j.kind.replace(".", ": "))} ${docLink(j.payload.id)}</h3><p>${j.last_error}. Tried ${plural(j.attempts, "time")}.</p>${can("jobs.manage") ? html`<div class="fixes"><button class="btn" data-act="drop-job" data-arg="${j.id}">Drop</button></div>` : html`<p class="needs">Only the Controller drops jobs.</p>`}</li>`)}</ul>` : ""}
      ${again.length ? html`<h2>Recovered after a failure</h2>${table([">Job", "Kind", "On", ">Tries", "Status"], again.map(row))}` : ""}<h2>All</h2>${table([">Job", "Kind", "On", ">Tries", "Status"], jobs.map(row))}`;
  },
  digest() {
    const d = SV.digest, bits = d ? d.text.split("\n").filter(Boolean) : [], link = s => s.replace(/\*/g, "").split(/(\bD-\d{4}\b|\bC-\d{3}\b)/).map(x => /^[DC]-\d+$/.test(x) ? docLink(x) : x);
    return html`<h1>Morning digest</h1>${d ? html`<p class="sub">Sent to ${SV.settings.notify_channel}, ${day(d.date)}</p><div class="letter">${bits.map(l => html`<p>${link(l)}</p>`)}</div>` : html`<p class="empty">No digest yet today.</p>`}`;
  },
  access() {
    const keys = SV.keys.map(k => ({ ...k, revoked_at: ui.revoked[k.id] ? 1 : k.revoked_at })).concat(ui.keys), ed = can("settings.edit");
    return html`<h1>API access</h1>${newKey ? html`<div class="once"><p>Copy it now. It isn't shown again.</p><pre tabindex="0">${newKey}</pre><button class="btn" data-act="key-done">Done</button></div>` : ""}
      ${table(["Key", "Used by", "Acts as", "Created by", "Status", ""], keys.map(k => [html`<code>${k.prefix}</code>`, k.label, nameOf(k.user_id), nameOf(k.created_by), k.revoked_at ? "Revoked" : "Active", !k.revoked_at && ed ? html`<button class="link" data-act="revoke" data-arg="${k.id}">Revoke</button>` : ""]))}
      ${ed ? html`<form data-form="key" class="acts start"><label for="kl">Used by</label><input id="kl" name="label" required maxlength="80" autocomplete="off"><label for="ku">Acts as</label><select id="ku" name="user">${Object.entries(SV.users).map(([k, u]) => html`<option value="${k}">${u.name}</option>`)}</select><button class="btn">Create key</button></form>` : html`<p class="say">Only the Controller creates or revokes keys.</p>`}
      <h2>Webhooks received</h2>${table([">No.", "Source", "Event", "Outcome", "Reason"], SV.webhooks.map(w => [w.seq, plain(w.source), w.event_id || "", plain(w.outcome), w.reason || (w.outcome === "duplicate" ? "Already accepted" : "")]))}
      <h2>Example</h2><pre tabindex="0">curl -H "X-API-Key: dk_…" "http://localhost:8000/api/documents?status=exception&limit=20"
curl -X POST -H "X-API-Key: dk_…" -H "If-Match: 3" -H "Content-Type: application/json" \\
  -d '{"field":"total","value":"1,183.00"}' http://localhost:8000/api/documents/D-1035/correct</pre>`;
  },
  integrations: () => html`<h1>Integrations</h1><p class="sub">This demo runs on stand-ins that record every call</p>${table(["System", ">Calls", "Needs"], SV.integrations.map(a => [a.name, a.calls, a.needs.length ? a.needs.map((n, i) => html`${i ? ", " : ""}<code>${n}</code>`) : "Nothing"]))}`,
  logs: () => html`<h1>Logs</h1>${RECORDED}<pre tabindex="0">${SV.logs.map(l => JSON.stringify(l)).join("\n")}</pre>`
};
function settingsView(arg) {
  const at = SETTINGS[arg] ? arg : "policy";
  return { title: PAGES.find(p => p[0] === at)[1], main: html`<div class="split set"><nav class="list pick" data-scroll="set" aria-label="Settings"><ul>${PAGES.map(([k, l]) => html`<li><a href="#settings/${k}" ${k === at ? html`aria-current="true"` : ""}><span class="v">${l}</span></a></li>`)}</ul></nav><div class="page-scroll" data-scroll="${"x" + at}"><div class="wrap"><a class="back" href="#settings">Settings</a>${SETTINGS[at]()}</div></div></div>` };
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
