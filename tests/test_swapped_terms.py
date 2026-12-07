"""Formulas edited only by pointing references elsewhere or flipping a sign.

- A reference that now reads only empty cells, where it read a value, fails
  (reads_empty_cells): the result changed though no input did. The usual
  cause is $ signs dropped from a reference copied along a row.
- A reference pointed at other filled cells (reference_repointed) and a sign
  flipped (sign_flipped) are for a look, not a failure: fixing a wrong
  reference or sign looks the same as breaking a right one.
- A range that grows, shrinks or shifts, and a reference that only lost or
  gained $ signs, are none of these.
"""

import openpyxl
import pytest
from test_js_parity import _save

from attestory.core import audit_files
from attestory.core.formulas import swapped_terms

INPUTS = {"A1": "WACC", "B1": 0.09, "A2": "Terminal growth", "B2": 0.02, "A3": "Tax rate", "B3": 0.25}


def _book(model: dict, inputs: dict = INPUTS) -> bytes:
    book = openpyxl.Workbook()
    book.active.title = "Inputs"
    for ref, value in inputs.items():
        book.active[ref] = value
    sheet = book.create_sheet("Model")
    for ref, value in model.items():
        sheet[ref] = value
    return _save(book)


def _kinds(report):
    return [(f.kind, f.severity, f.location) for f in report.findings if f.kind != "value_changed"]


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("=F4*(1+Inputs!$B$2)", "=F4*(1+Inputs!$B$3)", ([("INPUTS!$B$2", "INPUTS!$B$3")], [])),
        ("=B2+B6", "=B2-B6", ([], [("B6", "subtracted")])),
        ("=B2-B6", "=B2+B6", ([], [("B6", "added")])),
        ("=B6", "=-B6", ([], [("B6", "subtracted")])),
        ("=-B6", "=B6", ([], [("B6", "added")])),
        ("=B2-SUM(B3:B4)", "=B2+SUM(B3:B4)", ([], [("SUM(...)", "added")])),
        ("=B2+(B3)", "=B2-(B3)", None),  # a sign before brackets: no one term to name
        ("=B2+B6", "=B2+B6*2", None),  # anything else in the edit
        ("=B2+B6", "=B2-B7", None),
        ("=B2", "=B2", None),
    ],
)
def test_swapped_terms(old, new, expected):
    assert swapped_terms(old, new) == expected


def test_dropped_dollar_signs_that_now_read_empty_cells_fail():
    model = {"A1": "Year", "B1": 2026, "C1": 2027, "B2": 100, "C2": 110}
    before = {**model, "B4": "=B2*(1-Inputs!$B$3)", "C4": "=C2*(1-Inputs!$B$3)"}
    after = {**model, "B4": "=B2*(1-Inputs!B3)", "C4": "=C2*(1-Inputs!C3)"}

    report = audit_files(_book(before), _book(after))

    assert report.outcome == "FAIL"
    assert sorted(_kinds(report)) == [
        ("formula_changed", "review", "Model!B4"),  # still reads B3: only its $ signs changed
        ("reads_empty_cells", "blocking", "Model!C4"),
    ]
    finding = next(f for f in report.findings if f.kind == "reads_empty_cells")
    assert finding.references == ["Inputs!C3"]
    assert finding.instead_of == ["Inputs!$B$3"]
    assert "It now reads Inputs!C3, which is empty, where it read Inputs!$B$3 (0.25)." in (
        finding.explanation
    )
    assert finding.next_step == "Point it back at Inputs!$B$3, or fill in Inputs!C3."
    [check] = [c for c in report.checks if c.id == "formula_inputs_kept"]
    assert check.status == "failed"


def test_a_reference_moved_to_another_input_is_for_a_look():
    before = {"B9": "=100*(1+Inputs!$B$2)/(Inputs!$B$1-Inputs!$B$2)"}
    after = {"B9": "=100*(1+Inputs!$B$3)/(Inputs!$B$1-Inputs!$B$3)"}

    report = audit_files(_book(before), _book(after))

    assert report.outcome == "PASS"
    [finding] = [f for f in report.findings if f.kind == "reference_repointed"]
    assert finding.severity == "review"
    assert finding.references == ["Inputs!$B$3"]
    assert finding.instead_of == ["Inputs!$B$2"]
    assert (
        "It now reads Inputs!$B$3 (Tax rate) where it read Inputs!$B$2 (Terminal growth)."
        in finding.explanation
    )


def test_a_reference_moved_between_empty_cells_is_for_a_look():
    """Nothing was read before either: the result didn't change."""
    report = audit_files(_book({"B9": "=Inputs!D7*2"}), _book({"B9": "=Inputs!D8*2"}))

    assert _kinds(report) == [("reference_repointed", "review", "Model!B9")]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("=SUM(Inputs!B1:B2)", "=SUM(Inputs!B1:B3)"),  # extended
        ("=SUM(Inputs!B1:B2)", "=SUM(Inputs!B2:B3)"),  # shifted
        ("=Inputs!$B$3*2", "=Inputs!B3*2"),  # $ signs only
    ],
)
def test_ranges_that_grow_or_shift_are_ordinary_changes(before, after):
    report = audit_files(_book({"B9": before}), _book({"B9": after}))

    assert _kinds(report) == [("formula_changed", "review", "Model!B9")]


def test_a_flipped_sign_is_for_a_look():
    bridge = {"A2": "Operating income", "B2": 400, "A6": "Adjustments", "B6": 30}
    report = audit_files(_book({**bridge, "B7": "=B2+B6"}), _book({**bridge, "B7": "=B2-B6"}))

    assert report.outcome == "PASS"
    [finding] = [f for f in report.findings if f.kind == "sign_flipped"]
    assert finding.severity == "review"
    assert finding.references == ["B6"]
    assert finding.detail == "subtracted"
    assert "B6 is now subtracted where it was added." in finding.explanation


def test_the_same_repoint_down_a_column_is_one_group():
    before = {f"C{row}": f"=B{row}*Inputs!$B$2" for row in range(1, 9)}
    after = {f"C{row}": f"=B{row}*Inputs!$B$3" for row in range(1, 9)}
    values = {f"B{row}": row for row in range(1, 9)}

    report = audit_files(_book({**values, **before}), _book({**values, **after}))

    assert len([f for f in report.findings if f.kind == "reference_repointed"]) == 8
    [group] = report.groups
    assert (group.kind, group.count, group.location) == ("reference_repointed", 8, "Model!C1:C8")
