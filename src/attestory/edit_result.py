"""The findings, diff and record that ``verify_excel_edit`` has always returned.

``attestory.core`` reports findings in its own terms (``formula_replaced``,
``constant_added``...). The edit-and-verify API predates it and returns them
in older categories (``hardcode_override``, ``formula_constant_added``...),
which callers rely on. This module translates a core report into them; it
judges nothing itself. The outcome is always the core's.
"""

from __future__ import annotations

from dataclasses import asdict

from openpyxl.utils import column_index_from_string

from attestory.core.audit import AuditReport, Finding, compare, groups_of
from attestory.core.changelist import marked_sheets
from attestory.core.messages import show
from attestory.core.workbook import WorkbookSnapshot

# Blocking core findings reported as incomplete checks: a missing original
# and formulas without results.
INCOMPLETE_KINDS = {"no_baseline", "not_calculated"}
# Blocking core findings shown as changes and formula errors rather than as
# rule violations.
SHOWN_AS_CHANGES = {"formula_replaced", "formula_removed", "new_error"}
# The older names of core finding kinds, where they differ.
RULE_NAMES = {"constant_added": "formula_constant_added"}
CHECK_REASONS = {
    "number_stored_as_text": "A number was replaced by text.",
    "inconsistent_with_neighbours": (
        "A new or changed formula has a typed number where its neighbours use a cell."
    ),
    "name_redirected": "A name now refers to different cells.",
    "name_removed": "A name used by formulas was deleted.",
    "result_out_of_date": "A saved result doesn't match its inputs.",
    "missing_sheet": "A formula refers to a sheet that doesn't exist.",
    "references_not_updated": "A formula still points at cells that moved.",
    "range_narrowed": "A formula's range lost cells.",
    "subtotal_counted_twice": "A total adds up a subtotal and the cells it already adds up.",
    "error_hidden": "A formula now shows a value where it would show an error.",
    "total_misses_inserted": "A total leaves out lines inserted between its range and itself.",
    "lookup_made_approximate": "A lookup changed from an exact to an approximate match.",
    "reference_replaced": "A formula's cell reference was replaced by a typed number.",
    "limit_added": "A formula was given a typed floor or cap with MAX or MIN.",
    "formula_constant_added": "A typed number was added to a formula.",
}
# Diff categories, in the order findings list them, with each one's kind.
DIFF_KINDS = (
    ("hardcode_override", "hardcode_overrides"),
    ("formula_change", "formula_changes"),
    ("formula_to_blank", "formula_to_blanks"),
    ("missing_formula_cell", "missing_formula_cells"),
    ("value_change", "value_changes"),
    ("structural_change", "structural_changes"),
    ("range_not_extended", "ranges_not_extended"),
    ("formula_constant_added", "formula_constants_added"),
    ("references_not_updated", "references_not_updated"),
    ("range_narrowed", "ranges_narrowed"),
    ("reference_replaced", "references_replaced"),
    ("limit_added", "limits_added"),
    ("inconsistent_with_neighbours", "formulas_inconsistent"),
    ("partially_applied", "partially_applied"),
    ("name_changed", "names_changed"),
)
# Finding kinds that are about one cell, listed in cell_findings.
CELL_KINDS = {
    "hardcode_override",
    "formula_change",
    "formula_to_blank",
    "missing_formula_cell",
    "value_change",
    "formula_error",
}


def span_count(location: str) -> int:
    """'Revenue!4:5' -> 2, 'S!B:D' -> 3."""
    start, _, end = location.rpartition("!")[2].partition(":")
    end = end or start
    if start.isdigit():
        return int(end) - int(start) + 1
    return column_index_from_string(end) - column_index_from_string(start) + 1


def cell_value(state: dict | None) -> str:
    """A core cell state's value as text ("" for none)."""
    if not state or state.get("value") is None:
        return ""
    return str(state["value"])


def diff_report(
    baseline: WorkbookSnapshot, candidate: WorkbookSnapshot, stored: set[str] | None
) -> dict:
    """The edit's changes, by category.

    ``stored`` lists the candidate's stored cells, empty ones included
    (core.workbook.stored_cells), which tells a cleared formula cell from one
    removed entirely; None when no formula was removed.
    """
    report: dict = {"total_changes": 0, **{key: [] for _, key in DIFF_KINDS}}
    report["numbers_stored_as_text"] = []
    report["groups"] = []
    # Change list sheets (docs/CHANGE_LIST.md) are never compared as edits.
    list_sheets = {
        sheet.upper()
        for snapshot in (baseline, candidate)
        for sheet, _ in marked_sheets(snapshot)
    }
    findings = [
        finding
        for finding in compare(baseline, candidate)
        if finding.location.rpartition("!")[0].upper() not in list_sheets
    ]
    # Identical changes side by side are shown once; each entry keeps its
    # group id. Blocking findings are never grouped.
    report["groups"] = [asdict(group) for group in groups_of(findings)]
    for finding in findings:
        _add(report, finding, stored or set())
    return report


def _add(report: dict, finding: Finding, stored: set[str]) -> None:
    before, after = finding.before or {}, finding.after or {}
    location = finding.location
    moved = {"old_location": finding.moved_from} if finding.moved_from else {}
    old_val, new_val = cell_value(before), cell_value(after)
    kind = finding.kind
    if kind.startswith(("rows_", "columns_")) or kind == "sheet_renamed":
        report["structural_changes"].append({
            "location": location,
            "change": kind,
            "count": 1 if kind == "sheet_renamed" else span_count(location),
            "old_val": "",
            "new_val": (
                f"Sheet renamed from {finding.moved_from}"
                if kind == "sheet_renamed"
                else finding.title
            ),
        })
        return
    if kind == "range_not_extended":
        report["ranges_not_extended"].append({
            "location": location,
            "formula": after.get("formula", ""),
            "range": finding.range,
            "inserted": finding.inserted,
            "old_val": "",
            "new_val": finding.title,
            "reason": finding.explanation,
        })
        return
    report["total_changes"] += 1
    if kind == "partially_applied":
        report["partially_applied"].append({
            "location": location,
            "changed": finding.range,
            "old_formula": before.get("formula", ""),
            "new_formula": after.get("formula", ""),
            "old_val": before.get("formula", ""),
            "new_val": after.get("formula", ""),
            "reason": finding.explanation,
        })
    elif kind == "inconsistent_with_neighbours":
        report["formulas_inconsistent"].append({
            "location": location,
            "formula": after.get("formula", ""),
            "expected_formula": finding.expected,
            "neighbours": finding.range,
            "old_val": finding.expected,
            "new_val": after.get("formula", ""),
            "blocking": finding.severity == "blocking",
            "reason": finding.explanation,
            **moved,
        })
    elif kind in {"name_redirected", "name_removed", "name_added"}:
        report["names_changed"].append({
            "location": location,
            "change": kind,
            "old_val": before.get("refers_to", ""),
            "new_val": after.get("refers_to", ""),
            "blocking": finding.severity == "blocking",
            "reason": finding.explanation,
        })
    elif kind == "formula_replaced":
        report["hardcode_overrides"].append({
            "location": location,
            "old_formula": before.get("formula", ""),
            "old_val": old_val,
            "new_hardcoded_val": new_val,
            **moved,
        })
    elif kind == "formula_removed":
        key = "formula_to_blanks" if location in stored else "missing_formula_cells"
        report[key].append({
            "location": location,
            "formula": before.get("formula", ""),
            "old_val": old_val,
            **moved,
        })
    elif kind in {
        "formula_changed",
        "formula_added",
        "constant_added",
        "references_not_updated",
        "range_narrowed",
        "reference_replaced",
        "limit_added",
    }:
        _add_formula_change(report, finding, before, after, old_val, new_val, moved)
    elif kind == "formula_deleted":
        # Deleted with its row or column: listed with the formula it had.
        report["value_changes"].append(
            {"location": location, "old_val": before.get("formula", ""), "new_val": "", **moved}
        )
    elif kind in {"value_changed", "number_stored_as_text"}:
        change = {"location": location, "old_val": old_val, "new_val": new_val, **moved}
        old_type, new_type = before.get("value_type"), after.get("value_type")
        if old_type != new_type and old_type != "empty" and new_type != "empty":
            change["old_type"], change["new_type"] = old_type, new_type
        report["value_changes"].append(change)
        if kind == "number_stored_as_text":
            report["numbers_stored_as_text"].append(
                {"location": location, "old_val": old_val, "new_val": new_val}
            )


def _add_formula_change(
    report: dict, finding: Finding, before: dict, after: dict, old_val, new_val, moved
) -> None:
    kind, location = finding.kind, finding.location
    change = {
        "location": location,
        "old_formula": before.get("formula", ""),
        "new_formula": after.get("formula", ""),
        "old_val": old_val,
        "new_val": new_val,
        **moved,
    }
    if finding.group:
        change["group"] = finding.group
    # A formula left pointing at moved cells has the same text; listing it as
    # a formula edit would show "=B14-B15 -> =B14-B15".
    if kind != "references_not_updated":
        report["formula_changes"].append(change)
    edit = {
        "location": location,
        "old_formula": change["old_formula"],
        "new_formula": change["new_formula"],
        "old_val": change["old_formula"],
        "new_val": change["new_formula"],
        "reason": finding.explanation,
        **moved,
    }
    if kind == "constant_added":
        constants = list(finding.constants or [])
        change["added_constants"] = constants
        report["formula_constants_added"].append({**edit, "constants": constants})
    elif kind == "references_not_updated":
        report["references_not_updated"].append({
            "location": location,
            "formula": change["new_formula"],
            "expected_formula": finding.expected,
            "old_val": change["old_formula"],
            "new_val": change["new_formula"],
            "reason": finding.explanation,
            **moved,
        })
    elif kind == "range_narrowed":
        report["ranges_narrowed"].append(
            {**edit, "range": finding.range, "narrowed_to": finding.narrowed_to}
        )
    elif kind == "limit_added":
        report["limits_added"].append({**edit, "constants": list(finding.constants or [])})
    elif kind == "reference_replaced":
        report["references_replaced"].append({
            **edit,
            "references": list(finding.references or []),
            "constants": list(finding.constants or []),
        })


def rule_violation(finding: Finding) -> dict:
    """A blocking core finding as a rule violation."""
    before, after = finding.before or {}, finding.after or {}
    rule = RULE_NAMES.get(finding.kind, finding.kind)
    description = finding.explanation
    if rule == "number_stored_as_text":
        expected = f"a number (was {cell_value(before)})"
        actual = f"text {cell_value(after)!r}"
        description = (
            "This cell held a number and now holds text that looks like a "
            "number. Excel's SUM and most formulas skip text, so totals that "
            "depend on it change. Enter it as a number."
        )
    elif rule == "result_out_of_date":
        calculated, saved = show(finding.calculated), show(after.get("value"), "number")
        expected = f"{calculated} (calculated from the saved inputs)"
        actual = f"{saved} (saved result)"
        description = (
            f"The formula {after.get('formula')} calculates to {calculated} from "
            f"the values saved in the file, but its saved result is {saved}. "
            "Its inputs were changed without recalculating. Open the workbook "
            "in Excel or LibreOffice, save it, and check again."
        )
    elif rule == "missing_sheet":
        expected = f"a sheet called {finding.sheet}"
        actual = f"no sheet called {finding.sheet} (formula {after.get('formula')})"
        description = f"{finding.explanation} {finding.next_step}"
    elif rule == "request_done_wrong":
        expected = f"request {finding.request} in the change list done as asked"
        actual = "its check doesn't pass"
    elif rule in {"name_redirected", "name_removed"}:
        expected, actual = before.get("refers_to", ""), after.get("refers_to", "")
    elif rule == "total_misses_inserted":
        expected = f"a range that includes the inserted {finding.inserted}"
        actual = f"{finding.range} ({after.get('formula')})"
    elif rule in {"inconsistent_with_neighbours", "references_not_updated"}:
        expected, actual = finding.expected or "", after.get("formula", "")
    elif rule == "ranges_misaligned":
        expected = f"{finding.range} and {(finding.references or [''])[0]} starting on the same row"
        actual = after.get("formula", "")
    elif rule == "lookup_on_unsorted_data":
        expected = f"{finding.range} sorted in {finding.detail} order, or an exact match"
        actual = after.get("formula", "")
    elif before.get("formula") or after.get("formula"):
        expected, actual = before.get("formula", ""), after.get("formula", "")
    else:
        expected, actual = cell_value(before), cell_value(after)
    violation = {
        "rule": rule,
        "location": finding.location,
        "expected": expected,
        "actual": actual,
        "description": description,
        "source": "core",
    }
    if finding.code:
        # A lint rule's code (docs/LINT.md), as attestory lint reports it.
        violation["code"] = finding.code
    return violation


def edit_record(
    report: AuditReport,
    candidate: WorkbookSnapshot,
    diff: dict | None,
    *,
    filename: str,
) -> dict:
    """The record of one edit-and-verify check: what the API's ``record`` holds."""
    rule_violations = []
    incomplete_findings = []
    required_checks = []
    for finding in report.findings:
        if finding.severity != "blocking":
            continue
        if finding.kind == "no_baseline":
            reason = "The original XLSX baseline is unavailable."
            incomplete_findings.append(
                {"rule": "missing_baseline", "location": filename, "reason": reason}
            )
            required_checks.append({
                "check": "baseline",
                "location": filename,
                "status": "skipped",
                "required": True,
                "reason": reason,
            })
        elif finding.kind == "not_calculated":
            for location in finding.locations or [finding.location]:
                incomplete_findings.append({
                    "rule": "formula_cache",
                    "location": location,
                    "reason": (
                        "The formula has no cached result, so checks that depend on "
                        "its value cannot run."
                    ),
                })
                required_checks.append({
                    "check": "formula_cache",
                    "location": location,
                    "status": "skipped",
                    "required": True,
                    "reason": "Formula cache is unavailable.",
                })
        elif finding.kind not in SHOWN_AS_CHANGES:
            violation = rule_violation(finding)
            rule_violations.append(violation)
            required_checks.append({
                "check": violation["rule"],
                "location": finding.location,
                "status": "failed",
                "required": True,
                "reason": CHECK_REASONS.get(violation["rule"], finding.title + "."),
            })
    errors = [
        {"location": location, "error": str(cell.value), "formula": cell.formula or ""}
        for location, cell in candidate.cells.items()
        if cell.value_type == "error"
    ]
    findings = [{"kind": "incomplete", **item} for item in incomplete_findings]
    findings += [{"kind": "rule_violation", **item} for item in rule_violations]
    findings += [{"kind": "formula_error", **item} for item in errors]
    for kind, key in DIFF_KINDS if diff else ():
        findings += [{"kind": kind, **item} for item in diff[key]]
    return {
        "file": filename,
        "audit_status": report.outcome,
        "outcome": report.outcome,
        "baseline_sha256": report.baseline_sha256,
        "candidate_sha256": report.candidate_sha256,
        "rule_violations": rule_violations,
        "incomplete_findings": incomplete_findings,
        "required_checks": required_checks,
        "findings": findings,
        "change_list": report.change_list,
        "stats": {
            "populated_cells": len(candidate.cells),
            "errors": errors,
            "calculated_results": list(report.calculated_results),
            "external_references": len(candidate.external_references),
        },
        "report": report.to_dict(),
    }


def cell_findings(findings: list[dict]) -> list[dict]:
    """The findings about one cell."""
    return [
        finding
        for finding in findings
        if finding.get("location") not in {None, "", "workbook"}
        or finding.get("kind") in CELL_KINDS
    ]
