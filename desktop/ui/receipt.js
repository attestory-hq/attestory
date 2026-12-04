// The receipt: what the core found, as HTML. The window shows it for a
// workbook the user picks; for a save checked automatically it is written as
// a standalone page to the app's data folder and opened in the browser.
// Everything shown comes from the core's report and the workbook as read; the
// receipt claims nothing the checks didn't establish.

import {audit, readWorkbook} from "./vendor/attestory-core.mjs";

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const LABEL = {passed: "Passed", failed: "Failed", incomplete: "Not checked", not_applicable: "Not applicable"};
const RESULT = {done: "Done", done_wrong: "Done wrong", not_done: "Not done", unverified: "Unverified"};
const MARK = {done: "✓", done_wrong: "✗", not_done: "✗", unverified: "–", passed: "✓", failed: "✗", incomplete: "–", not_applicable: "–"};

/**
 * Read and check two workbooks (original may be null), as the core's
 * auditFiles does, keeping what the receipt shows besides the report: how
 * many formulas the saved workbook has and how long the check took.
 */
export async function checkWorkbooks(original, edited, {artifact = null} = {}) {
  const started = performance.now();
  const baseline = original && original.byteLength ? await readWorkbook(original) : null;
  const candidate = await readWorkbook(edited);
  const report = audit(baseline, candidate, null, {artifact});
  const formulas = Object.values(candidate.cells).filter((cell) => cell.formula).length;
  return {report, facts: {formulas, ms: Math.max(1, Math.round(performance.now() - started))}};
}

/** Things that need attention or are worth a look, for the tray and the list. */
export function issueCount(report) {
  const count = report.findings.filter((f) => f.severity === "blocking" || f.severity === "review").length;
  return report.outcome === "FAIL" ? Math.max(1, count) : count;
}

/** The first problem and where it is, for the notification: "Formula replaced by a typed value at Revenue!B4." */
export function firstProblem(report) {
  const f = report.findings.find((x) => x.severity === "blocking") || report.findings.find((x) => x.severity === "review");
  return f ? `${f.title} at ${f.location}.` : null;
}

/** One line of figures for the tray popover. */
export function summaryLine(report, facts) {
  const typedOver = report.findings.filter((f) => f.kind === "formula_replaced").length;
  return [
    plural(facts.formulas, "formula", "formulas"),
    plural((report.direct_edits || []).length, "cell edited", "cells edited"),
    plural(typedOver, "formula typed over", "formulas typed over"),
  ].join(" • ");
}

function pillText(report) {
  const issues = issueCount(report);
  if (report.outcome === "PASS") return `PASS • ${plural(issues, "issue", "issues")}`;
  if (report.outcome === "FAIL") return `FAIL • ${plural(issues, "issue", "issues")} found`;
  return "NOT FULLY CHECKED";
}

// ------------------------------------------------------------------ parts

function shown(side) {
  if (!side) return `<span class="empty">empty</span>`;
  if (side.formula) return `<code>${esc(side.formula)}</code>`;
  const kind = side.value_type === "number" ? " (typed number)" : side.value_type === "text" ? " (text)" : "";
  return `<code>${esc(side.value)}</code>${kind}`;
}

function compare(f) {
  if (!f.before && !f.after) return "";
  return `<div class="compare"><div class="before"><span>Before</span>${shown(f.before)}</div>` +
    `<div class="vs">vs</div><div class="after"><span>After</span>${shown(f.after)}</div></div>`;
}

function card(f) {
  return `<article class="card ${esc(f.severity)}"><h4>${esc(f.title)} <span class="where">• ${esc(f.location)}</span></h4>` +
    compare(f) + `<p>${esc(f.explanation)}</p>` +
    (f.next_step ? `<p class="next">What to do: ${esc(f.next_step)}</p>` : "") + `</article>`;
}

function line(f) {
  return `<li><span class="grow"><b>${esc(f.title)}</b> <span class="where">${esc(f.location)}</span>` +
    `<br>${esc(f.explanation)}</span></li>`;
}

function listOf(title, items, render, open) {
  if (!items.length) return "";
  const body = items.slice(0, 100).map(render).join("") +
    (items.length > 100 ? `<p class="where">And ${items.length - 100} more.</p>` : "");
  return `<details class="panel"${open ? " open" : ""}><summary>${esc(title)} (${items.length})</summary>` +
    `<ul class="rows">${body}</ul></details>`;
}

function stats(report, facts) {
  const list = report.change_list;
  const current = list && list.status === "found" ? (list.requests || []).filter((r) => r.current) : [];
  const items = [
    ["✎", (report.direct_edits || []).length, "direct edit", "direct edits"],
    ["↳", (report.knock_on_changes || []).length, "knock-on change", "knock-on changes"],
  ];
  if (facts) items.push(["ƒx", facts.formulas, "formula in the workbook", "formulas in the workbook"]);
  const tiles = items.map(([icon, n, one, many]) =>
    `<div class="stat"><span class="icon">${icon}</span><span><b>${n}</b> ${esc(n === 1 ? one : many)}</span></div>`);
  if (current.length) {
    const done = current.filter((r) => r.result === "done").length;
    tiles.push(`<div class="stat"><span class="icon">✓</span><span><b>${done}</b> of <b>${current.length}</b> requests done</span></div>`);
  }
  return `<div class="stats">${tiles.join("")}</div>`;
}

function changeList(list) {
  if (!list) return "";
  if (list.status !== "found") return `<details class="panel"><summary>Requested changes</summary><p>${esc(list.reason)}</p></details>`;
  const rows = (list.requests || []).filter((r) => r.current).map((r) => {
    const detail = r.checks.filter((c) => c.result !== "passed" && c.detail).map((c) => c.detail).join(" ");
    return `<li><span class="mark ${esc(r.result)}" title="${esc(RESULT[r.result] || r.result)}">${MARK[r.result] || "–"}</span>` +
      `<span class="grow">${esc(r.id)}. ${esc(r.request)} <span class="st ${esc(r.result)}">${esc(RESULT[r.result] || r.result)}</span>` +
      (detail ? `<br><span class="where">${esc(detail)}</span>` : "") + `</span></li>`;
  }).join("");
  const unrequested = list.unrequested && list.unrequested.length
    ? `<p><b>Edited without a request:</b> ${esc(list.unrequested.slice(0, 20).join(", "))}</p>` : "";
  return `<details class="panel" open><summary>Requested changes (AI change list)</summary>` +
    `<p>${esc(list.summary || list.reason)}</p><ul class="rows">${rows}</ul>${unrequested}</details>`;
}

/** The receipt's body: shown in the window and in the standalone page. */
export function receiptHtml(report, facts = null) {
  const f = report.findings;
  const knockOn = new Set(report.knock_on_changes || []);
  const result = (x) => x.kind === "value_changed" && knockOn.has(x.location);
  const info = f.filter((x) => x.severity === "info");
  const checks = report.checks.map((c) =>
    `<li><span class="mark ${esc(c.status)}">${MARK[c.status] || "–"}</span><span class="grow">${esc(c.label)}` +
    ` <span class="st ${esc(c.status)}">${esc(LABEL[c.status] || c.status)}</span>` +
    `${c.detail ? `<br><span class="where">${esc(c.detail)}</span>` : ""}</span></li>`).join("");
  const calculated = report.calculated_results || [];
  return `<div class="receipt">` +
    `<p class="lead"><span class="pill ${esc(report.outcome)}">${esc(pillText(report))}</span> ${esc(report.headline)}</p>` +
    stats(report, facts) +
    f.filter((x) => x.severity === "blocking").map(card).join("") +
    f.filter((x) => x.severity === "review").map(card).join("") +
    changeList(report.change_list) +
    listOf("Other changes", info.filter((x) => !result(x)), line, false) +
    listOf("Values changed as a result", info.filter(result), line, false) +
    `<details class="panel"><summary>What was checked (${report.checks.length})</summary><ul class="rows">${checks}</ul></details>` +
    (calculated.length ? `<p class="where">${calculated.length} formula result(s) weren't saved in the file, so Attestory calculated them from the saved values.</p>` : "") +
    `<details class="panel"><summary>Not checked</summary><ul>${report.not_inspected.map((t) => `<li>${esc(t)}</li>`).join("")}</ul></details>` +
    `</div>`;
}

// ------------------------------------------------------------------ styles

/** The receipt's styles, scoped to .receipt and the page's header. */
export const RECEIPT_CSS = `
.receipt { --ink: #111318; --muted: #5f6570; --line: #e3e5e8; --pass: #12804a; --passbg: #dcf5e7;
  --fail: #c33b17; --failbg: #fde9e2; --warn: #8a5a00; --warnbg: #fdf0d2; --card: #fff; color: var(--ink); }
.receipt .lead { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; font-size: 17px; font-weight: 600; margin: 0 0 6px; }
.receipt .pill, .top .pill { display: inline-block; font-size: 14px; font-weight: 700; padding: 4px 12px; border-radius: 999px; color: #fff; white-space: nowrap; }
.receipt .pill.PASS, .top .pill.PASS { background: var(--pass, #12804a); }
.receipt .pill.FAIL, .top .pill.FAIL { background: var(--fail, #c33b17); }
.receipt .pill.INCOMPLETE, .top .pill.INCOMPLETE { background: #b07800; }
.receipt .where { color: var(--muted); font-size: 13px; }
.receipt .stats { display: flex; flex-wrap: wrap; margin: 14px 0; background: var(--card); border: 1px solid var(--line); border-radius: 8px; }
.receipt .stat { flex: 1 1 160px; display: flex; gap: 8px; align-items: center; padding: 10px 14px; border-right: 1px solid var(--line); }
.receipt .stat:last-child { border-right: 0; }
.receipt .stat .icon { display: inline-grid; place-items: center; width: 26px; height: 26px; border-radius: 6px; background: #fbf3c4; font-size: 13px; font-weight: 700; }
.receipt .card { background: var(--card); border: 1px solid var(--line); border-left: 4px solid var(--warn); border-radius: 8px; padding: 12px 16px; margin: 12px 0; box-shadow: 0 1px 2px rgba(0,0,0,.04); }
.receipt .card.blocking { border-left-color: var(--fail); }
.receipt .card h4 { margin: 0 0 8px; font-size: 14px; text-transform: uppercase; letter-spacing: .02em; }
.receipt .card h4 .where { text-transform: none; letter-spacing: 0; font-size: 14px; color: var(--ink); }
.receipt .card p { margin: 8px 0 0; }
.receipt .card .next { color: var(--muted); }
.receipt .compare { display: grid; grid-template-columns: 1fr auto 1fr; border: 1px solid var(--line); border-radius: 6px; overflow: hidden; }
.receipt .compare > div { padding: 8px 12px; overflow-wrap: anywhere; }
.receipt .compare span { display: block; font-size: 13px; color: var(--muted); }
.receipt .compare .before { background: #effaf2; } .receipt .compare .before code { color: var(--pass); }
.receipt .compare .after { background: #fdf0ec; } .receipt .compare .after code { color: var(--fail); }
.receipt .compare .vs { align-self: center; color: var(--muted); background: #fff; padding: 0 4px; }
.receipt code { font: 600 14px/1.4 ui-monospace, SFMono-Regular, Consolas, monospace; }
.receipt .empty { color: var(--muted); font-style: italic; }
.receipt .panel { background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 10px 16px; margin: 12px 0; }
.receipt .panel summary { font-weight: 700; cursor: pointer; }
.receipt ul.rows { list-style: none; padding: 0; margin: 8px 0 0; }
.receipt ul.rows li { display: flex; gap: 10px; padding: 6px 0; border-top: 1px solid var(--line); }
.receipt ul.rows li .grow { flex: 1; overflow-wrap: anywhere; }
.receipt .mark { width: 1.2em; font-weight: 800; text-align: center; color: var(--muted); }
.receipt .mark.done, .receipt .mark.passed { color: var(--pass); }
.receipt .mark.done_wrong, .receipt .mark.not_done, .receipt .mark.failed { color: var(--fail); }
.receipt .st { font-size: 12px; font-weight: 600; color: var(--muted); }
.receipt .st.done, .receipt .st.passed { color: var(--pass); } .receipt .st.failed, .receipt .st.done_wrong { color: var(--fail); }
.receipt .st.not_done, .receipt .st.incomplete { color: var(--warn); }
`;

const PAGE_CSS = `
body { margin: 0; font: 15px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; color: #111318; background: #fbfaee; }
.top { display: flex; flex-wrap: wrap; gap: 10px 18px; align-items: center; padding: 14px 28px; background: #fff; border-bottom: 1px solid #e3e5e8; }
.brand { display: flex; gap: 8px; align-items: center; font-size: 20px; font-weight: 800; padding-right: 18px; border-right: 1px solid #e3e5e8; }
.top h1 { margin: 0; font-size: 20px; }
.top .file { font-weight: 600; overflow-wrap: anywhere; }
.top .hash { font: 12px ui-monospace, Consolas, monospace; color: #fff; background: #3a3f47; padding: 4px 10px; border-radius: 999px; }
.top .local { margin-left: auto; color: #5f6570; font-size: 14px; }
main .lead .pill { display: none; } /* already in the header */
main { max-width: 940px; margin: 0 auto; padding: 18px 24px 70px; }
.meta { color: #5f6570; font-size: 13px; margin: 0 0 12px; overflow-wrap: anywhere; }
footer { position: fixed; bottom: 0; left: 0; right: 0; padding: 8px; text-align: center; font-size: 13px; color: #5f6570; background: #fff; border-top: 1px solid #e3e5e8; }
`;

// The tray glyph, as an inline picture (the page loads nothing).
const LOGO = `<svg width="26" height="26" viewBox="0 0 64 64" aria-hidden="true" fill="none" stroke="#e04a24" stroke-width="5">` +
  `<rect x="6" y="6" width="51" height="51" rx="3"/><path d="M28 6v51M43 6v51M6 27h51M6 42h51"/>` +
  `<path d="M11 22.5 17 10l6 12.5M13.4 18h7.2" stroke-width="4"/></svg>`;

/** A complete page for a save checked automatically. It loads nothing. */
export function receiptDocument(report, facts, {name, path, checkedAt, baselineAt}) {
  const sha = report.candidate_sha256 || "";
  return `<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">` +
    `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">` +
    `<meta name="viewport" content="width=device-width, initial-scale=1">` +
    `<title>${esc(report.outcome)}: ${esc(name)} (Attestory)</title><style>${PAGE_CSS}${RECEIPT_CSS}</style></head><body>` +
    `<header class="top"><span class="brand">${LOGO}Attestory</span><h1>Audit receipt</h1>` +
    `<span class="pill ${esc(report.outcome)}">${esc(pillText(report))}</span>` +
    `<span class="file">${esc(name)}</span>` +
    (sha ? `<span class="hash" title="SHA-256 of the saved file: ${esc(sha)}">sha256 ${esc(sha.slice(0, 4))}…${esc(sha.slice(-4))}</span>` : "") +
    `<span class="local">Checked on this computer in ${esc(facts.ms)} ms</span></header>` +
    `<main><p class="meta">${esc(path)}<br>Saved version checked ${esc(checkedAt)}, compared with the version ${esc(baselineAt)}.` +
    (sha ? `<br>SHA-256 of the saved file: ${esc(sha)}` : "") + `</p>` +
    receiptHtml(report, facts) + `</main>` +
    `<footer>Checked on this computer by the Attestory desktop app • Nothing was uploaded • This receipt isn't signed</footer>` +
    `</body></html>`;
}
