// The receipt is the one every check makes: receiptBody / receiptPage from
// the core (web/attestory-core.mjs), the same as the browser checker and
// attestory commit and lint. This file only reads and checks workbooks and
// adds what the tray and the popover show.

import {RECEIPT_CSS, audit, lint, readWorkbook, receiptBody, receiptPage} from "./vendor/attestory-core.mjs";

export {RECEIPT_CSS};

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

/**
 * Read and check two workbooks. With no original the workbook is checked on
 * its own (attestory lint); with one, the edit is compared, lint rules
 * included. Also returns what the receipt shows besides the report: how many
 * formulas the saved workbook has and how long the check took.
 */
export async function checkWorkbooks(original, edited, {artifact = null} = {}) {
  const started = performance.now();
  const baseline = original && original.byteLength ? await readWorkbook(original) : null;
  const candidate = await readWorkbook(edited);
  const report = baseline ? audit(baseline, candidate, null, {artifact}) : lint(candidate);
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

/** The receipt in the window, for a workbook the user picked. */
export function receiptHtml(report, facts) {
  return receiptBody(report, {formulas: facts.formulas});
}

/** The receipt page for a save checked automatically. It loads nothing. */
export function receiptDocument(report, facts, {name, path, checkedAt, baselineAt}) {
  return receiptPage(report, {
    name, path, checked_at: checkedAt, compared_with: `the version ${baselineAt}`,
    formulas: facts.formulas, duration_ms: facts.ms,
  });
}
