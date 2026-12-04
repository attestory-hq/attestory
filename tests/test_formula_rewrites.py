"""Rewritten formulas versus small edits.

The checks for typed numbers (constant_added, reference_replaced,
limit_added) and for hidden errors (error_hidden) read an edit as "what
replaced what". That only works when the formula kept its shape: a full
rewrite, such as a lookup redone with INDEX and MATCH, is shown for review as
formula_changed instead. Formulas deleted with their row or column are listed,
not failed.
"""

import pytest
from test_core_layout import _book

from attestory.core import audit_files
from attestory.core.formulas import (
    added_constants,
    added_limits,
    hidden_errors,
    replaced_references,
)

# (original, edited): full rewrites, none of which types a number into the
# calculation or wraps the formula to hide its errors.
REWRITES = [
    # A lookup redone with a wider table and another column.
    ("=VLOOKUP(A7,A1:A5,6,FALSE)", "=VLOOKUP(A7,$A$1:$B$5,2,FALSE)"),
    # A broken IF restructured.
    ('=IF(B2<37.5,"2",)*IF(B2>37.5,"D2,1.5,")', '=IF(B2="","",IF(B2<37.5,D2*2,D2*1.5))'),
    # A lookup replaced by a list-extraction formula that blanks the extra rows.
    ("=VLOOKUP(D2,A:B,2,0)", '=IFERROR(INDEX(B:B,MATCH(D2,A:A,0)+ROWS($1:1)-1),"")'),
    # A hand-written weighting replaced by SUMPRODUCT.
    ("=(D3*70)+(E3*69)+(F3*64)", "=SUMPRODUCT(--(82-RIGHT(D$2:F$2,2)),D3:F3)"),
    # One reference replaced by a formula that computes the row.
    ("=A25", "=INDEX(A:A,(ROWS($1:1)-1)*16+25)"),
    # +0 turns a number stored as text into a number; it adjusts nothing.
    ("=VLOOKUP(F2,Supplier[],2,FALSE)", "=VLOOKUP(F2+0,Supplier[],2,FALSE)"),
    # A second MATCH added to the row offset: new logic, with new cells.
    ("=INDEX(Data!C3:G20,MATCH(A14,Data!A3:A20,0),2)",
     "=INDEX(Data!C3:G20,MATCH(A14,Data!A3:A20,0)+MATCH(A15,Data!B3:B20,0)-1,2)"),
    # One SUMIFS replaced by AGGREGATE, which lines up with a swap but isn't one.
    ('=SUMIFS(G3:G21,G3:G21,"<>#N/A")+SUMIFS(R3:R21,R3:R21,"Yes")',
     '=SUMIFS(G3:G21,G3:G21,">0")+_xlfn.AGGREGATE(9,6,R3:R21)'),
]

# (original, edited, check, expected): small edits the checks must still catch.
SMALL_EDITS = [
    ("=SUM(B2:B13)", "=SUM(B2:B13)+5000", added_constants, ["5000"]),
    ("=B4+1", "=B4+2", added_constants, ["2"]),
    ("=B2+B3", "=(B2+B3)*1.05", added_constants, ["1.05"]),
    ("=SUM(D2:D13)", "=MAX(SUM(D2:D13),20000)", added_limits, [("MAX", "20000")]),
    ("=D3*(1+Inputs!$B$3)", "=D3*(1+0.15)", replaced_references, (["INPUTS!$B$3"], ["0.15"])),
    ("=B5*C5", "=1140", replaced_references, (["B5", "C5"], ["1140"])),
    ("=IF(F2>Params!$B$3,1,0)", "=IF(F2>1000,1,0)", replaced_references, (["PARAMS!$B$3"], ["1000"])),
    # The range rolled forward and a typed 500 appeared.
    ("=SUM(C7:L7)", "=SUM(C7:M7)+500", replaced_references, (["C7:L7"], ["500"])),
    ("=C2/B2-1", "=IFERROR(C2/B2-1,0)", hidden_errors, [("IFERROR", "0")]),
    ('=_xlfn.XLOOKUP("C",A2:A6,B2:B6)', '=_xlfn.XLOOKUP("C",A2:A6,B2:B6,0)', hidden_errors, [("XLOOKUP", "0")]),
]


@pytest.mark.parametrize("old, new", REWRITES)
def test_rewrites_are_not_read_as_typed_numbers_or_hidden_errors(old, new):
    assert added_constants(old, new) == []
    assert added_limits(old, new) == []
    assert replaced_references(old, new) == ([], [])
    assert hidden_errors(old, new) == []


def test_a_lookup_rewritten_another_way_is_not_read_as_approximate():
    from attestory.core.formulas import approximate_lookups

    old = "=A5-INDEX($A$4:$A4,MATCH(B5,$B$4:$B4,0),1)"
    new = "=IFERROR(A5-INDEX($A$1:A4,MATCH(2,(1/(B5=$B$1:B4)))),A5-A5)"
    assert approximate_lookups(old, new) == []
    # Only the match type changed (the $ signs don't count): approximate.
    assert approximate_lookups("=MATCH(K,A2:A9,0)", "=MATCH(K,$A$2:$A$9,1)") == [
        ("MATCH", "0", "1")
    ]


@pytest.mark.parametrize("old, new, check, expected", SMALL_EDITS)
def test_small_edits_are_still_caught(old, new, check, expected):
    assert check(old, new) == expected


def _model(formula: str, value: float) -> tuple[dict, dict]:
    cells = {"Model": {"A1": 4, "A2": 6, "B1": 10, "C1": formula}}
    return cells, {"Model": {"C1": value}}


def test_a_rewritten_formula_is_shown_for_review():
    before = _model("=VLOOKUP(A1,A1:A2,1,FALSE)", 4)
    after = _model("=INDEX($A$1:$B$2,MATCH(A1,$A$1:$A$2,0),2)", 10)
    report = audit_files(_book(*before), _book(*after))
    assert report.outcome == "PASS"
    assert [(f.kind, f.severity) for f in report.findings if f.location == "Model!C1"] == [
        ("formula_changed", "review")
    ]


def test_deleting_a_row_lists_its_formula_without_failing():
    before = {"S": {"A1": "a", "B1": 1, "C1": "=B1*2", "A2": "b", "B2": 2, "C2": "=B2*3"}}
    after = {"S": {"A1": "b", "B1": 2, "C1": "=B1*3"}}
    report = audit_files(
        _book(before, {"S": {"C1": 2, "C2": 6}}), _book(after, {"S": {"C1": 6}})
    )
    assert report.outcome == "PASS"
    [deleted] = [f for f in report.findings if f.kind == "formula_deleted"]
    assert (deleted.location, deleted.severity) == ("S!C1 (deleted)", "info")
    assert deleted.title == "Formula deleted with its row or column"
    assert "=B1*2" in deleted.explanation
    assert next(c for c in report.checks if c.id == "formulas_kept").status == "passed"


def test_deleting_a_row_that_other_formulas_use_still_fails():
    # Excel turns the reference to the deleted row into #REF!.
    before = {"S": {"B1": 1, "C1": "=B1*2", "B2": 2, "D1": "=C1+1"}}
    after = {"S": {"B1": 2, "D1": "=#REF!+1"}}
    report = audit_files(
        _book(before, {"S": {"C1": 2, "D1": 3}}), _book(after, {"S": {"D1": "#REF!"}})
    )
    assert report.outcome == "FAIL"
    assert "new_error" in {f.kind for f in report.findings if f.severity == "blocking"}
