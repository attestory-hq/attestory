"""Formulas changed to hide errors (error_hidden) or to match lookups
approximately (lookup_made_approximate)."""

import io

import openpyxl
import pytest

from attestory.core import audit_files
from attestory.core.formulas import approximate_lookups, hidden_errors, logical_literal


@pytest.mark.parametrize(
    "old, new, expected",
    [
        ("=C2/B2-1", "=IFERROR(C2/B2-1,0)", [("IFERROR", "0")]),
        ("=C2/B2-1", '=IFERROR(C2/B2-1,"")', [("IFERROR", '""')]),
        ("=VLOOKUP(A1,T,2,FALSE)", "=_xlfn.IFNA(VLOOKUP(A1,T,2,FALSE),0)", [("IFNA", "0")]),
        ('=_xlfn.XLOOKUP("C",A2:A6,B2:B6)', '=_xlfn.XLOOKUP("C",A2:A6,B2:B6,0)', [("XLOOKUP", "0")]),
        # A second IFERROR, inside an existing one.
        ("=IFERROR(A1/B1,0)", "=IFERROR(IFERROR(A1/B1,1)/C1,0)", [("IFERROR", "1")]),
        # Still hidden: the fallback is a whole expression.
        ("=A1/B1", "=IFERROR(A1/B1,VLOOKUP(A1,T,2,FALSE))", [("IFERROR", "VLOOKUP(A1,T,2,FALSE)")]),
        # Not reported: the formula already had its IFERROR, or loses one.
        ("=IFERROR(A1/B1,0)", "=IFERROR(A1/B2,0)", []),
        ("=IFERROR(A1/B1,0)", "=IFERROR(A1/B1,1)", []),
        ("=IFERROR(A1/B1,0)", "=A1/B1", []),
        ('=_xlfn.XLOOKUP("C",A2:A6,B2:B6,0)', '=_xlfn.XLOOKUP("D",A2:A6,B2:B6,0)', []),
        ("=SUM(A1:A9)", "=SUM(A1:A10)", []),
    ],
)
def test_hidden_errors(old, new, expected):
    assert hidden_errors(old, new) == expected


@pytest.mark.parametrize(
    "old, new, expected",
    [
        ("=MATCH(K,A2:A9,0)", "=MATCH(K,A2:A9,1)", [("MATCH", "0", "1")]),
        ("=MATCH(K,A2:A9,0)", "=MATCH(K,A2:A9)", [("MATCH", "0", "")]),
        ("=MATCH(K,A2:A9,0)", "=MATCH(K,A2:A9,-1)", [("MATCH", "0", "-1")]),
        ("=VLOOKUP(K,T,2,FALSE)", "=VLOOKUP(K,T,2,TRUE)", [("VLOOKUP", "FALSE", "TRUE")]),
        ("=VLOOKUP(K,T,2,0)", "=VLOOKUP(K,T,2)", [("VLOOKUP", "0", "")]),
        ("=HLOOKUP(K,T,2,FALSE)", "=HLOOKUP(K,T,2,1)", [("HLOOKUP", "FALSE", "1")]),
        # TRUE() and FALSE(), as LibreOffice Calc saves them, are the values.
        ("=VLOOKUP(K,T,2,FALSE())", "=VLOOKUP(K,T,2,TRUE())", [("VLOOKUP", "FALSE", "TRUE")]),
        # MATCH reads TRUE as 1 and FALSE as 0.
        ("=MATCH(K,A2:A9,FALSE)", "=MATCH(K,A2:A9,TRUE)", [("MATCH", "FALSE", "TRUE")]),
        ("=MATCH(K,A2:A9,0)", "=MATCH(K,A2:A9,TRUE())", [("MATCH", "0", "TRUE")]),
        ("=_xlfn.XLOOKUP(K,A:A,B:B)", "=_xlfn.XLOOKUP(K,A:A,B:B,,-1)", [("XLOOKUP", "", "-1")]),
        ("=_xlfn.XMATCH(K,A:A,0)", "=_xlfn.XMATCH(K,A:A,1)", [("XMATCH", "0", "1")]),
        ("=INDEX(B:B,MATCH(K,A:A,0))", "=INDEX(B:B,MATCH(K,A:A,1))", [("MATCH", "0", "1")]),
        # Not reported: still exact, already approximate, made exact, wildcard,
        # another argument changed, or a different number of calls.
        ("=VLOOKUP(K,T,2,FALSE)", "=VLOOKUP(K,T,3,FALSE)", []),
        ("=VLOOKUP(K,T,2,FALSE)", "=VLOOKUP(K,T,2,0)", []),
        ("=VLOOKUP(K,T,2,FALSE)", "=VLOOKUP(K,T,2,FALSE())", []),
        ("=MATCH(K,A2:A9,FALSE)", "=MATCH(K,A2:A9,0)", []),
        ("=MATCH(K,A2:A9,1)", "=MATCH(K,A2:A9)", []),
        ("=MATCH(K,A2:A9,1)", "=MATCH(K,A2:A9,0)", []),
        ("=_xlfn.XLOOKUP(K,A:A,B:B)", "=_xlfn.XLOOKUP(K,A:A,B:B,,2)", []),
        ("=MATCH(K,A2:A9,0)", "=MATCH(K,A2:A9,0)+MATCH(J,A2:A9)", []),
    ],
)
def test_approximate_lookups(old, new, expected):
    assert approximate_lookups(old, new) == expected


@pytest.mark.parametrize(
    "argument, expected",
    [("TRUE()", "TRUE"), ("false ( )", "FALSE"), ("TRUE", "TRUE"), ("1", "1"), ("TRUE()+0", "TRUE()+0"), ("A1", "A1")],
)
def test_logical_literal(argument, expected):
    assert logical_literal(argument) == expected


def _book(cells: dict) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Model"
    for ref, value in cells.items():
        sheet[ref] = value
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


BASE = {
    "A2": "North", "B2": 100, "A3": "South", "B3": 0,
    "C2": "=B3/B2-1",
    "C3": '=INDEX(B2:B3,MATCH("South",A2:A3,0))',
}


def test_hiding_an_error_fails_the_audit():
    report = audit_files(_book(BASE), _book({**BASE, "C2": "=IFERROR(B3/B2-1,0)"}))
    assert report.outcome == "FAIL"
    finding = next(f for f in report.findings if f.kind == "error_hidden")
    assert finding.location == "Model!C2"
    assert finding.constants == ["0"]
    assert finding.title == "Error hidden"
    assert "IFERROR(..., 0) now shows 0 instead of any error" in finding.explanation
    check = next(c for c in report.checks if c.id == "errors_and_lookups_kept")
    assert check.status == "failed"


def test_an_approximate_lookup_fails_the_audit():
    new = '=INDEX(B2:B3,MATCH("South",A2:A3,1))'
    report = audit_files(_book(BASE), _book({**BASE, "C3": new}))
    assert report.outcome == "FAIL"
    finding = next(f for f in report.findings if f.kind == "lookup_made_approximate")
    assert finding.location == "Model!C3"
    assert "MATCH's match type changed from 0 (exact) to 1 (approximate)" in finding.explanation


def test_other_lookup_edits_pass_for_review():
    new = '=INDEX(B2:B3,MATCH("North",A2:A3,0))'
    report = audit_files(_book(BASE), _book({**BASE, "C3": new}))
    # Saved by a script, the changed formula has no result: INCOMPLETE, not FAIL.
    assert report.outcome == "INCOMPLETE"
    assert {f.kind for f in report.findings if f.severity != "info"} == {
        "formula_changed", "not_calculated"
    }
    assert next(c for c in report.checks if c.id == "errors_and_lookups_kept").status == "passed"


def test_compare_reports_a_hidden_error():
    from edit_check import check_edit, problems

    report = check_edit(_book(BASE), _book({**BASE, "C2": "=IFERROR(B3/B2-1,0)"}))
    assert report["outcome"] == "FAIL"
    assert [kind for kind, _ in problems(report)] == ["error_hidden"]
