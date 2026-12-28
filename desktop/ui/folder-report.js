import {workbookInflater} from "./inflate.js";
// Folder review is an audit of two specific files. Never merge in opening
// lint, which would mistake an old problem on a moved row for a new one.
import {audit, changedInputs, readWorkbook} from "./vendor/attestory-core.mjs";
import {esc} from "./review-view.js";
import {reportHtml} from "./report.js";
import {sameWorkbook} from "./session.js";
import {alertKey as openKey} from "./review.js";

// One alert per problem: the rule and the original cell it is about, with
// that cell's formula, so a line inserted above it later is no new problem.
// A cell on a line added since the original is placed by the next original
// line below it. Without the comparison's alignment, the address.
export function alertKey(f, origin = null, before = null) {
  const rule = f.code || f.kind;
  const at = origin?.(f.location);
  if (!at) return JSON.stringify([rule, f.location]);
  const [cell, left, above] = at;
  const formula = left || above ? null : before?.cells[cell]?.formula ?? null;
  return JSON.stringify([rule, cell, left, above, formula]);
}

export function folderSummary(report, inputs = [], origin = null, before = null) {
  const complete = report.outcome !== "INCOMPLETE" && !report.checks.some(c => c.status === "incomplete");
  const errors = report.findings.filter(f => f.severity === "blocking");
  const top = errors[0] ?? report.findings.find(f => f.severity === "review");
  const seen = new Set();
  const alerts = [];
  if (complete && report.outcome === "FAIL") {
    for (const f of errors) {
      if (!f.location || f.kind.startsWith("existing_") || f.notify === false) continue;
      if (f.kind === "new_error" && f.after?.value === "#N/A") continue;
      const key = alertKey(f, origin, before);
      if (seen.has(key)) continue;
      seen.add(key);
      // The open-workbook check's key for the same problem in this save, which
      // it may already have saved as alerted (folder.rs open_alert).
      alerts.push({key, open_key: openKey({code: f.code || f.kind, location: f.location}), location: f.location, title: f.title});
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
    text = top.kind === "formula_replaced" && top.after?.value_type === "number" && top.detail !== "moved"
      ? "A formula in " + top.location + " was replaced by a typed number."
      : top.title + (top.location ? " · " + top.location : "");
  }
  const review = report.findings.some(f => f.severity === "review");
  return {complete, text, blocking: errors.length > 0 || report.outcome === "FAIL", review, alerts};
}

export function reviewHeading(report, summary) {
  if (!summary.complete) return "Couldn’t finish checking this version";
  const errors = report.findings.filter(f => f.severity === "blocking").length;
  const warnings = report.findings.filter(f => f.severity === "review").length;
  const labels = [];
  if (errors) labels.push(errors === 1 ? "1 possible mistake" : errors + " possible mistakes");
  if (warnings) labels.push(warnings === 1 ? "1 change worth reviewing" : warnings + " changes worth reviewing");
  if (labels.length) return labels.join(" · ");
  if (summary.blocking) return "Check these changes before sharing";
  return summary.unchanged ? "No changes since your last review" : "No new formula errors detected";
}

export async function compareFolder(original, edited, show = false, fallback) {
  const inflate = workbookInflater(fallback);
  const before = await readWorkbook(original, {inflate});
  const after = await readWorkbook(edited, {inflate});
  // No lint here: see the import above.
  const save = {lint: () => null};
  const report = audit(before, after, null, {}, save);
  const inputs = changedInputs(report, after);
  const summary = {...folderSummary(report, inputs, save.origin, before), unchanged: sameWorkbook(before, after)};
  const changes = !show || !inputs.length ? "" :
    '<details' + (inputs.length <= 8 && !summary.blocking ? ' open' : '') +
    '><summary>Changed inputs (' + inputs.length + ')</summary>' +
    inputs.map(f => '<p><strong>' + esc(f.location) + '</strong> · ' + esc(f.before.value) +
      ' → ' + esc(f.after.value) + '</p>').join("") + '</details>';
  const html = show ? changes + reportHtml(report, {reviewHeading: reviewHeading(report, summary), formulas: Object.values(after.cells).filter(c => c.formula).length}) : "";
  return {report, summary, html};
}
