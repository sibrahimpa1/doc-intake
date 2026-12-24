/* A vendor's statement beside our books: what makes the two balances differ, line by line, and the message that asks for the rest. */
const KIND = { match: ["Agrees", "good"], review: ["In review", "warn"], missing: ["Missing", "bad"], credit: ["Missing credit", "bad"], differs: ["Differs", "bad"], short: ["Debit note", "warn"], paid: ["Paid", "good"],
  rejected: ["Rejected", ""], repeat: ["Listed twice", "bad"], unread: ["Not on the page", "bad"], later: ["Newer", ""], extra: ["Only in our books", "warn"] };
const isStatement = it => it.ex.doc_type === "statement";
const statements = () => desk.items.filter(isStatement).map(it => { const r = desk.statement(it.id); return { it, r, gap: r.theirs - r.ours }; });
const apart = (r, gap) => gap ? badge(`${fmt(Math.abs(gap), r.currency)} apart`, "warn") : badge("Agrees", "good");
const statementNote = it => { const r = desk.statement(it.id), gap = r.theirs - r.ours; return gap ? `${fmt(Math.abs(gap), r.currency)} apart` : "Agrees with our books"; };

/* From our balance to theirs: each reason starts where the one before it ended. */
function bridge(r) {
  const rows = [["Our books", r.ours, 0, r.ours, "ours"]];
  let at = r.ours;
  for (const b of r.bridge) { rows.push([b.label, b.cents, at, at + b.cents, b.kind === "review" ? "wait" : b.cents < 0 ? "less" : "more"]); at += b.cents; }
  rows.push(["Their statement", r.theirs, 0, r.theirs, "theirs"]);
  const lo = Math.min(0, ...rows.map(x => Math.min(x[2], x[3]))), span = Math.max(1, ...rows.map(x => Math.max(x[2], x[3]))) - lo, pc = v => (v - lo) / span * 100;
  return html`<ul class="bridge">${rows.map(([l, c, a, b, k], i) => {
    const end = !i || i === rows.length - 1;
    return html`<li class="${k} ${end ? "tot" : ""}"><span>${l}</span><span class="track"><i style="left:${pc(Math.min(a, b))}%;width:${Math.abs(pc(a) - pc(b))}%"></i></span><b class="num">${!end && c > 0 ? "+" : ""}${fmt(c, r.currency)}</b></li>`;
  })}</ul>`;
}
function statementSheet(it) {
  const r = desk.statement(it.id), v = M().vendors[r.vendor], agree = r.lines.filter(l => l.kind === "match").length;
  const line = l => {
    const [word, tone] = KIND[l.kind], mine = ["later", "extra"].includes(l.kind);
    return html`<tr data-ref="${mine ? "" : l.ref}"><td><b class="nw">${l.id && has(desk.s.items, l.id) ? html`<a href="#doc/${l.id}">${l.ref}</a>` : l.ref}</b><span class="sub">${l.note || l.desc}</span></td><td>${badge(word, tone)}</td><td class="r" data-l="Theirs">${mine ? "" : fmt(l.theirs, r.currency)}</td><td class="r ${["differs", "extra"].includes(l.kind) ? "off" : ""}" data-l="Ours">${l.ours ? fmt(l.ours, r.currency) : ""}</td></tr>`;
  };
  return html`<div class="stack">
    <section class="card sum recon"><div class="card-head">${chip("scale", "Statement check")}<span class="end">${v ? apart(r, r.theirs - r.ours) : ""}</span></div>${v ? bridge(r) : empty("This vendor isn't in the vendor file")}</section>
    <section class="card flush"><div class="card-head">${chip("list-checks", "Line by line")}<span class="muted small">${agree} of ${r.lines.length} agree</span></div>${r.lines.length ? html`<div class="scroll fit"><table class="recon-lines"><thead><tr><th>Number</th><th>Result</th><th class="r">Theirs</th><th class="r">Ours</th></tr></thead><tbody>${r.lines.map(line)}</tbody></table></div>` : empty("No lines on this statement")}</section>
    ${r.message && v ? html`<section class="card"><div class="card-head">${chip("mail", `Message to ${v.name}`)}<button class="btn sm end" data-act="copy-message">${icon("copy")}Copy</button></div><p class="message">${r.message}</p></section>` : ""}</div>`;
}
/* The same facts on the vendor's page and on the overview. */
function statementCard(list, named) {
  return list.length ? html`<section class="card flush"><div class="card-head">${chip("scale", "Statements")}</div><div class="list">${list.map(({ it, r, gap }) => html`<a class="row" href="#doc/${it.id}">${named ? avatar(it.ex.fields.vendor_name.value, "sq") : ""}<span class="fill"><b>${named ? it.ex.fields.vendor_name.value : it.ex.fields.invoice_number.value || it.id}</b><span class="sub">${named ? `${fmt(Math.abs(gap), r.currency)} apart` : `${fmt(r.theirs, r.currency)}${r.date ? `, ${day(r.date)}` : ""}`}</span></span>${named ? "" : apart(r, gap)}${icon("chevron-right")}</a>`)}</div></section>` : "";
}
ACTS["copy-message"] = async () => {
  try {
    await navigator.clipboard.writeText(desk.statement(current).message);
    audit("statement.message_copied", current); save(); toast("Message copied.");
  } catch (e) { toast("Copying isn't allowed here. Select the text instead.", { bad: true }); }
};
