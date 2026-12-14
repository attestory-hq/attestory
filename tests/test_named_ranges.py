"""Defined names are compared between the original and the edited workbook.

- A name pointed at different cells: blocking name_redirected.
- A name deleted while formulas still use it: blocking name_removed (an
  information finding when nothing uses it).
- A new name: information finding name_added.

A name that only follows a renamed sheet, or cells moved by rows inserted or
deleted the way Excel does it, is not a change.
"""

import io

import openpyxl
import pytest
from edit_check import check_edit, problems
from openpyxl.workbook.defined_name import DefinedName
from test_core_layout import _set_cache

from attestory.core import audit_files

TAX = {"A1": "Tax", "B1": 0.3, "B2": 0, "A4": "Profit", "B4": 1000, "B5": "=B4*(1-TaxRate)"}
# A total over a named range, then the same with a row inserted inside the
# range and with one deleted from it, as Excel saves them: the name grows or
# shrinks with its range.
SALES = {"A1": "Sales", "B2": 10, "B3": 20, "B4": 30, "B5": 40, "B7": "=SUM(Data)"}
SALES_INSERTED = {"A1": "Sales", "B2": 10, "B3": 20, "B4": 5, "B5": 30, "B6": 40, "B8": "=SUM(Data)"}
SALES_DELETED = {"A1": "Sales", "B2": 10, "B3": 30, "B4": 40, "B6": "=SUM(Data)"}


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
        pytest.param(
            _book(SALES, {"B7": 100}, {"Data": "S!$B$2:$B$5"}),
            _book(SALES_INSERTED, {"B8": 105}, {"Data": "S!$B$2:$B$6"}),
            id="row-inserted-inside-a-range",
        ),
        pytest.param(
            _book(SALES, {"B7": 100}, {"Data": "S!$B$2:$B$5"}),
            _book(SALES_DELETED, {"B6": 80}, {"Data": "S!$B$2:$B$4"}),
            id="row-deleted-inside-a-range",
        ),
    ],
)
def test_names_that_follow_their_cells_are_unchanged(before, after):
    report = audit_files(before, after)

    assert report.outcome == "PASS", [(f.kind, f.location) for f in report.findings]
    assert not [f for f in report.findings if f.kind.startswith("name_")]


def test_column_swap_moves_formulas_and_names():
    def snapshot(swapped):
        return _book(
            {
                "A1": "Input",
                "B1": "Other" if swapped else "TaxRate",
                "C1": "TaxRate" if swapped else "Other",
                "B2": 0.2 if swapped else 0.3,
                "C2": 0.3 if swapped else 0.2,
                **({"C3": "=C2*2"} if swapped else {"B3": "=B2*2"}),
                "D2": "=TaxRate*100",
                "D3": "=SUM(B1:C2)",
            },
            {"D2": 30},
            {
                "TaxRate": "S!$C$2" if swapped else "S!$B$2",
                "Block": "S!$B$1:$C$2",
            },
        )

    report = audit_files(snapshot(False), snapshot(True))

    assert report.outcome == "PASS"
    assert not [f for f in report.findings if f.kind.startswith("name_")]
    assert not [f for f in report.findings if f.kind in {"formula_changed", "reference_repointed"}]


def test_a_range_name_that_doesnt_grow_with_an_inserted_row_fails():
    """Excel grows the name over the inserted row; one that still stops at the
    old last row now leaves a row out of the total."""
    report = audit_files(
        _book(SALES, {"B7": 100}, {"Data": "S!$B$2:$B$5"}),
        _book(SALES_INSERTED, {"B8": 70}, {"Data": "S!$B$2:$B$5"}),
    )

    [finding] = _findings(report, "name_redirected")
    assert finding.severity == "blocking"
    assert finding.before == {"refers_to": "cells B2:B6 on the S sheet"}
    assert finding.after == {"refers_to": "cells B2:B5 on the S sheet"}


def test_compare_fails_a_removed_name_still_in_use():
    report = check_edit(
        _book(TAX, {"B5": 700}, {"TaxRate": "S!$B$1"}),
        _book(TAX, {"B5": 700}, {"Spare": "S!$B$2"}),
    )

    assert report["outcome"] == "FAIL"
    changes = {
        (f["kind"], f["location"], f["severity"])
        for f in report["findings"]
        if f["kind"].startswith("name_")
    }
    assert changes == {("name_removed", "TaxRate", "blocking"), ("name_added", "Spare", "info")}
    assert problems(report) == {("name_removed", "TaxRate")}
