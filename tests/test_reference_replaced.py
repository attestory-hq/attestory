"""A formula whose cell reference is replaced by a typed number must fail.

``=D3*(1+Inputs!$B$3)`` becoming ``=D3*(1+0.15)`` was an ordinary "Formula
changed" review item with PASS: added_constants() only looked at formulas
that kept every reference, so swapping an input for its current value, which
stops the formula following the input, went unflagged.
"""

import io
from pathlib import Path

import openpyxl
import pytest
from test_core_layout import _set_cache

from attestory.core import audit_files
from attestory.core.formulas import replaced_references
from attestory.engine import commit_file, init_workspace

INPUTS = {"A1": "Inputs", "A2": "Tax", "B2": 0.3, "A3": "Growth", "B3": 0.15}
PARAMS = {"A1": "Params", "A3": "Limit", "B3": 1000}


def _book(sheets: dict, cache: dict | None = None) -> bytes:
    """One sheet per key; ``cache`` maps sheet -> {cell: saved result}."""
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for name, cells in sheets.items():
        sheet = workbook.create_sheet(name)
        for ref, value in cells.items():
            sheet[ref] = value
    buffer = io.BytesIO()
    workbook.save(buffer)
    data = buffer.getvalue()
    for index, name in enumerate(sheets, start=1):
        for ref, value in (cache or {}).get(name, {}).items():
            data = _set_cache(data, index, ref, value)
    return data


def _model(formula: str, inputs: dict = INPUTS, value: object = 115.0) -> bytes:
    return _book(
        {"Inputs": inputs, "Model": {"D3": 100, "E3": formula}},
        {"Model": {"E3": value}},
    )


def _limit(test: str) -> bytes:
    formula = f'=IF(ABS(F2)>{test},"Check","OK")'
    return _book(
        {"Params": PARAMS, "Model": {"F2": -1500, "G2": formula}},
        {"Model": {"G2": ("str", "Check")}},
    )


def _product(formula: str) -> bytes:
    return _book({"Model": {"B5": 10, "C5": 114, "D5": formula}}, {"Model": {"D5": 1140}})


FAILING = [
    pytest.param(
        _model("=D3*(1+Inputs!$B$3)"),
        _model("=D3*(1+0.15)"),
        "Model!E3",
        ["Inputs!$B$3"],
        ["0.15"],
        id="input-replaced-in-arithmetic",
    ),
    pytest.param(
        _limit("Params!$B$3"),
        _limit("1000"),
        "Model!G2",
        ["Params!$B$3"],
        ["1000"],
        id="threshold-replaced-in-comparison",
    ),
    pytest.param(
        _product("=B5*C5"),
        _product("=1140"),
        "Model!D5",
        ["B5", "C5"],
        ["1140"],
        id="calculation-replaced-by-its-result",
    ),
]


@pytest.mark.parametrize(("before", "after", "location", "references", "numbers"), FAILING)
def test_reference_replaced_by_a_number_fails(before, after, location, references, numbers):
    report = audit_files(before, after)

    assert report.outcome == "FAIL"
    [finding] = [f for f in report.findings if f.location == location]
    assert (finding.kind, finding.severity) == ("reference_replaced", "blocking")
    assert finding.references == references
    assert finding.constants == numbers
    assert finding.title == "Cell reference replaced by a typed number"
    assert f"no longer uses {', '.join(references)}" in finding.explanation
    checks = {check.id: check.status for check in report.checks}
    assert checks["formula_inputs_kept"] == "failed"


def test_reference_replaced_by_a_function_argument():
    # A number passed to a function counts too: the cap no longer follows B1.
    before = _book({"S": {"B1": 50, "B2": 80, "B3": "=MIN(B2,B1)"}}, {"S": {"B3": 50}})
    after = _book({"S": {"B1": 50, "B2": 80, "B3": "=MIN(B2,50)"}}, {"S": {"B3": 50}})

    report = audit_files(before, after)

    assert report.outcome == "FAIL"
    [finding] = [f for f in report.findings if f.location == "S!B3"]
    assert (finding.kind, finding.references, finding.constants) == (
        "reference_replaced",
        ["B1"],
        ["50"],
    )


PASSING = [
    pytest.param(
        _book({"S": {"C13": 1, "G13": 5, "H13": 6, "I13": "=SUM(C13:G13)"}}, {"S": {"I13": 6}}),
        _book({"S": {"C13": 1, "G13": 5, "H13": 6, "I13": "=SUM(C13:H13)"}}, {"S": {"I13": 12}}),
        "formula_changed",
        id="range-extended",
    ),
    pytest.param(
        _model("=D3*(1+Inputs!$B$3)"),
        # A row inserted above the input in Excel: the reference moves with it.
        _model(
            "=D3*(1+Inputs!$B$4)",
            {"A1": "Inputs", "A2": "Note", "A3": "Tax", "B3": 0.3, "A4": "Growth", "B4": 0.15},
        ),
        None,
        id="reference-shifted-by-inserted-row",
    ),
    pytest.param(
        _model("=D3*(1+Inputs!$B$3)"),
        _model("=ROUND(D3*(1+Inputs!$B$3),2)"),
        "formula_changed",
        id="wrapped-in-round",
    ),
]


@pytest.mark.parametrize(("before", "after", "kind"), PASSING)
def test_legitimate_changes_do_not_count_as_replaced_references(before, after, kind):
    report = audit_files(before, after)

    assert report.outcome == "PASS", [(f.kind, f.location) for f in report.findings]
    changes = [f.kind for f in report.findings if f.severity != "info"]
    assert changes == ([kind] if kind else [])


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("=D3*(1+INPUTS!$B$3)", "=D3*(1+0.15)", (["INPUTS!$B$3"], ["0.15"])),
        ("=B4*(1-TAXRATE)", "=B4*(1-30%)", (["TAXRATE"], ["30%"])),
        ("=SUM(C13:G13)", "=SUM(C13:H13)", ([], [])),
        ("=B2*1.1", "=B3*1.1", ([], [])),
        ("=SUM(B2:B3)", "=ROUND(SUM(B2:B3),2)", ([], [])),
        ("=100", "=200", ([], [])),
    ],
)
def test_replaced_references(before, after, expected):
    assert replaced_references(before, after) == expected


def test_engine_fails_a_replaced_reference(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    workbook.write_bytes(_model("=D3*(1+Inputs!$B$3)"))
    assert commit_file(tmp_path, workbook)["record"]["audit_status"] != "FAIL"
    workbook.write_bytes(_model("=D3*(1+0.15)"))

    result = commit_file(tmp_path, workbook)

    assert result["record"]["audit_status"] == "FAIL"
    [replaced] = result["diff"]["references_replaced"]
    assert (replaced["location"], replaced["references"], replaced["constants"]) == (
        "Model!E3",
        ["Inputs!$B$3"],
        ["0.15"],
    )
    assert any(
        violation["rule"] == "reference_replaced" and violation["location"] == "Model!E3"
        for violation in result["record"]["rule_violations"]
    )
