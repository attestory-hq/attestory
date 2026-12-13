"""The Python API: the two commands as functions.

``lint_workbook`` checks one workbook on its own, like ``attestory lint``;
``compare_workbooks`` checks an edit from the workbook before and after it,
like ``attestory compare``. Each returns the report its command prints with
``--json`` (docs/JSON.md), and the commands are built on them, so the two
can't differ. Optional recalculation uses temporary files. Only the optional
``html_report`` is kept.
"""

from __future__ import annotations

import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from attestory.core.audit import AuditReport, audit
from attestory.core.lint import FAIL_ON, lint, selected_rules
from attestory.core.receipt import receipt_page
from attestory.core.workbook import WorkbookReadError, WorkbookSnapshot, read_workbook
from attestory.recalculate import recalculate as recalculate_pair

# The version of the JSON reports (docs/JSON.md). Fields are only added within
# a version, never renamed or removed.
FORMAT_VERSION = 1

_EXCEL_SUFFIXES = (".xlsx", ".xlsm")
# Keys a rules file may have. version and business_rules are notes that older
# rules.yaml files carry; guardrails was never read.
_RULE_KEYS = {"must_be_formula", "assertions", "numeric_assertions", "cross_file_checks"}
_IGNORED_RULE_KEYS = {"version", "business_rules", "guardrails"}

# Seconds each lint rule may take before it stops and is reported incomplete.
DEFAULT_TIME_LIMIT = 10.0

Workbook = str | Path | bytes | bytearray | memoryview
Codes = str | list[str] | tuple[str, ...] | None


def lint_workbook(
    workbook: Workbook,
    *,
    select: Codes = None,
    ignore: Codes = None,
    html_report: str | Path | None = None,
    time_limit: float | None = DEFAULT_TIME_LIMIT,
    fail_on: str = "error",
) -> dict[str, Any]:
    """Check one workbook on its own for formula mistakes; return the report.

    ``workbook`` is a path or the workbook's bytes. ``select`` and ``ignore``
    are rule codes or prefixes (``"ERR001,STR"`` or ``["ERR001", "STR"]``;
    ``"ALL"`` selects every rule); without ``select`` the default rules run.
    Settings files (``.attestory.toml``, ``pyproject.toml``) aren't read: pass
    the rules you want. ``html_report`` is a path to also write the report to
    as a standalone HTML page. ``time_limit`` is the seconds each rule may
    take (None: no limit): a rule that runs past it is reported as
    ``incomplete``, and the outcome is INCOMPLETE when a required rule
    stopped and nothing failed. ``fail_on`` ("error", "warning" or "advisory")
    is the lowest level that fails the workbook (default "error").

    Returns one workbook's entry of ``attestory lint --json``, with
    ``format_version`` added (docs/JSON.md).

    Raises FileNotFoundError when the file doesn't exist; WorkbookReadError
    when it isn't an Excel workbook (.xlsx, .xlsm) or can't be read;
    ValueError for an unknown rule code or ``fail_on`` value; OSError when ``html_report`` can't be
    written.
    """
    chosen_select, chosen_ignore = _codes(select), _codes(ignore)
    selected_rules(chosen_select, chosen_ignore)  # unknown codes fail before reading
    if fail_on not in FAIL_ON:
        raise ValueError(f"fail_on must be one of {', '.join(FAIL_ON)}, not {fail_on!r}.")
    snapshot = _snapshot(_workbook_bytes(workbook, "workbook"), _label(workbook, "the workbook"))
    report = lint(snapshot, chosen_select, chosen_ignore, time_limit=time_limit, fail_on=fail_on)
    output = {"format_version": FORMAT_VERSION, "file": _path_text(workbook), **report.to_dict()}
    if html_report is not None:
        _write_report(report, snapshot, html_report, {
            **_names(workbook, None),
            "compared_with": "nothing (checked on its own)",
        })
        output["html_report"] = str(html_report)
    return output


def compare_workbooks(
    before: Workbook,
    after: Workbook,
    *,
    rules: str | Path | dict | None = None,
    change_list: str | Path | dict | None = None,
    filename: str | None = None,
    recalculate: bool = False,
    html_report: str | Path | None = None,
) -> dict[str, Any]:
    """Compare a workbook before and after an edit; return the report.

    ``before`` and ``after`` are paths or bytes. ``rules`` and
    ``change_list`` are mappings or paths to YAML files (docs/INTEGRATIONS.md,
    docs/CHANGE_LIST.md). ``filename`` is the edited workbook's name, which
    rules with a ``file`` key are matched against; it defaults to the name of
    ``after``. ``html_report`` is a path to also write the report to as a
    standalone HTML page. With ``recalculate=True``, run LibreOffice Calc on
    temporary copies of trusted inputs and check the refreshed results too.

    Returns what ``attestory compare --json`` prints (docs/JSON.md).

    Raises FileNotFoundError when a workbook, the rules file or the change
    list doesn't exist; WorkbookReadError when a workbook isn't an Excel
    workbook (.xlsx, .xlsm) or can't be read; ValueError for invalid rules or
    an invalid change list; OSError when ``html_report`` can't be written.
    """
    rule_set = _read_rules(rules)
    requests = _read_yaml_mapping(change_list, "change list")
    if html_report is not None:
        target = Path(html_report)
        for source in (before, after):
            if isinstance(source, str | Path) and target.exists() and target.samefile(source):
                raise ValueError("The HTML report must not overwrite an input workbook.")
    before_bytes = _workbook_bytes(before, "original")
    baseline = _snapshot(before_bytes, _label(before, "the original workbook"))
    if not recalculate:
        del before_bytes
    after_bytes = _workbook_bytes(after, "edited")
    candidate = _snapshot(after_bytes, _label(after, "the edited workbook"))
    if not recalculate:
        del after_bytes
    artifact = filename or (Path(after).name if isinstance(after, str | Path) else None)
    report = audit(baseline, candidate, rule_set, artifact=artifact, change_list=requests)
    if recalculate:
        report = recalculate_pair(
            report, (before_bytes, after_bytes), baseline, candidate, rule_set,
            artifact=artifact, change_list=requests,
        )
    output = {
        "format_version": FORMAT_VERSION,
        "before": _path_text(before),
        "after": _path_text(after),
        "file": artifact,
        **report.to_dict(),
    }
    if html_report is not None:
        _write_report(report, candidate, html_report, {
            **_names(after, filename),
            "compared_with": Path(before).name if isinstance(before, str | Path) else "the original",
        })
        output["html_report"] = str(html_report)
    return output


def _codes(value: Codes) -> list[str] | None:
    """'ERR001, STR' or ['ERR001', 'STR'] -> ['ERR001', 'STR']."""
    if value is None:
        return None
    parts = value.split(",") if isinstance(value, str) else list(value)
    if not all(isinstance(part, str) for part in parts):
        raise ValueError("Rule codes must be strings, such as 'ERR001' or 'STR'.")
    return [part.strip() for part in parts if part.strip()]


def _read_yaml_mapping(source: str | Path | dict | None, what: str) -> dict | None:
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


def _read_rules(source: str | Path | dict | None) -> dict | None:
    """Rules (must_be_formula, assertions) given as a mapping or a YAML file."""
    rules = _read_yaml_mapping(source, "rules file")
    if rules is None:
        return None
    unknown = sorted(set(rules) - _RULE_KEYS - _IGNORED_RULE_KEYS)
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
            raise WorkbookReadError(f"The {role} workbook is empty.")
        return data
    path = Path(source)
    if not path.exists():
        raise FileNotFoundError(f"{path}: file not found.")
    if not path.is_file():
        raise WorkbookReadError(f"{path} isn't a file.")
    if path.suffix.lower() not in _EXCEL_SUFFIXES:
        raise WorkbookReadError(f"{path} isn't an Excel workbook (.xlsx or .xlsm).")
    try:
        return path.read_bytes()
    except OSError as error:
        raise WorkbookReadError(f"{path}: couldn't read the file: {error}") from error


def _snapshot(data: bytes, label: str) -> WorkbookSnapshot:
    try:
        return read_workbook(data)
    except (ValueError, KeyError, EOFError, zipfile.BadZipFile) as error:
        raise WorkbookReadError(f"{label}: couldn't read the workbook: {error}") from error


def _write_report(report: AuditReport, snapshot: WorkbookSnapshot, target: str | Path, meta: dict) -> None:
    """The standalone HTML report, as --html-report writes it."""
    target = Path(target)
    page = receipt_page(report, {
        **meta,
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "formulas": sum(1 for cell in snapshot.cells.values() if cell.formula),
    })
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(page, encoding="utf-8")
    except OSError as error:
        raise OSError(f"{target}: couldn't write the HTML report: {error}") from error


def _names(source: Workbook, filename: str | None) -> dict:
    """The file name and path shown at the top of the HTML report."""
    if isinstance(source, str | Path):
        return {"name": filename or Path(source).name, "path": str(Path(source).resolve())}
    return {"name": filename or "workbook"}


def _path_text(source: Workbook) -> str | None:
    return str(source) if isinstance(source, str | Path) else None


def _label(source: Workbook, default: str) -> str:
    return str(source) if isinstance(source, str | Path) else default
