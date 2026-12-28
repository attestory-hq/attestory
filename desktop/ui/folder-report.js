// Folder review is an audit of two specific files. Never merge in opening
// lint, which would mistake an old problem on a moved row for a new one.
import {audit, changedInputs, readWorkbook} from "./vendor/attestory-core.mjs";
import {esc} from "./review-view.js";
import {reportHtml} from "./report.js";
import {sameWorkbook} from "./session.js";

export function folderSummary(report, inputs = []) {
  const complete = report.outcome !== "INCOMPLETE" && !report.checks.some(c => c.status === "incomplete");
  const errors = report.findings.filter(f => f.severity === "blocking");
  const top = errors[0] ?? report.findings.find(f => f.severity === "review");
  const seen = new Set();
  const alerts = [];
  if (complete && report.outcome === "FAIL") {
    for (const f of errors) {
      if (!f.location || f.kind.startsWith("existing_") || f.notify === false) continue;
      if (f.kind === "new_error" && f.after?.value === "#N/A") continue;
      const key = JSON.stringify([f.code || f.kind, f.location]);
      if (seen.has(key)) continue;
      seen.add(key);
      alerts.push({key, location: f.location, title: f.title});
    }
  }
  const count = report.direct_edits.length;
  let text = !complete ? "Changed. The comparison is incomplete."
    : count ? count + (count === 1 ? " cell changed." : " cells changed.") : "Workbook changed.";
  if (complete && inputs.length) {
    const first = inputs[0];
    text = inputs.length === 1
      ? first.location + " changed from " + first.before.value + " to " + first.after.value + "."
      : inputs.length + " inputs changed.";
  }
  if (top && complete && (errors.length || !inputs.length)) {
    text = top.kind === "formula_replaced" && top.after?.value_type === "number"
      ? "A formula in " + top.location + " was replaced by a typed number."
      : top.title + (top.location ? " · " + top.location : "");
  }
  return {complete, text, blocking: errors.length > 0, alerts};
}

export async function compareFolder(original, edited, show = false) {
  const before = await readWorkbook(original);
  const after = await readWorkbook(edited);
  const report = audit(before, after);
  const inputs = changedInputs(report, after);
  const summary = {...folderSummary(report, inputs), unchanged: sameWorkbook(before, after)};
  const changes = !show || !inputs.length ? "" :
    '<details' + (inputs.length <= 8 && !summary.blocking ? ' open' : '') +
    '><summary>Changed inputs (' + inputs.length + ')</summary>' +
    inputs.map(f => '<p><strong>' + esc(f.location) + '</strong> · ' + esc(f.before.value) +
      ' → ' + esc(f.after.value) + '</p>').join("") + '</details>';
  const html = show ? changes + reportHtml(report, {formulas: Object.values(after.cells).filter(c => c.formula).length}) : "";
  return {report, summary, html};
}
