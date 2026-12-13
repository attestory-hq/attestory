import {describeReview, groupFindings} from "./review.js";

export const esc = v => String(v ?? "").replace(/[&<>"']/g, c =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

export function jumpButton(location, canNavigate) {
  const match = /^(.+)!([A-Z]{1,3}[1-9][0-9]{0,6})$/.exec(location);
  if (!match || !canNavigate) return "";
  return `<button type="button" class="jump" data-cell="${match[2]}" data-sheet="${esc(match[1])}">Go to cell ↗</button>`;
}

const value = v => v == null ? '<i>Empty</i>' : esc(typeof v === "string" && v === "" ? '""' : v);
function finding(f, canNavigate) {
  const comparing = f.changed ? `<div class="diff">
    <div><small>Before</small><code>${value(f.from)}</code></div>
    <div><small>After</small><code>${value(f.to)}</code></div></div>`
    : f.to != null ? `<code class="formula">${value(f.to)}</code>` : "";
  const severity = f.severity === "blocking" ? "Error" : "Warning";
  const badge = f.section === "resolved" ? "Resolved" : f.section === "other" ? "Edit" : f.ignored ? "Intentional" : severity;
  return `<article class="finding ${f.ignored ? "ignored" : f.section === "resolved" ? "resolved" : esc(f.severity)}">
    <div class="lineup"><span class="flag">${badge}</span><b>${esc(f.title)}</b></div>
    <div class="address">${esc(f.location)}</div>${comparing}
    ${f.text ? `<p>${esc(f.text)}</p>` : ""}
    ${f.action ? `<p class="guidance">${esc(f.action)}</p>` : ""}
    <div class="lineup">${jumpButton(f.location, canNavigate)}
    ${f.signature ? `<button class="text-button" type="button" data-toggle="${f.index}">${f.ignored ? "Restore finding" : "Mark as intentional"}</button>` : ""}</div>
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
    <p class="muted">Last 20 checks while this workbook is open. Times and summaries only.</p></details>`;
}

export function renderReview({review, html, checkedLabel}, ignored, history, canNavigate) {
  if (!review) return html + timeline(history);
  const sections = [["new", "New issues"], ["resolved", "Resolved"], ["existing", "Existing issues"],
    ["other", "Other edits"], ["intentional", "Intentional"]];
  const status = describeReview(review, ignored);
  const items = review.items.map((f, index) => ({...f, index, ignored: ignored.has(f.signature)}));
  const buckets = sections.map(([id, title]) => ({id, title,
    rows: items.filter(f => (f.ignored ? "intentional" : f.section) === id)}));
  const body = buckets.filter(b => b.rows.length).map(({id, title, rows}) => {
    const expand = id === "new" || (id === "existing" && !review.compared) || (id === "other" && !buckets[0].rows.length);
    return `<details class="panel" data-section="${id}" ${expand ? "open" : ""}>
      <summary>${title} <b>${rows.length}</b></summary>
      ${groupFindings(rows).map(g => group(g, canNavigate)).join("")}</details>`;
  }).join("");
  const quantity = (n, word) => n.toLocaleString() + " " + word + (n === 1 ? "" : "s");
  const scope = review.incomplete ? "Incomplete" : review.compared ? "Compared with previous check" : "Current workbook only";
  return `<div class="overview">
    <div class="eyebrow">${scope} · ${esc(checkedLabel)}</div>
    <h3>${esc(status.headline)}</h3><strong>${esc(status.summary)}</strong>
    <p class="muted">${quantity(review.formulas, "formula")} · ${quantity(review.sheets, "sheet")} · ${quantity(review.checks, "check")} · ${review.ms < 100 ? review.ms + " ms" : (review.ms / 1000).toFixed(1) + " s"}</p>
    ${review.stopped.length ? `<p>Checks that stopped early · ${esc(review.stopped.join(", "))}</p>` : ""}
    </div>
    ${body || '<p>No findings or direct edits to review.</p>'}
    <p class="muted footnote">Intentional findings stay hidden from the active count until their cell changes or you close the workbook.</p>
    ${timeline(history)}
    <details class="panel"><summary>Full checker report</summary>
    <p class="muted">Original results, including intentional findings.</p>${html}</details>`;
}
