import {workbookInflater} from "./inflate.js";
// Folder review is an audit of two specific files. Never merge in opening
// lint, which would mistake an old problem on a moved row for a new one.
import {audit, changedInputs, lint, readWorkbook} from "./vendor/attestory-core.mjs";
import {esc} from "./review-view.js";
import {LINT_TIME_LIMIT, reportHtml} from "./report.js";
import {sameWorkbook} from "./session.js";
import {alertKey as openKey} from "./review.js";
import {cellName, shown} from "./names.js";

// "Revenue growth, 2027: 0.065 → 0.07 (Assumptions!C25)", or the address
// alone when the cell has no clear label.
export function inputLine(f, cells) {
  const {name} = cellName(cells, f.location);
  const change = shown(f.before) + " → " + shown(f.after);
  return name ? name + ": " + change + " (" + f.location + ")" : f.location + ": " + change;
}

// The folder report's own words for the levels in its heading. The browser
// checker and the CLI keep "error" and "warning".
const LEVELS = {blocking: "Possible mistake", review: "Worth reviewing"};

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

export function folderSummary(report, inputs = [], origin = null, before = null, after = null) {
  const place = f => cellName(after?.cells, f.location).place;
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
      alerts.push({key, open_key: openKey({code: f.code || f.kind, location: f.location}), location: f.location,
        place: place(f), title: f.title});
    }
  }
  const count = report.direct_edits.length;
  let text = !complete ? "Changed. The comparison is incomplete."
    : count ? count + (count === 1 ? " cell changed." : " cells changed.") : "Workbook changed.";
  if (complete && inputs.length) {
    const first = inputs[0];
    text = inputs.length === 1 ? inputLine(first, after?.cells) : inputs.length + " inputs changed.";
  }
  if (top && complete && (errors.length || !inputs.length)) {
    text = top.kind === "formula_replaced" && top.after?.value_type === "number" && top.detail !== "moved"
      ? "A formula in " + place(top) + " was replaced by a typed number."
      : top.title + (top.location ? " · " + place(top) : "");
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
  const summary = {...folderSummary(report, inputs, save.origin, before, after), unchanged: sameWorkbook(before, after)};
  // Heading, possible mistakes, changed inputs, then changes worth
  // reviewing. Changed inputs aren't listed again under "Other changes".
  const changes = !show || !inputs.length ? "" :
    '<details class="inputs"' + (inputs.length <= 8 && !summary.blocking ? ' open' : '') +
    '><summary>Changed inputs (' + inputs.length + ')</summary>' +
    inputs.map(f => '<p>' + esc(inputLine(f, after.cells)) + '</p>').join("") + '</details>';
  const html = show ? reportHtml(report, {reviewHeading: reviewHeading(report, summary), levels: LEVELS,
    afterBlocking: changes, omitOther: inputs.map(f => f.location),
    formulas: Object.values(after.cells).filter(c => c.formula).length}) : "";
  return {report, summary, html};
}

// The first scan's check of one starting copy: the same rules as
// `attestory lint`. Only possible mistakes count; warnings are never
// mentioned. A check that didn't finish is no "no mistakes".
export function firstFound(report, book) {
  const complete = report.outcome !== "INCOMPLETE" && !report.checks.some(c => c.status === "incomplete");
  const blocking = report.findings.filter(f => f.severity === "blocking");
  return {complete, blocking: blocking.length, text: blocking.length ? mistakeSentence(blocking, book) : ""};
}

// "14 cells show #REF!", or the first possible mistake and how many more.
function mistakeSentence(blocking, book) {
  if (blocking.every(f => f.kind === "error_shown")) {
    const cells = blocking.reduce((n, f) => n + (f.locations?.length ?? 1), 0);
    const errors = new Set(blocking.map(f => String(f.after?.value ?? "")));
    const what = errors.size === 1 ? [...errors][0] : "Excel errors";
    return cells + (cells === 1 ? " cell shows " : " cells show ") + what;
  }
  const top = blocking[0];
  const first = top.title + (top.location ? " at " + cellName(book?.cells, top.location).place : "");
  return blocking.length === 1 ? first : first + ", and " + (blocking.length - 1) + " more";
}

export async function lintFolder(bytes, fallback) {
  try {
    const book = await readWorkbook(bytes, {inflate: workbookInflater(fallback)});
    return firstFound(lint(book, null, null, LINT_TIME_LIMIT), book);
  } catch {
    return {complete: false, blocking: 0, text: ""};
  }
}
