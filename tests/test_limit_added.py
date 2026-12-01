"""A formula newly wrapped in MAX or MIN with a typed number must fail.

``=SUM(D2:D13)`` -> ``=MAX(SUM(D2:D13),20000)`` was an ordinary "Formula
changed" review item with PASS: the 20000 is a function argument, not an
arithmetic constant, so added_constants() never saw it. The total can no
longer fall below 20000, whatever the months add up to. ROUND, ROUNDUP and
ROUNDDOWN digits are function arguments too and must not count.
"""

import io
from pathlib import Path

import openpyxl
import pytest
from test_core_layout import _set_cache

from attestory.core import audit_files
from attestory.core.formulas import added_limits
from attestory.engine import commit_file, init_workspace


def _book(total: str, value: float) -> bytes:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Plan"
    for row in range(2, 14):
        sheet[f"D{row}"] = 1000
    sheet["D14"] = total
    buffer = io.BytesIO()
    workbook.save(buffer)
    return _set_cache(buffer.getvalue(), 1, "D14", value)


BASE = _book("=SUM(D2:D13)", 12000)


@pytest.mark.parametrize(
    ("formula", "value", "limits", "phrase"),
    [
        ("=MAX(SUM(D2:D13),20000)", 20000, [("MAX", "20000")], "going below 20000"),
        ("=MIN(SUM(D2:D13),5000)", 5000, [("MIN", "5000")], "going above 5000"),
        ("=MAX(0,SUM(D2:D13))", 12000, [("MAX", "0")], "going below 0"),
    ],
)
def test_limit_added_fails(formula, value, limits, phrase):
    report = audit_files(BASE, _book(formula, value))

    assert report.outcome == "FAIL"
    [finding] = report.findings
    assert (finding.kind, finding.location, finding.severity) == (
        "limit_added",
        "Plan!D14",
        "blocking",
    )
    assert finding.constants == [number for _, number in limits]
    assert finding.title == "Limit added to a formula"
    assert phrase in finding.explanation
    checks = {check.id: check.status for check in report.checks}
    assert checks["formula_inputs_kept"] == "failed"


@pytest.mark.parametrize(
    "formula",
    ["=ROUND(SUM(D2:D13),2)", "=ROUNDUP(SUM(D2:D13),-3)", "=ROUNDDOWN(SUM(D2:D13),0)"],
)
def test_rounding_is_an_ordinary_change(formula):
    report = audit_files(BASE, _book(formula, 12000))

    assert report.outcome == "PASS"
    assert [f.kind for f in report.findings] == ["formula_changed"]


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("SUM(D2:D13)", "MAX(SUM(D2:D13),20000)", [("MAX", "20000")]),
        ("SUM(D2:D13)", "MIN(-5%,SUM(D2:D13))", [("MIN", "-5%")]),
        ("MAX(B2:B3)", "MAX(B2:B3,0)", [("MAX", "0")]),
        ("B2", "MAX(ROUND(B2,2),0)", [("MAX", "0")]),
        # Not a new limit.
        ("SUM(D2:D13)", "ROUND(SUM(D2:D13),2)", []),
        ("MAX(B2,0)", "MAX(B2,0)*2", []),
        ("B2", "MAX(B2,C2)", []),
        ("B2", "MAX(B2,(0))", []),
        # A dropped reference is reference_replaced's case, not this one.
        ("SUM(D2:D13)", "MAX(SUM(D2:D12),0)", []),
        ("100", "MAX(100,0)", []),
    ],
)
def test_added_limits(before, after, expected):
    assert added_limits(before, after) == expected


def test_engine_fails_a_limit_added(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Plan.xlsx"
    workbook.write_bytes(BASE)
    commit_file(tmp_path, workbook)
    workbook.write_bytes(_book("=MAX(SUM(D2:D13),20000)", 20000))

    result = commit_file(tmp_path, workbook)

    assert result["record"]["audit_status"] == "FAIL"
    [limit] = result["diff"]["limits_added"]
    assert (limit["location"], limit["constants"]) == ("Plan!D14", ["20000"])
    assert ("limit_added", "Plan!D14") in {
        (v["rule"], v["location"]) for v in result["record"]["rule_violations"]
    }
