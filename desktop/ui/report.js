import {workbookInflater} from "./inflate.js";
// Checking a workbook and its report. The checks and the report page are the
// core's (web/attestory-core.mjs, copied in unchanged): audit, lint,
// receiptBody and receiptPage, as in the browser checker and attestory
// compare and lint. This file only combines the comparison and the lint into
// one result, and adds what the tray, the popover and notifications show.

import {RECEIPT_CSS, analyzeSave, lint, readWorkbook, receiptBody, receiptPage} from "./vendor/attestory-core.mjs";

import {errorReview} from "./error-review.js";
import {buildReview, retainEdits, recognizeRestoration, verifiedLocations} from "./review.js";
import {cellName} from "./names.js";
import {hiddenSheets} from "./sheets.js";
import {pack, unpack, sameWorkbook} from "./session.js";
export {RECEIPT_CSS as REPORT_CSS};

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const RANK = {blocking: 0, review: 1, info: 2};
const ALREADY = " It was already there at the previous check.";

/** A finding's identity from one save to the next: its rule or kind, and its cell. */
export const findingKey = (f) => `${f.code || f.kind}|${f.location}`;

/**
 * Add every lint rule's findings on the saved workbook to the comparison
 * with the version as opened: one result for both. The comparison already
 * runs some lint rules; a lint finding at a cell the comparison already
 * reports, at least as seriously, isn't shown twice. A lint finding the
 * opened version already had is a note, as the comparison does for its own.
 */
// Seconds each lint rule may take on a saved workbook: a very large one
// gets a result marked incomplete instead of a check that seems to hang.
export const LINT_TIME_LIMIT = 10;

export function combine(compared, lintSaved, lintOpened) {
  const had = new Set(lintOpened.findings.map(findingKey));
  // A rule that stopped at the time limit on either version: which of its
  // findings are new can't be told, so they are left out and it is incomplete.
  const stopped = new Map();
  for (const c of [...lintOpened.checks, ...lintSaved.checks]) if (c.status === "incomplete") stopped.set(c.id, c);
  const worst = new Map();
  for (const f of compared.findings) {
    worst.set(f.location, Math.min(worst.get(f.location) ?? 9, RANK[f.severity]));
    if (f.code) worst.set(findingKey(f), 0);
  }
  const added = [];
  for (const found of lintSaved.findings) {
    if (stopped.has(found.code)) continue;
    if (worst.has(findingKey(found)) || (worst.get(found.location) ?? 9) <= RANK[found.severity]) continue;
    const f = had.has(findingKey(found)) ? {...found, severity: "info", explanation: found.explanation + ALREADY} : found;
    added.push(f);
  }
  const covered = new Set(compared.checks.map((c) => c.id));
  const checks = [...compared.checks];
  for (const c of lintSaved.checks) {
    if (covered.has(c.id)) continue;
    if (stopped.has(c.id)) {
      checks.push({...c, status: "incomplete", detail: stopped.get(c.id).detail});
      continue;
    }
    const mine = added.filter((f) => f.code === c.id);
    const failed = mine.some((f) => f.severity === "blocking");
    checks.push({...c, status: failed ? "failed" : "passed",
      detail: mine.length ? `${plural(mine.length, "finding", "findings")} in the saved spreadsheet` : ""});
  }
  const required = checks.filter((c) => c.required);
  const outcome = required.some((c) => c.status === "failed") ? "FAIL"
    : required.some((c) => c.status === "incomplete") ? "INCOMPLETE" : "PASS";
  const findings = [...compared.findings, ...added]
    .map((f, i) => [f, i]).sort((a, b) => RANK[a[0].severity] - RANK[b[0].severity] || a[1] - b[1]).map(([f]) => f);
  const newProblems = added.filter((f) => f.severity === "blocking").length;
  const newReviews = added.filter((f) => f.severity === "review").length;
  let headline = compared.headline;
  if (outcome === "FAIL" && compared.outcome !== "FAIL") {
    headline = `The saved spreadsheet has ${plural(newProblems, "formula mistake", "formula mistakes")} the previous version didn't have.`;
  } else if (outcome === "PASS" && newReviews && !compared.findings.some((f) => f.severity === "review")) {
    headline = `Checks passed, but ${plural(newReviews, "thing in the saved spreadsheet needs", "things in the saved spreadsheet need")} a look.`;
  }
  const notInspected = [...new Set([...compared.not_inspected, ...lintSaved.not_inspected])];
  return {...compared, outcome, passed: outcome === "PASS", headline, findings, checks, not_inspected: notInspected};
}

/**
 * Read and check a saved workbook: compared with the earlier version when
 * there is one (and with the change list an agent sent, if any), linted in
 * every case, in one result. Also returns what the
 * report shows besides: how many formulas the saved workbook has and how
 * long the check took.
 */
export async function checkSaved(opened, saved, {artifact = null, changeList = null, previous, retain = false, fallback, phase, reuseHash, early, pending = [], analyze = analyzeSave} = {}) {
  const started = performance.now();
  // Earlier macOS WebKit lacks raw DEFLATE streams. Use the local Rust decoder there.
  const timings = {inflateMs: 0, xmlMs: 0, rules: {}, inflateCalls: 0};
  const inflate = workbookInflater(fallback, timings);
  const cached = previous ? unpack(previous) : null;
  let before = cached?.snapshot ?? (opened?.byteLength ? await readWorkbook(opened, {inflate}) : null);
  timings.unpackMs = performance.now() - started;
  const reuse = retain ? {previous: cached?.snapshot, previousIndex: cached?.sheetIndex} : null;
  const after = await readWorkbook(saved, {inflate, reuse, timings});
  timings.readMs = performance.now() - started - timings.unpackMs;
  timings.reusedSheets = reuse?.hits ?? 0;
  const facts = () => ({ms: Math.max(1, Math.round(performance.now() - started)), timings});
  // Only the window with a matching, complete review may skip analysis.
  if (retain && cached && reuseHash && reuseHash === before.sha256 && !changeList &&
      !cached.lint.checks.some(c => c.status === "incomplete") && sameWorkbook(before, after)) {
    timings.reusedReview = true;
    // Sheet visibility can change without changing any checker inputs.
    const hidden = after.sha256 === before.sha256 && cached.hiddenSheets
      ? cached.hiddenSheets : [...await hiddenSheets(saved, inflate)];
    return {unchanged: true, next: previous, facts: {...facts(), hiddenSheets: hidden}};
  }
  phase?.("Checking formulas…");
  // A path is a lookup key, not proof that this is the same spreadsheet.
  const reopening = !!pending[0]?.lastSeenHash;
  const identical = reopening && pending[0].lastSeenHash === after.sha256;
  if (reopening && (identical || before?.sha256 !== pending[0].lastSeenHash)) before = null;
  if (before) phase?.("Comparing changes…");
  let signalled = false;
  const {linted, compared, alignment} = analyze(before, after, {artifact, changeList}, LINT_TIME_LIMIT, timings, kind => {
    if (reopening || signalled) return;
    signalled = true;
    timings.firstSignalMs = performance.now() - started;
    early?.(kind);
  });
  const reviewStart = performance.now();
  const unverified = reopening && !identical && !verifiedLocations(before, after, pending, alignment);
  if (unverified) before = null;
  const prior = cached?.lint ?? (before ? lint(before, null, null, LINT_TIME_LIMIT) : null);
  const report = before ? combine(compared, linted, prior) : linted;
  const formulas = Object.values(after.cells).filter(cell => cell.formula).length;
  const current = retain ? errorReview(after, linted) : null;
  const previousReview = retain && before ? cached?.reviewLint ?? errorReview(before, prior) : null;
  const review = retain ? buildReview(report, current, previousReview, before, after, before ? alignment : null) : null;
  // How the window names each cell: its row label and column heading.
  if (review && unverified) {
    review.unverified = true;
    review.incomplete = true;
  } else if (review) {
    retainEdits(review, pending, after, before ? alignment : null);
    if (reopening) {
      recognizeRestoration(review, {items: pending});
      // Opening an existing edit must never generate a fresh notification.
      for (const item of review.items) {
        delete item.lastSeenHash;
        if (item.section === "new") item.section = "existing";
      }
    }
  }
  if (review) review.names = cellNames(review.items, after.cells);
  // To say "on a hidden sheet": Excel's Show can't select a cell there.
  if (review) review.hiddenSheets = [...await hiddenSheets(saved, inflate)];
  const next = retain ? pack(after, linted, current, reuse.index, review?.hiddenSheets) : null;
  timings.reviewMs = performance.now() - reviewStart;
  return {report, review, next, facts: {...facts(), formulas}};
}

function cellNames(items, cells) {
  const names = {};
  for (const f of items) {
    for (const location of [f.location, ...(f.affected ?? [])]) {
      if (!location || names[location]) continue;
      const {name, full, label, heading} = cellName(cells, location);
      names[location] = {name, full, label, heading};
    }
  }
  return names;
}

/** Problems and things worth a look, for the tray and the list. */
export function issueCount(report) {
  const count = report.findings.filter((f) => f.severity === "blocking" || f.severity === "review").length;
  return report.outcome === "FAIL" ? Math.max(1, count) : count;
}

/** Problems and things worth a look, first the most serious, for telling new ones from old. */
export function problems(report) {
  return report.findings.filter((f) => f.severity === "blocking" || f.severity === "review")
    .map((f) => ({key: findingKey(f), title: f.title, location: f.location, severity: f.severity}));
}

/** One line of figures for the tray popover. */
export function summaryLine(report, facts) {
  const typedOver = report.findings.filter((f) => f.kind === "formula_replaced").length;
  const parts = [plural(facts.formulas, "formula", "formulas")];
  if (report.baseline_sha256) {
    parts.push(plural((report.direct_edits || []).length, "cell edited", "cells edited"),
      plural(typedOver, "formula typed over", "formulas typed over"));
  } else {
    // The levels by name, as the report shows them (error, warning).
    parts.push(plural(report.findings.filter((f) => f.severity === "blocking").length, "error", "errors"));
    const warnings = report.findings.filter((f) => f.severity === "review").length;
    if (warnings) parts.push(plural(warnings, "warning", "warnings"));
  }
  return parts.join(" • ");
}

/** The report in the window, for workbooks the user picked. */
export function reportHtml(report, facts) {
  const {formulas, reviewHeading, levels, afterBlocking, omitOther} = facts;
  return receiptBody(report, {formulas, reviewHeading, levels, afterBlocking, omitOther});
}

/** The report page for a save checked automatically. It loads nothing. */
export function reportDocument(report, facts, {name, path, checkedAt, comparedWith, note}) {
  // The note (nothing to compare with, and why) goes at the top, after the time.
  return receiptPage(report, {
    name, path, checked_at: note ? `${checkedAt}. ${note}` : checkedAt, compared_with: comparedWith || null,
    formulas: facts.formulas, duration_ms: facts.ms,
  });
}

/** Pass only the summary, rendered report and encoded snapshot across the worker boundary. */
export async function fullCheck(bytes, previous, name, fallback, phase, reuseHash, early, reviewOnly = false, pending = [], analyze = analyzeSave) {
  const checked = await checkSaved(null, bytes, {artifact: name, previous, retain: true, fallback, phase, reuseHash, early, pending, analyze});
  if (checked.unchanged) return checked;
  const {report, facts, next, review} = checked;
  const result = {review: {...review, ...facts, sha256: report.candidate_sha256},
    next: review.incomplete ? null : next};
  // The desktop window renders its own interactive review, never a receipt.
  if (reviewOnly) return result;
  return {...result,
    outcome: report.outcome, headline: report.headline, summary: summaryLine(report, facts),
    html: reportHtml(report, facts), problems: problems(report), issues: issueCount(report),
  };
}
