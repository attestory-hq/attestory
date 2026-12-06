"""In-process Python API: compare two workbooks, or verify an edit to one.

Nothing here writes files or keeps history: each call reads the workbooks it
is given and returns a result.
"""

from __future__ import annotations

import hashlib
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from attestory.core.audit import AuditReport, audit
from attestory.core.receipt import receipt_page
from attestory.core.workbook import WorkbookSnapshot, read_workbook, stored_cells
from attestory.edit_result import cell_findings, diff_report, edit_record

# The version of the JSON that `compare --json` and `lint --json` print
# (docs/JSON.md). Fields are only added within a version, never renamed or
# removed.
FORMAT_VERSION = 1
EXCEL_SUFFIXES = (".xlsx", ".xlsm")
# Keys a rules file may have. version and business_rules are notes that older
# rules.yaml files carry; guardrails was never read.
RULE_KEYS = {"must_be_formula", "assertions", "numeric_assertions", "cross_file_checks"}
IGNORED_RULE_KEYS = {"version", "business_rules", "guardrails"}

Workbook = str | Path | bytes | bytearray | memoryview


def read_yaml_mapping(source: str | Path | dict | None, what: str) -> dict | None:
    """A mapping given as is, or read from a YAML file."""
    if source is None or isinstance(source, dict):
        return source
    path = Path(source)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise FileNotFoundError(f"{path}: {what} not found.") from error
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"{path}: couldn't read the {what}: {error}") from error
    except yaml.YAMLError as error:
        raise ValueError(f"{path} isn't valid YAML: {error}") from error
    if not isinstance(data, dict):
        raise ValueError(f"{path}: the {what} must be a YAML mapping.")  # noqa: TRY004
    return data


def read_rules(source: str | Path | dict | None) -> dict | None:
    """Rules (must_be_formula, assertions) given as a mapping or a YAML file."""
    rules = read_yaml_mapping(source, "rules file")
    if rules is None:
        return None
    unknown = sorted(set(rules) - RULE_KEYS - IGNORED_RULE_KEYS)
    if unknown:
        raise ValueError(
            f"Unknown key{'s' if len(unknown) > 1 else ''} in the rules: "
            f"{', '.join(unknown)}. Rules files hold must_be_formula and assertions."
        )
    return rules


def _workbook_bytes(source: Workbook, role: str) -> bytes:
    if isinstance(source, bytes | bytearray | memoryview):
        data = bytes(source)
        if not data:
            raise ValueError(f"The {role} workbook is empty.")
        return data
    path = Path(source)
    if not path.exists():
        raise FileNotFoundError(f"{path}: file not found.")
    if not path.is_file():
        raise ValueError(f"{path} isn't a file.")
    if path.suffix.lower() not in EXCEL_SUFFIXES:
        raise ValueError(f"{path} isn't an Excel workbook (.xlsx or .xlsm).")
    try:
        return path.read_bytes()
    except OSError as error:
        raise ValueError(f"{path}: couldn't read the file: {error}") from error


def _snapshot(data: bytes, label: str) -> WorkbookSnapshot:
    try:
        return read_workbook(data)
    except (ValueError, KeyError, EOFError, zipfile.BadZipFile) as error:
        raise ValueError(f"{label}: couldn't read the workbook: {error}") from error


def compare_report(
    before: Workbook,
    after: Workbook,
    *,
    rules: str | Path | dict | None = None,
    change_list: str | Path | dict | None = None,
    filename: str | None = None,
) -> tuple[AuditReport, WorkbookSnapshot]:
    """The core's report on an edit, and the edited workbook's snapshot.

    Raises FileNotFoundError for a missing file and ValueError for one that
    isn't a readable Excel workbook, or for invalid rules or change list.
    """
    rule_set = read_rules(rules)
    requests = read_yaml_mapping(change_list, "change list")
    before_data = _workbook_bytes(before, "original")
    after_data = _workbook_bytes(after, "edited")
    baseline = _snapshot(before_data, _label(before, "the original workbook"))
    candidate = _snapshot(after_data, _label(after, "the edited workbook"))
    report = audit(
        baseline,
        candidate,
        rule_set,
        artifact=_artifact(after, filename),
        change_list=requests,
    )
    return report, candidate


def compare_workbooks(
    before: Workbook,
    after: Workbook,
    *,
    rules: str | Path | dict | None = None,
    change_list: str | Path | dict | None = None,
    filename: str | None = None,
) -> dict[str, Any]:
    """Compare a workbook before and after an edit; return the report.

    ``before`` and ``after`` are paths or bytes. ``rules`` and
    ``change_list`` are mappings or paths to YAML files (docs/CHANGE_LIST.md).
    ``filename`` is the edited workbook's name, which rules with a ``file``
    key are matched against; it defaults to the name of ``after``.

    Returns what ``attestory compare --json`` prints (docs/JSON.md). Stores
    nothing and writes no files.
    """
    report, _ = compare_report(
        before, after, rules=rules, change_list=change_list, filename=filename
    )
    return compare_output(report, before, after, filename=filename)


def compare_output(
    report: AuditReport, before: Workbook, after: Workbook, *, filename: str | None = None
) -> dict[str, Any]:
    """The JSON report for a comparison (docs/JSON.md)."""
    return {
        "format_version": FORMAT_VERSION,
        "before": _path_text(before),
        "after": _path_text(after),
        "file": _artifact(after, filename),
        **report.to_dict(),
    }


def _path_text(source: Workbook) -> str | None:
    return str(source) if isinstance(source, str | Path) else None


def _artifact(source: Workbook, filename: str | None) -> str | None:
    if filename:
        return filename
    return Path(source).name if isinstance(source, str | Path) else None


def _label(source: Workbook, default: str) -> str:
    return str(source) if isinstance(source, str | Path) else default


@dataclass(frozen=True)
class PreparedExcelEdit:
    """An immutable capture of original XLSX bytes and their working copy."""

    filename: str
    original_sha256: str
    working_copy: bytes

    @property
    def working_copy_bytes(self) -> bytes:
        return self.working_copy


@dataclass(frozen=True)
class ExcelEditResult:
    """Structured outcome for an edit-and-verify XLSX integration workflow."""

    status: str
    verified: bool
    original_sha256: str | None
    candidate_sha256: str | None
    baseline_sha256: str | None
    outcome: dict[str, Any]
    findings: list[dict[str, Any]]
    cell_findings: list[dict[str, Any]]
    record: dict[str, Any] | None
    diff: dict[str, Any] | None
    receipt_html: str | None = None
    receipt_sha256: str | None = None

    @property
    def passed(self) -> bool:
        return self.status == "PASS"

    @property
    def receipt(self) -> dict[str, Any] | None:
        if self.receipt_html is None:
            return None
        return {
            "format": "html",
            "sha256": self.receipt_sha256,
            "candidate_sha256": self.candidate_sha256,
            "baseline_sha256": self.baseline_sha256,
            "status": self.status,
            "html": self.receipt_html,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "outcome": self.status,
            "verified": self.verified,
            "passed": self.passed,
            "original_sha256": self.original_sha256,
            "candidate_sha256": self.candidate_sha256,
            "baseline_sha256": self.baseline_sha256,
            "findings": self.findings,
            "cell_findings": self.cell_findings,
            "incomplete_findings": self.outcome.get("incomplete_findings", []),
            "required_checks": self.record.get("required_checks", [])
            if self.record
            else [],
            "receipt": self.receipt,
        }


def _excel_filename(filename: str | Path) -> str:
    name = Path(filename).name
    if not name:
        name = "workbook.xlsx"
    if Path(name).suffix.lower() != ".xlsx":
        raise ValueError("The edit-and-verify workflow accepts XLSX bytes only.")
    return name


def _sha256(data: bytes | None) -> str | None:
    return hashlib.sha256(data).hexdigest() if data else None


def prepare_excel_edit(
    original_bytes: bytes | bytearray | memoryview | None = None,
    *,
    original: bytes | bytearray | memoryview | None = None,
    filename: str | Path = "workbook.xlsx",
) -> PreparedExcelEdit:
    """Capture an original workbook and return an independent working copy."""
    if original_bytes is None:
        original_bytes = original
    if original_bytes is None:
        raise ValueError("The original XLSX baseline is unavailable.")

    name = _excel_filename(filename)
    capture = bytes(original_bytes)
    if not capture:
        raise ValueError("The original XLSX baseline is unavailable.")
    return PreparedExcelEdit(
        filename=name,
        original_sha256=hashlib.sha256(capture).hexdigest(),
        working_copy=capture,
    )


def _incomplete_excel_result(
    *,
    original_sha256: str | None,
    candidate_sha256: str | None,
    reason: str,
    rule: str,
) -> ExcelEditResult:
    finding = {"rule": rule, "location": "workbook", "reason": reason}
    return ExcelEditResult(
        status="INCOMPLETE",
        verified=False,
        original_sha256=original_sha256,
        candidate_sha256=candidate_sha256,
        baseline_sha256=original_sha256,
        outcome={
            "status": "INCOMPLETE",
            "passed": False,
            "incomplete_findings": [finding],
        },
        findings=[{"kind": "incomplete", **finding}],
        cell_findings=[],
        record=None,
        diff=None,
    )


def _receipt(report: AuditReport, candidate: WorkbookSnapshot, name: str, compared_with: str):
    html = receipt_page(report, {
        "name": name,
        "compared_with": compared_with,
        "formulas": sum(1 for cell in candidate.cells.values() if cell.formula),
    })
    return html, hashlib.sha256(html.encode("utf-8")).hexdigest()


def _without_baseline(candidate_capture: bytes, name: str) -> ExcelEditResult:
    """Check a candidate on its own: never PASS, but problems in it still FAIL."""
    candidate_sha256 = _sha256(candidate_capture)
    try:
        candidate = read_workbook(candidate_capture)
        report = audit(None, candidate, artifact=name)
    except (OSError, RuntimeError, ValueError, KeyError, EOFError, zipfile.BadZipFile) as error:
        return _incomplete_excel_result(
            original_sha256=None,
            candidate_sha256=candidate_sha256,
            reason=(
                "The original XLSX baseline is unavailable, and required "
                f"candidate checks could not run: {error}"
            ),
            rule="missing_baseline",
        )
    record = edit_record(report, candidate, None, filename=name)
    finding = {
        "rule": "missing_baseline",
        "location": "workbook",
        "reason": "The original XLSX baseline is unavailable.",
    }
    status = "FAIL" if report.outcome == "FAIL" else "INCOMPLETE"
    problems = [item for item in record["findings"] if item.get("kind") != "incomplete"]
    receipt_html, receipt_sha256 = _receipt(
        report, candidate, name, "nothing (no original supplied)"
    )
    return ExcelEditResult(
        status=status,
        verified=False,
        original_sha256=None,
        candidate_sha256=candidate_sha256,
        baseline_sha256=None,
        outcome={
            "status": status,
            "passed": False,
            "incomplete_findings": [finding],
            "required_checks": record["required_checks"],
        },
        findings=[{"kind": "incomplete", **finding}, *problems],
        cell_findings=cell_findings(problems),
        record=record,
        diff=None,
        receipt_html=receipt_html,
        receipt_sha256=receipt_sha256,
    )


def verify_excel_edit(
    original_bytes: bytes | bytearray | memoryview | PreparedExcelEdit | None = None,
    candidate_bytes: bytes | bytearray | memoryview | None = None,
    *,
    original: bytes | bytearray | memoryview | PreparedExcelEdit | None = None,
    candidate: bytes | bytearray | memoryview | None = None,
    filename: str | Path = "workbook.xlsx",
) -> ExcelEditResult:
    """Audit exact original and candidate XLSX bytes with Attestory's checks."""
    if isinstance(original_bytes, PreparedExcelEdit):
        prepared = original_bytes
        original_bytes = prepared.working_copy
        if filename == "workbook.xlsx":
            filename = prepared.filename
    if original is None:
        original = original_bytes
    elif original_bytes is None:
        original_bytes = original
    if candidate is None:
        candidate = candidate_bytes

    name = _excel_filename(filename)
    original_capture = (
        bytes(original)
        if original is not None and not isinstance(original, PreparedExcelEdit)
        else None
    )
    candidate_capture = bytes(candidate) if candidate is not None else None
    original_sha256 = _sha256(original_capture)
    candidate_sha256 = _sha256(candidate_capture)

    if original_capture is None:
        if candidate_capture is not None:
            return _without_baseline(candidate_capture, name)
        return _incomplete_excel_result(
            original_sha256=None,
            candidate_sha256=None,
            reason="The original XLSX baseline is unavailable.",
            rule="missing_baseline",
        )
    if candidate_capture is None:
        return _incomplete_excel_result(
            original_sha256=original_sha256,
            candidate_sha256=None,
            reason="The candidate XLSX is unavailable.",
            rule="missing_candidate",
        )

    try:
        baseline_snapshot = read_workbook(original_capture)
        candidate_snapshot = read_workbook(candidate_capture)
        # The caller supplied this original as the reference, so it is the
        # baseline even if it already has findings (e.g. #REF!).
        report = audit(baseline_snapshot, candidate_snapshot, artifact=name)
        removed = any(f.kind == "formula_removed" for f in report.findings)
        stored = stored_cells(candidate_capture) if removed else None
        diff = diff_report(baseline_snapshot, candidate_snapshot, stored)
    except (OSError, RuntimeError, ValueError, KeyError, EOFError, zipfile.BadZipFile) as error:
        return _incomplete_excel_result(
            original_sha256=original_sha256,
            candidate_sha256=candidate_sha256,
            reason=f"Required XLSX checks could not run: {error}",
            rule="audit_unavailable",
        )

    record = edit_record(report, candidate_snapshot, diff, filename=name)
    status = report.outcome
    findings = record["findings"]
    receipt_html, receipt_sha256 = _receipt(
        report, candidate_snapshot, name, "the original supplied"
    )
    return ExcelEditResult(
        status=status,
        verified=status == "PASS",
        original_sha256=original_sha256,
        candidate_sha256=candidate_sha256,
        baseline_sha256=original_sha256,
        outcome={
            "status": status,
            "passed": status == "PASS",
            "record": record,
            "diff": diff,
            "incomplete_findings": record["incomplete_findings"],
            "required_checks": record["required_checks"],
        },
        findings=findings,
        cell_findings=cell_findings(findings),
        record=record,
        diff=diff,
        receipt_html=receipt_html,
        receipt_sha256=receipt_sha256,
    )


def audit_excel_edit(
    original_bytes: bytes | bytearray | memoryview | PreparedExcelEdit | None = None,
    candidate_bytes: bytes | bytearray | memoryview | None = None,
    **kwargs: Any,
) -> ExcelEditResult:
    """Compatibility name for the shared Excel edit-and-verify integration API."""
    return verify_excel_edit(original_bytes, candidate_bytes, **kwargs)


def edit_and_verify_excel(
    original_bytes: bytes | bytearray | memoryview | PreparedExcelEdit | None = None,
    candidate_bytes: bytes | bytearray | memoryview | None = None,
    **kwargs: Any,
) -> ExcelEditResult:
    """Prepare and audit an Excel edit through the shared integration workflow."""
    return verify_excel_edit(original_bytes, candidate_bytes, **kwargs)
