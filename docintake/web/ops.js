/* Docket: contracts, tax forms and purchase orders (doctypes.py), and the Operations view over the
   service (service.py): background jobs, integrations, the audit log, roles and settings. The data is
   a real run of the service, recorded by the build; actions here change this browser's copy only. */
const SV = D.svc, OPS_KEY = "docket-ops-v1";
let O = (() => { try { return JSON.parse(localStorage.getItem(OPS_KEY)) || {}; } catch (e) { return {}; } })();
O.files = O.files || {}; O.jobs = O.jobs || {}; O.settings = O.settings || {}; O.audit = O.audit || [];
const saveOps = () => { try { localStorage.setItem(OPS_KEY, JSON.stringify(O)); } catch (e) { } };
const roleOf = u => (SV.users[u] || {}).role;
const can = (u, perm) => (SV.perms[perm] || []).includes(roleOf(u));
const when = t => new Date(t * 1000).toISOString().slice(11, 16);
const LEVEL = { error: "prob", warn: "prob warn", info: "prob info" };
const OST = { exception: ["Problem", "b-exception"], needs_review: ["To review", "b-needs_approval"], filed: ["Filed", "b-posted"], rejected: ["Rejected", "b-rejected"], needs_type: ["Pick a type", "b-on_hold"] };
function opsAudit(action, target, detail) { O.audit.unshift({ actor: S.user, role: roleOf(S.user), action, target, detail, at: Date.now() / 1000, local: true }); saveOps(); }
function otherStatus(d) { return O.files[d.id] || d.status; }

function library(arg) {
  const docs = SV.other, cur = docs.find(d => d.id === arg) || docs.find(d => otherStatus(d) === "exception") || docs[0];
  const T = SV.types[cur.type] || {}, st = otherStatus(cur), errs = cur.checks.filter(c => c.level === "error");
  const max = Math.max(1, ...Object.values(cur.scores));
  const fields = Object.entries(cur.fields).map(([k, f]) => `<div class="f"><label>${esc(k.replace(/_/g, " "))}</label><span class="num small">${esc(Array.isArray(f.value) ? f.value.map(l => `${l.qty} × ${l.desc} @ ${R.fmt(l.unit_price)}`).join("; ") : typeof f.value === "number" && /cap|total/.test(k) ? R.fmt(f.value) : f.value === null ? "—" : String(f.value))}</span><span></span></div>`).join("");
  return `<div class="desk lib"><aside class="tray"><div class="trayhead"><b>Contracts, tax forms and POs</b><div class="small mute">From Drive folders, the vendors@ inbox and uploads. Recognised by code from the page text.</div></div><div class="list">${["Legal", "Vendor onboarding", "Procurement"].map(fam => {
    const g = docs.filter(d => (SV.types[d.type] || {}).family === fam); return g.length ? `<div class="grouph">${fam}</div>` + g.map(d => { const s = OST[otherStatus(d)]; return `<a class="row ${d.id === cur.id ? "on" : ""}" href="#library/${d.id}"><span class="dot d-${{ exception: "exception", needs_review: "needs_approval", filed: "posted", rejected: "rejected" }[otherStatus(d)]}"></span><span><b class="num small">${d.id}</b> ${esc(d.title)}<br><span class="small mute">${esc(d.source)}</span></span><span class="badge ${s[1]}">${s[0]}</span></a>`; }).join("") : "";
  }).join("")}</div></aside>
  <section class="stage"><div class="page textpage"><div class="tp-head"><span class="num small">${esc(cur.source)} · ${esc(cur.sender)} · ${esc(cur.received_at.replace("T", " "))}</span></div>${cur.text.split("\n").map((l, i) => `<p class="${i === 0 ? "tp-title" : ""}">${esc(l)}</p>`).join("")}</div></section>
  <aside class="sheet"><div class="sheethead"><h1>${esc(cur.title)}</h1><div class="small mute">${esc(T.label || "Unknown type")} · ${esc(T.family || "")} · goes to: ${esc(cur.route)}</div></div><div class="sheetbody">
    <h2>Why code says it's a ${esc((T.label || "?").toLowerCase())}</h2>${Object.entries(cur.scores).filter(([, v]) => v).sort((a, b) => b[1] - a[1]).map(([t, v]) => `<div class="score"><span>${esc(SV.types[t].label)}</span><span class="bar"><i style="width:${v / max * 100}%"></i></span><span class="num small">${v}</span></div>`).join("")}
    <h2>Checks</h2>${cur.checks.length ? cur.checks.map(c => `<div class="${LEVEL[c.level]}"><b>${esc(c.id.replace(/_/g, " "))}</b> ${esc(c.detail)}</div>`).join("") : `<div class="prob info">No problems. Clean.</div>`}
    <h2>Fields read</h2>${fields}
    <h2>Fields this type keeps</h2><p class="small">${(T.fields || []).map(esc).join(" · ")}</p>
  </div><div class="foot">${st === "filed" || st === "rejected" ? `<span class="why">${OST[st][0]}.</span>` :
    can(S.user, "document.approve") ? `<button class="btn ok" data-file="${cur.id}" ${errs.length ? `disabled title="Fix or reject: an error check is open"` : ""}>File it</button><button class="btn no" data-ofreject="${cur.id}">Reject</button>${errs.length ? `<span class="why small">An error check is open, so it can't be filed.</span>` : ""}` :
      `<span class="why small">${esc(M.users[S.user]?.name || S.user)} can read this; filing needs the AP manager or Controller.</span>`}</div></aside></div>`;
}

function admin(arg) {
  const sub = arg || "jobs", tabs = [["jobs", "Jobs"], ["integrations", "Integrations"], ["audit", "Audit log"], ["roles", "Roles"], ["settings", "Settings"], ["logs", "Logs"]];
  const jobs = SV.jobs.map(j => ({ ...j, status: O.jobs[j.id] || j.status }));
  const counts = jobs.reduce((a, j) => (a[j.status] = (a[j.status] || 0) + 1, a), {});
  const retried = jobs.filter(j => j.attempts > 1).length;
  const head = `<div class="figs"><div class="fig"><b>${jobs.length}</b><span>jobs in this run</span></div><div class="fig"><b>${retried}</b><span>retried after an outage, then posted once</span></div><div class="fig"><b style="color:${counts.dead ? "var(--red)" : "inherit"}">${counts.dead || 0}</b><span>parked for a person</span></div><div class="fig"><b style="color:var(--green)">${SV.audit_ok.ok ? "Intact" : "Broken"}</b><span>audit chain, verified</span></div></div>`;
  let body = "";
  if (sub === "jobs") {
    const f = O.jobFilter || "all", list = jobs.filter(j => f === "all" || j.status === f || (f === "retried" && j.attempts > 1));
    body = `<p class="lede">Every piece of work runs as a job: polling an inbox, reading a document, posting a bill, sending a Slack note. Each has an idempotency key, so a webhook sent twice or a retry never posts a bill twice. Failures retry with backoff; work that can't succeed is parked here for a person.</p>
    <div class="chips">${["all", "retried", "dead", "dropped"].map(k => `<button class="chip ${f === k ? "on" : ""}" data-jobf="${k}">${k}</button>`).join("")}</div>
    ${jobs.filter(j => j.status === "dead").map(j => `<div class="prob" style="margin-top:10px"><b>Job ${j.id} · ${esc(j.kind)} · ${esc(j.payload.id || "")}</b> ${esc(j.last_error)}<div style="margin-top:6px">${can(S.user, "jobs.manage") ? `<button class="btn" data-jobact="retry:${j.id}">Retry</button> <button class="btn no" data-jobact="drop:${j.id}">Drop</button>` : `<span class="small">Only the Controller retries or drops jobs.</span>`}</div></div>`).join("")}
    <table style="margin-top:10px"><thead><tr><th>#</th><th>Kind</th><th>Target</th><th>Key</th><th class="r">Tries</th><th>Status</th><th>Result or error</th></tr></thead><tbody>${list.slice(0, 120).map(j => `<tr><td class="num small">${j.id}</td><td class="num small">${esc(j.kind)}</td><td class="num small">${esc(j.payload.id || j.payload.source || "")}</td><td class="num small mute">${esc(j.idempotency_key || "–")}</td><td class="r num">${j.attempts}</td><td><span class="badge b-${{ done: "posted", dead: "exception", retry: "needs_approval", dropped: "rejected", queued: "on_hold" }[j.status]}">${j.status}</span></td><td class="small">${esc(j.last_error && j.status !== "done" ? j.last_error : j.attempts > 1 ? "recovered after: QuickBooks 503" : j.result ? JSON.stringify(j.result).slice(0, 70) : "")}</td></tr>`).join("")}</tbody></table>`;
  } else if (sub === "integrations") {
    body = `<p class="lede">Each integration sits behind an adapter. The demo runs on mocks that record every call; with the client's credentials in the environment and <code>PRODUCT_LIVE=1</code>, the live client takes over and nothing else changes.</p><div class="cards">${SV.integrations.map(a => `<div class="card"><b>${esc(a.name)}</b><span class="badge b-posted">mock</span><div class="small mute">${a.calls} calls in this run</div><div class="small">Live needs: ${a.needs.length ? a.needs.map(n => `<code>${esc(n)}</code>`).join(" ") : "nothing"}</div></div>`).join("")}</div>`;
  } else if (sub === "audit") {
    const rows = O.audit.concat(SV.audit);
    body = `<p class="lede">Append-only. Each entry stores the hash of the one before, so changing or deleting any past entry breaks the chain from that point. <b>${SV.audit_ok.ok ? "Verified intact." : ""}</b> Tamper drill from the same run: editing entry ${SV.tamper.edited} was detected at entry ${SV.tamper.broken_at}.</p>
    <table><thead><tr><th>Time</th><th>Who</th><th>Role</th><th>Action</th><th>Target</th><th>Detail</th><th>Hash</th></tr></thead><tbody>${rows.slice(0, 150).map(e => `<tr><td class="num small">${e.local ? "now" : when(e.at)}</td><td>${esc((SV.users[e.actor] || {}).name || e.actor)}</td><td class="small">${esc(e.role || "")}</td><td class="num small">${esc(e.action)}</td><td class="num small">${esc(e.target || "")}</td><td class="small">${esc(typeof e.detail === "string" ? e.detail : JSON.stringify(e.detail || {}).slice(0, 90))}</td><td class="num small mute">${e.hash ? e.hash.slice(0, 10) : "local"}</td></tr>`).join("")}</tbody></table>`;
  } else if (sub === "roles") {
    const m = SV.roles;
    body = `<p class="lede">Who may do what. The API checks this on every request; the X-User header stands in for your SSO.</p><table><thead><tr><th>Action</th>${m.roles.map(r => `<th class="r">${esc(r)}</th>`).join("")}</tr></thead><tbody>${Object.entries(m.actions).map(([a, v]) => `<tr><td class="num small">${esc(a)}</td>${v.map(x => `<td class="r">${x ? "✓" : `<span class="mute">–</span>`}</td>`).join("")}</tr>`).join("")}</tbody></table>
    <h2>People</h2><table><tbody>${Object.entries(SV.users).map(([k, u]) => `<tr><td>${esc(u.name)}</td><td class="small">${esc(u.role)}</td></tr>`).join("")}</tbody></table>`;
  } else if (sub === "settings") {
    const st = { ...SV.settings, ...O.settings }, ed = can(S.user, "settings.edit");
    body = `<p class="lede">Service settings live in the database; every change is written to the audit log. ${ed ? "" : "Only the Controller can change them."}</p>
    <div class="set"><div><b>Accounting system</b><p>Where approved bills are posted.</p></div><select data-svc="ledger" ${ed ? "" : "disabled"}>${["quickbooks", "xero"].map(x => `<option ${st.ledger === x ? "selected" : ""}>${x}</option>`).join("")}</select></div>
    <div class="set"><div><b>Post clean bills automatically</b><p>Off: every bill waits for a person.</p></div><select data-svc="auto_post" ${ed ? "" : "disabled"}><option ${st.auto_post ? "selected" : ""}>true</option><option ${!st.auto_post ? "selected" : ""}>false</option></select></div>
    <div class="set"><div><b>Approval notifications</b><p>Slack channel for problems and approvals.</p></div><input data-svc="notify_channel" value="${esc(st.notify_channel)}" ${ed ? "" : "disabled"}></div>
    <div class="set"><div><b>Keep documents (days)</b><p>Seven years is the usual tax retention.</p></div><input type="number" data-svc="retention_days" value="${st.retention_days}" ${ed ? "" : "disabled"}></div>
    <h2>Intake sources</h2><p class="small">${st.intake_sources.map(esc).join("<br>")}</p>`;
  } else {
    body = `<p class="lede">Structured logs, one JSON object per line, ready for CloudWatch, Datadog or Loki.</p><pre>${SV.logs.map(l => esc(JSON.stringify(l))).join("\n")}</pre>`;
  }
  return `<div class="scroll"><div class="ledgerpage"><h1>Operations</h1>${head}<nav class="subtabs">${tabs.map(([k, l]) => `<a href="#admin/${k}" class="${sub === k ? "on" : ""}">${l}</a>`).join("")}</nav>${body}</div></div>`;
}

document.addEventListener("click", e => {
  const b = e.target.closest && e.target.closest("button");
  if (!b) return;
  if (b.dataset.file) { const id = b.dataset.file; O.files[id] = "filed"; opsAudit("document.filed", id, ""); toast(`${id} filed.`); render(); }
  else if (b.dataset.ofreject) { const id = b.dataset.ofreject; dialog(`Reject ${id}`, "Say why; the sender is told.", [["reason", "Reason"]], "Reject", v => { if (!v.reason.trim()) return "Say why."; O.files[id] = "rejected"; opsAudit("document.rejected", id, v.reason); render(); }); }
  else if (b.dataset.jobf) { O.jobFilter = b.dataset.jobf; render(); }
  else if (b.dataset.jobact) { const [what, id] = b.dataset.jobact.split(":"); O.jobs[id] = what === "retry" ? "done" : "dropped"; opsAudit("job." + what, "job:" + id, what === "retry" ? "re-queued; the bill is still routed, so it was refused again and filed as dropped" : ""); if (what === "retry") { O.jobs[id] = "dead"; toast("Retried: refused again (the statement isn't a bill). Drop it.", true); } else toast("Dropped."); render(); }
});
document.addEventListener("change", e => {
  const t = e.target; if (!t.dataset || !t.dataset.svc) return;
  if (!can(S.user, "settings.edit")) return toast("Only the Controller changes settings.", true);
  const v = t.dataset.svc === "auto_post" ? t.value === "true" : t.type === "number" ? +t.value : t.value;
  opsAudit("settings.changed", t.dataset.svc, `${JSON.stringify(SV.settings[t.dataset.svc])} → ${JSON.stringify(v)}`); O.settings[t.dataset.svc] = v; saveOps(); toast("Saved and audited."); render();
});
