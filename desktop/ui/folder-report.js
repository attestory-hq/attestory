import {workbookInflater} from "./inflate.js";
// Folder review is an audit of two specific files. Never merge in opening
// lint, which would mistake an old problem on a moved row for a new one.
import {audit, changedInputs, lint, readWorkbook} from "./vendor/attestory-core.mjs";
import {esc} from "./review-view.js";
import {LINT_TIME_LIMIT, reportHtml} from "./report.js";
import {sameWorkbook} from "./session.js";
import {alertKey as openKey, changedLayout} from "./review.js";
import {cellName, shown} from "./names.js";
import {changePhrase, changeValues, hiddenFirst, locatedMistake, mistakeEdit, mistakeSentence, typedKind, visible} from "./words.js";
import {arrange, relative, where} from "./changes.js";
import {hiddenSheets, onHiddenSheet} from "./sheets.js";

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
  const errors = hiddenFirst(report.findings.filter(f => f.severity === "blocking"));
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
        place: place(f), title: mistakeSentence(f)});
    }
  }
  const count = report.direct_edits.length;
  let text = !complete ? "Changed. Some checks couldn’t finish."
    : count ? count + (count === 1 ? " cell changed." : " cells changed.") : "Spreadsheet changed.";
  if (complete && inputs.length) {
    const first = inputs[0];
    text = inputs.length === 1 ? inputLine(first, after?.cells) : inputs.length + " inputs changed.";
  }
  if (top && complete && errors.length) text = locatedMistake(top.location, mistakeSentence(top));
  else if (top && complete && !inputs.length) text = top.title + (top.location ? " · " + place(top) : "");
  const review = report.findings.some(f => f.severity === "review");
  // Each possible mistake as the open-workbook check names it: set aside
  // there with "It’s intentional", the folder follows.
  const mistakes = [...new Set(errors.map(f => openKey({code: f.code || f.kind, location: f.location})))];
  // Group only a single, identical formula edit. The main process returns
  // a digest to the list so formulas stay out of the overview.
  const pattern = complete && errors.length === 1 && top.location && top.before?.formula && top.after?.formula &&
    top.before.formula !== top.after.formula
    ? JSON.stringify([top.kind, top.location, top.before.formula, top.after.formula]) : undefined;
  return {pattern, complete, text, blocking: errors.length > 0 || report.outcome === "FAIL", review, alerts, mistakes};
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
  const hidden = show ? await hiddenSheets(edited, inflate) : new Set();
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
  return {report, summary, html, screen: show ? fileModel(report, before, after, save.origin, summary.complete, save.alignment, hidden) : null};
}

const content = state => state?.formula ?? state?.value ?? null;

// What the file screen shows: each possible mistake, then every other change
// in one line, old → new or a few words. Two findings about the same cell and
// the same edit are one row; a different problem is never hidden. Strings
// are display text, set with textContent.
export function fileModel(report, before, after, origin, complete, alignment, hidden = new Set()) {
  const layoutChanged = changedLayout(before, after, alignment);
  const cells = after?.cells;
  const sheets = after?.sheets ?? [];
  const named = location => {
    const {name, full, label, heading} = cellName(cells, location);
    return {location, name, full, label, heading};
  };
  const mistakes = [];
  const edits = new Set();
  for (const f of hiddenFirst(report.findings)) {
    if (f.severity !== "blocking" || !f.location) continue;
    const edit = JSON.stringify([f.location, content(f.before), content(f.after)]);
    if (edits.has(edit)) continue;
    edits.add(edit);
    mistakes.push({...named(f.location), kind: f.kind, sentence: mistakeSentence(f), hiddenSheet: onHiddenSheet(f.location, hidden),
      missingSheet: f.kind === "missing_sheet" ? f.sheet : undefined,
      savedError: cells?.[f.location]?.value_type === "error" ? cells[f.location].value : undefined,
      oldFormula: !layoutChanged && f.before?.formula && !f.after?.formula ? f.before.formula : null,
      ...(!layoutChanged && f.before && f.after ? mistakeEdit(f.before.formula, f.before, f.after.formula, f.after)
        : {edit: null, editHover: null})});
  }
  const taken = new Set(mistakes.map(m => m.location));
  const phrases = new Map();
  const states = new Map();
  for (const f of report.findings) {
    if (!f.location || taken.has(f.location)) continue;
    if (f.before || f.after) states.set(f.location, [f.before, f.after]);
    if (f.severity === "review" && !phrases.has(f.location)) {
      const phrase = changePhrase(f);
      if (phrase) phrases.set(f.location, phrase);
    }
  }
  const locations = new Set([...report.direct_edits, ...phrases.keys()].filter(l => !taken.has(l) && where(l)));
  const rows = [...locations].map(location => {
    const [old, now] = states.get(location) ?? [before?.cells[origin?.(location)?.[0] ?? location], cells?.[location]];
    let phrase = phrases.get(location) ?? null;
    const kind = phrase ? "review" : old?.formula || now?.formula ? "formula" : typedKind(old, now);
    if (!phrase && now?.formula && old?.formula && now.formula !== old.formula) phrase = "formula changed";
    if (!phrase && now?.formula && !old?.formula) phrase = "new formula";
    if (!phrase && old?.formula && !now?.formula) phrase = now?.value_type === "empty" ? "formula deleted" : "formula replaced";
    return {...named(location), kind, phrase,
      ...changeValues(old, now, phrase),
      formula: kind === "formula" ? JSON.stringify([relative(old?.formula, location), relative(now?.formula, location)]) : null};
  });
  return {complete, mistakes, changes: arrange(rows, sheets)};
}

// The first scan's check of one starting copy: the same rules as
// `attestory lint`. Only possible mistakes count; warnings are never
// mentioned. A check that didn't finish is no "no mistakes".
export function firstFound(report, book, sheets = new Set()) {
  const complete = report.outcome !== "INCOMPLETE" && !report.checks.some(c => c.status === "incomplete");
  const blocking = hiddenFirst(report.findings.filter(f => f.severity === "blocking"));
  // The first cell with a possible mistake, for "Show in Excel": a hidden one first.
  const location = blocking.flatMap(f => f.locations ?? (f.location ? [f.location] : []))[0] ?? null;
  return {complete, blocking: blocking.length, text: blocking.length ? firstSentence(blocking, book, sheets) : "", location,
    visible: blocking.length > 0 && blocking.every(visible)};
}

// "14 cells show #REF!", "2 cells show #DIV/0! or #REF!", or with more
// kinds the most common first: "2343 cells show #REF! and other errors".
function shownSentence(shown) {
  const counts = new Map();
  for (const f of shown) {
    const error = String(f.after?.value ?? "");
    counts.set(error, (counts.get(error) ?? 0) + (f.locations?.length ?? 1));
  }
  const cells = [...counts.values()].reduce((a, b) => a + b, 0);
  const kinds = [...counts].sort((a, b) => b[1] - a[1]).map(([error]) => error);
  const what = kinds.some(k => !k) ? "errors" : kinds.length <= 2 ? kinds.join(" or ") : kinds[0] + " and other errors";
  return cells + (cells === 1 ? " cell shows " : " cells show ") + what;
}

// The first hidden possible mistake, how many more, and the error cells
// together: "A sum adds some cells twice · Plan!K569, and 14 cells show #REF!".
// `sheets`: the hidden sheets, as Show in Excel can't select a cell there.
function firstSentence(blocking, book, sheets) {
  const hidden = blocking.filter(f => !visible(f));
  const shown = blocking.filter(visible);
  if (!hidden.length) return shownSentence(shown);
  const top = hidden[0];
  const first = mistakeSentence(top) + (top.location ? " · " + cellName(book?.cells, top.location).place +
    (onHiddenSheet(top.location, sheets) ? " on a hidden sheet" : "") : "");
  const more = hidden.length - 1;
  if (!shown.length) return more ? first + ", and " + more + " more" : first;
  return first + (more ? ", " + more + " more" : "") + ", and " + shownSentence(shown);
}

export async function lintFolder(bytes, fallback) {
  try {
    const inflate = workbookInflater(fallback);
    const book = await readWorkbook(bytes, {inflate});
    return firstFound(lint(book, null, null, LINT_TIME_LIMIT), book, await hiddenSheets(bytes, inflate));
  } catch {
    return {complete: false, blocking: 0, text: ""};
  }
}
