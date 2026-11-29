"""Compare an edited workbook with its original and apply checks.

Outcomes:
- PASS: every required check ran and passed.
- FAIL: a required check failed (other checks may still be incomplete).
- INCOMPLETE: nothing failed, but at least one required check couldn't run.

Checks that run with no configuration:
- the original is available for comparison;
- formulas weren't replaced by typed values or deleted;
- the edit didn't introduce Excel errors (#REF!, #DIV/0!, ...).

Rules (``must_be_formula`` and ``assertions``) add more checks.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

from attestory.core.locations import resolve
from attestory.core.messages import describe
from attestory.core.workbook import Cell, WorkbookSnapshot

BLOCKING = "blocking"
REVIEW = "review"
INFO = "info"
_NO_CELL = Cell(None, None, None, None, "empty")


def _count(number: int, singular: str, plural: str) -> str:
    return f"{number} {singular if number == 1 else plural}"


@dataclass
class Finding:
    kind: str
    location: str
    severity: str
    title: str
    explanation: str
    next_step: str
    before: dict | None = None
    after: dict | None = None
    locations: list[str] | None = None


@dataclass
class Check:
    id: str
    label: str
    status: str  # passed, failed, incomplete, not_applicable
    required: bool = True
    detail: str = ""


@dataclass
class AuditReport:
    outcome: str
    headline: str
    baseline_sha256: str | None
    candidate_sha256: str
    findings: list[Finding] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    not_inspected: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.outcome == "PASS"

    def to_dict(self) -> dict:
        return {
            "outcome": self.outcome,
            "passed": self.passed,
            "headline": self.headline,
            "baseline_sha256": self.baseline_sha256,
            "candidate_sha256": self.candidate_sha256,
            "findings": [
                {key: value for key, value in asdict(item).items() if value is not None}
                for item in self.findings
            ],
            "checks": [asdict(item) for item in self.checks],
            "not_inspected": self.not_inspected,
        }


def _state(cell: Cell) -> dict:
    state = {"value": cell.value, "value_type": cell.value_type}
    if cell.formula:
        state["formula"] = cell.formula
    return state


def _finding(kind: str, location: str, severity: str, **data) -> Finding:
    title, explanation, next_step = describe(kind, location, data)
    return Finding(
        kind=kind,
        location=location,
        severity=severity,
        title=title,
        explanation=explanation,
        next_step=next_step,
        before=data.get("before"),
        after=data.get("after"),
        locations=data.get("locations"),
    )


def _same_value(first: Cell, second: Cell) -> bool:
    return (first.value_type, first.value) == (second.value_type, second.value)


def _compare(baseline: WorkbookSnapshot, candidate: WorkbookSnapshot) -> list[Finding]:
    findings = []
    locations = list(baseline.cells) + [
        key for key in candidate.cells if key not in baseline.cells
    ]
    for location in locations:
        old = baseline.cells.get(location, _NO_CELL)
        new = candidate.cells.get(location, _NO_CELL)
        before, after = _state(old), _state(new)
        if old.is_formula:
            if not new.is_formula:
                if new.value_type == "empty":
                    findings.append(
                        _finding(
                            "formula_removed",
                            location,
                            BLOCKING,
                            before=before,
                            after=after,
                        )
                    )
                else:
                    findings.append(
                        _finding(
                            "formula_replaced",
                            location,
                            BLOCKING,
                            before=before,
                            after=after,
                        )
                    )
                continue
            if (old.normalized_formula or old.formula) != (
                new.normalized_formula or new.formula
            ):
                findings.append(
                    _finding(
                        "formula_changed", location, REVIEW, before=before, after=after
                    )
                )
                continue
        elif new.is_formula:
            findings.append(
                _finding("formula_added", location, INFO, before=before, after=after)
            )
            continue
        if not _same_value(old, new) and not new.uncalculated:
            findings.append(
                _finding("value_changed", location, INFO, before=before, after=after)
            )
    return findings


def _errors(
    baseline: WorkbookSnapshot | None, candidate: WorkbookSnapshot
) -> list[Finding]:
    findings = []
    for location, cell in candidate.cells.items():
        if cell.value_type != "error":
            continue
        old = baseline.cells.get(location) if baseline else None
        existing = (
            old is not None and old.value_type == "error" and old.value == cell.value
        )
        findings.append(
            _finding(
                "existing_error" if existing else "new_error",
                location,
                INFO if existing else BLOCKING,
                before=_state(old) if old else None,
                after=_state(cell),
            )
        )
    return findings


def _applies(entry: dict, artifact: str | None) -> bool:
    target = entry.get("file")
    if target is None or artifact is None:
        return True
    target = str(target).replace("\\", "/").removeprefix("./")
    artifact = artifact.replace("\\", "/")
    return target == artifact or (
        "/" not in target and artifact.rsplit("/", 1)[-1] == target
    )


def _rules(
    rules: dict, candidate: WorkbookSnapshot, artifact: str | None
) -> tuple[list[Check], list[Finding]]:
    checks: list[Check] = []
    findings: list[Finding] = []

    def result(label: str, location: str, status: str, reason: str = "") -> None:
        checks.append(Check(id="rule", label=label, status=status, detail=reason))
        if status == "failed":
            findings.append(
                _finding(
                    "rule_failed", location, BLOCKING, rule_label=label, reason=reason
                )
            )
        elif status == "incomplete":
            findings.append(
                _finding(
                    "rule_not_checked",
                    location,
                    BLOCKING,
                    rule_label=label,
                    reason=reason,
                )
            )

    def locate(reference: object) -> tuple[str | None, Cell | None, str | None]:
        if not isinstance(reference, str) or not reference.strip():
            return None, None, "The rule has no cell or name."
        location, problem = resolve(
            reference, candidate.sheets, candidate.defined_names
        )
        if problem:
            return None, None, problem
        return location, candidate.cells.get(location, _NO_CELL), None

    for entry in rules.get("must_be_formula") or []:
        entry = entry if isinstance(entry, dict) else {"location": entry}
        if not _applies(entry, artifact):
            continue
        reference = entry.get("location")
        label = f"{reference} must stay a formula"
        location, cell, problem = locate(reference)
        if problem:
            result(label, str(reference), "incomplete", problem)
        elif not cell.is_formula:
            result(label, location, "failed", "the cell no longer contains a formula.")
        else:
            result(label, location, "passed")

    for entry in rules.get("assertions") or rules.get("numeric_assertions") or []:
        if not isinstance(entry, dict):
            result(
                "Assertion", "rules", "incomplete", "Each assertion must be a mapping."
            )
            continue
        if not _applies(entry, artifact):
            continue
        reference = entry.get("location")
        label = entry.get("description") or f"{reference} must meet its limits"
        location, cell, problem = locate(reference)
        if problem:
            result(label, str(reference), "incomplete", problem)
            continue
        if cell.uncalculated:
            result(
                label, location, "incomplete", "the formula has no calculated result."
            )
            continue
        if cell.is_formula and location in candidate.external_references:
            result(
                label, location, "incomplete", "the value comes from another workbook."
            )
            continue
        if cell.value_type != "number":
            result(
                label,
                location,
                "failed",
                f"the cell holds {cell.value_type if cell.value_type != 'empty' else 'nothing'}, "
                "not a number.",
            )
            continue
        value = float(cell.value)
        problems = []
        if "min_value" in entry and value < float(entry["min_value"]):
            problems.append(f"{value:,} is below the minimum {entry['min_value']:,}")
        if "max_value" in entry and value > float(entry["max_value"]):
            problems.append(f"{value:,} is above the maximum {entry['max_value']:,}")
        if "equals" in entry:
            tolerance = float(entry.get("tolerance", 0))
            if not math.isclose(
                value,
                float(entry["equals"]),
                rel_tol=1e-12,
                abs_tol=max(tolerance, 1e-9),
            ):
                problems.append(f"{value:,} doesn't equal {entry['equals']:,}")
        result(label, location, "failed" if problems else "passed", "; ".join(problems))

    if rules.get("cross_file_checks"):
        checks.append(
            Check(
                id="cross_file_checks",
                label="Cross-file checks",
                status="incomplete",
                detail="Checks across several files aren't run when auditing one workbook.",
            )
        )
        findings.append(
            _finding(
                "rule_not_checked",
                "rules",
                BLOCKING,
                rule_label="Cross-file checks",
                reason="checks across several files aren't run when auditing one workbook.",
            )
        )
    return checks, findings


def audit(
    baseline: WorkbookSnapshot | None,
    candidate: WorkbookSnapshot,
    rules: dict | None = None,
    *,
    artifact: str | None = None,
) -> AuditReport:
    """Audit ``candidate`` against ``baseline`` (the workbook before the edit).

    ``rules`` is the parsed rules mapping (as in .attestory/rules.yaml).
    ``artifact`` is the workbook's name or path, used to apply rules that
    have a ``file`` key.
    """
    findings: list[Finding] = []
    checks: list[Check] = []

    if baseline is None:
        checks.append(
            Check(
                "baseline",
                "Original available for comparison",
                "incomplete",
                detail="No original workbook was provided.",
            )
        )
        checks.append(
            Check(
                "formulas_kept",
                "No formulas replaced or deleted",
                "incomplete",
                detail="Needs the original workbook.",
            )
        )
        findings.append(_finding("no_baseline", "workbook", BLOCKING))
    else:
        checks.append(Check("baseline", "Original available for comparison", "passed"))
        comparison = _compare(baseline, candidate)
        broken = [f for f in comparison if f.severity == BLOCKING]
        checks.append(
            Check(
                "formulas_kept",
                "No formulas replaced or deleted",
                "failed" if broken else "passed",
                detail=f"{_count(len(broken), 'formula was', 'formulas were')} replaced or deleted."
                if broken
                else "",
            )
        )
        findings.extend(comparison)

    errors = _errors(baseline, candidate)
    findings.extend(errors)
    new_errors = [f for f in errors if f.kind == "new_error"]
    uncalculated = [key for key, cell in candidate.cells.items() if cell.uncalculated]
    if new_errors:
        status, detail = (
            "failed",
            f"{_count(len(new_errors), 'new error', 'new errors')}.",
        )
    elif uncalculated:
        status, detail = (
            "incomplete",
            f"{_count(len(uncalculated), 'formula has', 'formulas have')} no result.",
        )
    else:
        status, detail = "passed", ""
    checks.append(Check("no_new_errors", "No new Excel errors", status, detail=detail))
    if uncalculated:
        findings.append(
            _finding(
                "not_calculated",
                uncalculated[0],
                BLOCKING,
                count=len(uncalculated),
                locations=uncalculated,
            )
        )

    rule_checks, rule_findings = _rules(rules or {}, candidate, artifact)
    checks.extend(rule_checks)
    findings.extend(rule_findings)

    required = [check for check in checks if check.required]
    if any(check.status == "failed" for check in required):
        outcome = "FAIL"
    elif any(check.status == "incomplete" for check in required):
        outcome = "INCOMPLETE"
    else:
        outcome = "PASS"

    not_inspected = list(candidate.uninspected)
    if candidate.external_references:
        count = len(candidate.external_references)
        not_inspected.append(
            "values that come from other workbooks "
            f"({_count(count, 'reference', 'references')})"
        )
    not_inspected.append(
        "whether formulas are financially correct; only the checks listed ran"
    )

    return AuditReport(
        outcome=outcome,
        headline=_headline(outcome, checks, findings),
        baseline_sha256=baseline.sha256 if baseline else None,
        candidate_sha256=candidate.sha256,
        findings=sorted(
            findings, key=lambda f: {BLOCKING: 0, REVIEW: 1, INFO: 2}[f.severity]
        ),
        checks=checks,
        not_inspected=not_inspected,
    )


_INCOMPLETE_REASONS = {
    "baseline": "the original workbook wasn't provided, so changes couldn't be compared",
    "no_new_errors": (
        "some formulas have no calculated results; open and save the file in Excel, "
        "then check again"
    ),
    "rule": "a rule couldn't be checked",
    "cross_file_checks": "checks across several files can't run on one workbook",
}


def _headline(outcome: str, checks: list[Check], findings: list[Finding]) -> str:
    if outcome == "FAIL":
        problems = sum(
            f.severity == BLOCKING
            and f.kind not in {"not_calculated", "rule_not_checked", "no_baseline"}
            for f in findings
        )
        if problems == 1:
            return "1 problem found. Review it before sharing this workbook."
        return f"{problems} problems found. Review them before sharing this workbook."
    if outcome == "INCOMPLETE":
        reasons = []
        for check in checks:
            reason = _INCOMPLETE_REASONS.get(check.id)
            if (
                reason
                and check.required
                and check.status == "incomplete"
                and reason not in reasons
            ):
                reasons.append(reason)
        return "Not fully checked: " + "; ".join(reasons) + "."
    reviews = sum(f.severity == REVIEW for f in findings)
    if reviews:
        noun = "change" if reviews == 1 else "changes"
        return f"No problems found. {reviews} formula {noun} to look over."
    return "No problems found in the checks that ran."
