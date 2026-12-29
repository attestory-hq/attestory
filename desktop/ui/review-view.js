import {alertKey, consolidate, describeReview, groupFindings} from "./review.js";

export const esc = v => String(v ?? "").replace(/[&<>"']/g, c =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

export function jumpButton(location, canNavigate) {
  const match = /^(.+)!([A-Z]{1,3}[1-9][0-9]{0,6})$/.exec(location);
  if (!match || !canNavigate) return "";
  return `<button type="button" class="jump" data-cell="${match[2]}" data-sheet="${esc(match[1])}">Go to cell</button>`;
}

const value = v => v == null ? '<i>Empty</i>' : esc(typeof v === "string" && v === "" ? '""' : v);
// Only highlight changed references when the rest of the formula is identical.
// Quoted text and sheet names are kept intact.
function diff(before, after) {
  const plain = [value(before), value(after)];
  if (![before, after].every(v => typeof v === "string" && v.startsWith("="))) return plain;
  const split = formula => formula.split(/("(?:[^"]|"")*"|'(?:[^']|'')*'|\$?[A-Z]{1,3}\$?[1-9]\d*(?::\$?[A-Z]{1,3}\$?[1-9]\d*)?)/gi);
  const parts = [split(before), split(after)];
  if (parts[0].length !== parts[1].length || parts[0].some((v, i) =>
      v !== parts[1][i] && (i % 2 === 0 || /^["']/.test(v + parts[1][i])))) return plain;
  return parts.map((tokens, n) => tokens.map((v, i) =>
    v === parts[1-n][i] ? esc(v) : `<mark>${esc(v)}</mark>`).join(""));
}

// A lint rule's code: the only workbook-independent detail a feedback email carries.
const RULE = /^[A-Z]{3}[0-9]{3}$/;

function finding(f, canNavigate) {
  const [before, after] = f.changed ? diff(f.from, f.to) : [];
  const comparing = f.changed ? `<div class="diff">
    <small>Before</small><code>${before}</code>
    <small>After</small><code>${after}</code></div>`
    : f.to != null ? `<code class="formula">${value(f.to)}</code>` : "";
  const resolved = f.section === "resolved";
  const severity = f.severity === "blocking" ? "Error" : "Warning";
  const badge = resolved ? "Resolved" : f.section === "inputs" ? "Input" : f.section === "other" ? "Edit" : f.ignored ? "Intentional" : severity;
  const amount = n => n.toLocaleString(undefined, {maximumSignificantDigits: 15});
  const results = f.results && !f.ignored && amount(f.results[0]) !== amount(f.results[1])
    ? `<div class="amount"><span>${amount(f.results[0])}</span> → <strong>${amount(f.results[1])}</strong></div>
       <small>Saved result in ${esc(f.location)}</small>` : "";
  return `<article data-finding="${f.index}" tabindex="-1" class="finding ${f.ignored ? "ignored" : resolved ? "resolved" : esc(f.severity)}">
    <div class="address"><span class="flag">${badge}</span> · ${esc(f.location)}</div>
    <h3>${resolved ? "No longer detected · " + esc(f.title) : esc(f.title)}</h3>
    ${results}
    ${f.text ? `<p>${esc(f.text)}</p>` : ""}${comparing}
    ${f.affected?.length ? `<details><summary>${f.chain ? "Dependent" : "Other affected"} cells (${f.affected.length})</summary>
      ${f.affected.map(address => `<div class="lineup">${esc(address)} ${jumpButton(address, canNavigate)}</div>`).join("")}</details>` : ""}
    <div class="lineup">${jumpButton(f.location, canNavigate)}
    ${f.signature ? `<button title="Applies until this cell changes or the spreadsheet closes" data-toggle="${f.index}">${f.ignored ? "Restore finding" : "Mark as intentional"}</button>` : ""}</div>
    ${RULE.test(f.code ?? "") && !resolved && f.section !== "other" ? `<p class="feedback"><button type="button" class="textlink" data-feedback="false_alarm" data-rule="${esc(f.code)}">Report a false alarm</button></p>` : ""}
    ${f.related?.length ? `<details><summary>Related observations (${f.related.length})</summary>
      ${f.related.map(item => finding(item, canNavigate)).join("")}</details>` : ""}
    </article>`;
}

function group(group, canNavigate) {
  const {sheet, rows} = group;
  if (rows.length === 1) return finding(rows[0], canNavigate);
  const label = rows[0].code === "edit" ? "Cell edits" : rows[0].title;
  return `<details class="group"><summary>${esc(sheet)} · ${esc(label)} <b>${rows.length}</b></summary>
    ${rows.map(f => finding(f, canNavigate)).join("")}</details>`;
}

function timeline(history) {
  return `<details class="panel"><summary>Session history <b>${history.length}</b></summary>
    <ol class="history">${history.map(h => `<li><time>${esc(h.time)}</time><div><strong>${esc(h.headline)}</strong>
    <div class="muted">${esc(h.summary)}</div></div></li>`).join("")}</ol>
    <p class="muted">Last 20 checks while this spreadsheet is open. Times and summaries only.</p></details>`;
}

export function renderReview({review, html, checkedLabel}, ignored, history, canNavigate) {
  if (!review) return html + timeline(history);
  const sections = [["new", "New issues"], ["resolved", "Resolved"], ["inputs", "Changed inputs"], ["existing", "Existing issues"],
    ["other", "Other edits"], ["intentional", "Intentional"]];
  const status = describeReview(review, ignored);
  const items = consolidate(review.items.map((f, index) => ({...f, index, ignored: ignored.has(f.signature)})));
  const buckets = sections.map(([id, title]) => ({id, title,
    rows: items.filter(f => (f.ignored ? "intentional" : f.section) === id)}));
  const body = buckets.filter(b => b.rows.length).map(({id, title, rows}) => {
    const expand = id === "new" || (id === "inputs" && !buckets[0].rows.length) || (id === "resolved" && !buckets[0].rows.length) || (id === "existing" && !review.compared) || (id === "other" && !buckets[0].rows.length && !buckets[1].rows.length);
    if (expand && rows.length === 1 && ["new", "resolved", "existing"].includes(id)) {
      // One finding needs no panel. Keep its section for the page and tests.
      return finding(rows[0], canNavigate).replace("<article ", `<article data-section="${id}" `);
    }
    return `<details class="panel" data-section="${id}" ${expand ? "open" : ""}>
      <summary>${title} <b>${rows.length}</b></summary>
      ${id === "inputs" && rows.length <= 8 ? rows.map(f => finding(f, canNavigate)).join("") :
        groupFindings(rows).map(g => group(g, canNavigate)).join("")}</details>`;
  }).join("");
  const quantity = (n, word) => n.toLocaleString() + " " + word + (n === 1 ? "" : "s");
  const scope = review.incomplete ? "Incomplete" : review.compared ? "Compared with previous check" : "This spreadsheet only";
  return `<div class="overview" role="status">
    <strong>${esc(status.headline)}</strong> · ${esc(checkedLabel)}
    ${review.stopped.length ? `<p>Checks that stopped early · ${esc(review.stopped.join(", "))}</p>` : ""}
    </div>
    ${body || '<p>No findings or direct edits to review.</p>'}
    <details class="panel"><summary>Check details</summary>
      <p>${scope} · ${esc(status.summary)}</p>
      <p>${quantity(review.formulas, "formula")} · ${quantity(review.sheets, "sheet")} · ${quantity(review.checks, "check")}</p>
      ${review.coverage?.length ? `<ul>${review.coverage.map(c => `<li>${esc(c.label)} · ${esc(c.status)}</li>`).join("")}</ul>` : ""}
      ${review.excluded?.length ? `<strong>Outside this check</strong><ul>${review.excluded.map(item => `<li>${esc(item)}</li>`).join("")}</ul>` : ""}
      <p>Intentional findings stay hidden until their cell changes or you close the workbook.</p>
    </details>
    ${timeline(history)}`;

}

export function revealFinding(root, review, key) {
  const index = review?.items.findIndex(f => f.signature && alertKey(f) === key);
  if (index == null || index < 0) return false;
  const target = root.querySelector(`[data-finding="${index}"]`);
  if (!target) return false;
  for (let node = target.parentElement; node && node !== root; node = node.parentElement) {
    if (node.tagName === "DETAILS") node.open = true;
  }
  target.focus({preventScroll: true});
  target.scrollIntoView({block: "center"});
  return true;
}
