"""Defined names are compared between the original and the edited workbook.

- A name pointed at different cells: blocking name_redirected.
- A name deleted while formulas still use it: blocking name_removed (an
  information finding when nothing uses it).
- A new name: information finding name_added.

A name that only follows a renamed sheet, or cells moved by rows inserted or
deleted the way Excel does it, is not a change.
"""

import io
from pathlib import Path

import openpyxl
import pytest
from openpyxl.workbook.defined_name import DefinedName
from test_core_layout import _set_cache

from attestory.core import audit_files
from attestory.engine import commit_file, init_workspace

TAX = {"A1": "Tax", "B1": 0.3, "B2": 0, "A4": "Profit", "B4": 1000, "B5": "=B4*(1-TaxRate)"}


def _book(cells, cache=None, names=None, local=None, title="S") -> bytes:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = title
    for ref, value in cells.items():
        sheet[ref] = value
    for name, target in (names or {}).items():
        workbook.defined_names[name] = DefinedName(name, attr_text=target)
    for name, target in (local or {}).items():
        sheet.defined_names[name] = DefinedName(name, attr_text=target)
    buffer = io.BytesIO()
    workbook.save(buffer)
    data = buffer.getvalue()
    for ref, value in (cache or {}).items():
        data = _set_cache(data, 1, ref, value)
    return data


def _findings(report, kind):
    return [f for f in report.findings if f.kind == kind]


def _check(report, check_id):
    return next(c.status for c in report.checks if c.id == check_id)


def test_redirected_name_fails():
    report = audit_files(
        _book(TAX, {"B5": 700}, {"TaxRate": "S!$B$1"}),
        _book(TAX, {"B5": 1000}, {"TaxRate": "S!$B$2"}),
    )

    assert report.outcome == "FAIL"
    [finding] = _findings(report, "name_redirected")
    assert (finding.location, finding.severity) == ("TaxRate", "blocking")
    assert finding.before == {"refers_to": "cell B1 on the S sheet"}
    assert finding.after == {"refers_to": "cell B2 on the S sheet"}
    assert _check(report, "formula_inputs_kept") == "failed"


def test_redirected_range_name_fails():
    cells = {"B2": 1, "B3": 2, "B4": 3, "C1": "=SUM(Data)"}
    report = audit_files(
        _book(cells, {"C1": 6}, {"Data": "S!$B$2:$B$4"}),
        _book(cells, {"C1": 3}, {"Data": "S!$B$2:$B$3"}),
    )

    assert report.outcome == "FAIL"
    [finding] = _findings(report, "name_redirected")
    assert finding.after == {"refers_to": "cells B2:B3 on the S sheet"}


def test_removed_name_still_used_fails():
    report = audit_files(
        _book(TAX, {"B5": 700}, {"TaxRate": "S!$B$1"}),
        _book(TAX, {"B5": 700}),
    )

    assert report.outcome == "FAIL"
    [finding] = _findings(report, "name_removed")
    assert (finding.location, finding.severity) == ("TaxRate", "blocking")
    assert finding.title == "Name deleted while formulas use it"
    assert "1 formula still uses it" in finding.explanation
    assert finding.before == {"refers_to": "cell B1 on the S sheet"}
    assert _check(report, "formula_inputs_kept") == "failed"


def test_removed_unused_name_is_information():
    cells = {"B1": 1, "B2": 2}
    report = audit_files(_book(cells, names={"Spare": "S!$B$1"}), _book(cells))

    assert report.outcome == "PASS"
    [finding] = report.findings
    assert (finding.kind, finding.severity, finding.title) == (
        "name_removed",
        "info",
        "Name deleted",
    )


def test_added_name_is_information():
    cells = {"B1": 1, "B2": 2}
    report = audit_files(_book(cells), _book(cells, names={"Rate": "S!$B$2"}))

    assert report.outcome == "PASS"
    [finding] = report.findings
    assert (finding.kind, finding.location, finding.severity) == ("name_added", "Rate", "info")
    assert finding.after == {"refers_to": "cell B2 on the S sheet"}


def test_sheet_scoped_name_redirected_fails():
    cells = {"B1": 1, "B2": 2, "C1": "=Local*2"}
    report = audit_files(
        _book(cells, {"C1": 2}, local={"Local": "S!$B$1"}),
        _book(cells, {"C1": 4}, local={"Local": "S!$B$2"}),
    )

    assert report.outcome == "FAIL"
    [finding] = _findings(report, "name_redirected")
    assert finding.location == "S!Local"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            _book(TAX, {"B5": 700}, {"TaxRate": "S!$B$1"}, {"Local": "S!$B$4"}),
            _book(TAX, {"B5": 700}, {"TaxRate": "Tax!$B$1"}, {"Local": "Tax!$B$4"}, title="Tax"),
            id="sheet-renamed",
        ),
        pytest.param(
            _book(TAX, {"B5": 700}, {"TaxRate": "S!$B$1"}),
            _book(
                {"A1": "Note", "A2": "Tax", "B2": 0.3, "B3": 0, "A5": "Profit", "B5": 1000,
                 "B6": "=B5*(1-TaxRate)"},
                {"B6": 700},
                {"TaxRate": "S!$B$2"},
            ),
            id="row-inserted-above",
        ),
        pytest.param(
            _book(
                {"A1": "Note", "A2": "Tax", "B2": 0.3, "B3": 0, "A5": "Profit", "B5": 1000,
                 "B6": "=B5*(1-TaxRate)"},
                {"B6": 700},
                {"TaxRate": "S!$B$2"},
            ),
            _book(TAX, {"B5": 700}, {"TaxRate": "S!$B$1"}),
            id="row-deleted-above",
        ),
    ],
)
def test_names_that_follow_their_cells_are_unchanged(before, after):
    report = audit_files(before, after)

    assert report.outcome == "PASS", [(f.kind, f.location) for f in report.findings]
    assert not [f for f in report.findings if f.kind.startswith("name_")]


def test_engine_fails_a_removed_name_still_in_use(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    workbook.write_bytes(_book(TAX, {"B5": 700}, {"TaxRate": "S!$B$1"}))
    commit_file(tmp_path, workbook)
    workbook.write_bytes(_book(TAX, {"B5": 700}, {"Spare": "S!$B$2"}))

    result = commit_file(tmp_path, workbook)

    assert result["record"]["audit_status"] == "FAIL"
    changes = {(c["change"], c["location"], c["blocking"]) for c in result["diff"]["names_changed"]}
    assert changes == {("name_removed", "TaxRate", True), ("name_added", "Spare", False)}
    assert {(v["rule"], v["location"]) for v in result["record"]["rule_violations"]} == {
        ("name_removed", "TaxRate")
    }
