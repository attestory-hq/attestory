"""A lookup's typed key changed away from the label of the row it's in.

The row labelled Peer C looked up "Peer C"; retyped to "Peer B", it shows
Peer B's value under Peer C's label. That fails (lookup_key_changed, check
formula_inputs_kept). A key changed to match its label is a fix, and a key
in a row whose label isn't the key says nothing either way: both stay a
formula change for review.
"""

import openpyxl
import pytest
from test_js_parity import _save

from attestory.core import audit_files
from attestory.core.formulas import retyped_lookup_keys

PEERS = {"A1": "Peer", "B1": "EV/EBITDA", "A2": "Peer A", "B2": 8.5, "A3": "Peer B", "B3": 10.2,
         "A4": "Peer C", "B4": 9.1}


def _book(formula: str, label: str = "Peer C") -> bytes:
    book = openpyxl.Workbook()
    book.active.title = "Comps"
    for ref, value in {**PEERS, "A11": label, "B11": formula}.items():
        book.active[ref] = value
    return _save(book)


def _kinds(report):
    # The workbooks have no saved results: lookups aren't calculated.
    return [
        f.kind for f in report.findings if f.location == "Comps!B11" and f.kind != "not_calculated"
    ]


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ('=_xlfn.XLOOKUP("Peer C",A2:A4,B2:B4)', '=_xlfn.XLOOKUP("Peer B",A2:A4,B2:B4)', [("XLOOKUP", "Peer C", "Peer B")]),
        ('=INDEX(B2:B4,MATCH("Peer C",A2:A4,0))', '=INDEX(B2:B4,MATCH("Peer B",A2:A4,0))', [("MATCH", "Peer C", "Peer B")]),
        ('=VLOOKUP("Peer C",A2:B4,2,FALSE)', '=VLOOKUP("Peer B",A2:B4,2,FALSE)', [("VLOOKUP", "Peer C", "Peer B")]),
        ('=VLOOKUP("Peer C",A2:B4,2,FALSE)', '=VLOOKUP("Peer B",A2:B4,1,FALSE)', []),  # more than the key
        ('=IF(A11="Peer C",1,0)', '=IF(A11="Peer B",1,0)', []),  # not a lookup
    ],
)
def test_retyped_lookup_keys(old, new, expected):
    assert retyped_lookup_keys(old, new) == expected


def test_a_key_changed_away_from_its_label_fails():
    report = audit_files(
        _book('=_xlfn.XLOOKUP("Peer C",A2:A4,B2:B4)'), _book('=_xlfn.XLOOKUP("Peer B",A2:A4,B2:B4)')
    )

    assert report.outcome == "FAIL"
    [finding] = [f for f in report.findings if f.kind == "lookup_key_changed"]
    assert (finding.severity, finding.function, finding.header, finding.constants) == (
        "blocking", "XLOOKUP", "Peer C", ["Peer B"]
    )
    assert "now looks up Peer B instead of Peer C" in finding.explanation


def test_the_label_is_matched_without_case():
    report = audit_files(
        _book('=VLOOKUP("PEER C",A2:B4,2,FALSE)', "peer c"),
        _book('=VLOOKUP("Peer B",A2:B4,2,FALSE)', "peer c"),
    )

    assert _kinds(report) == ["lookup_key_changed"]


@pytest.mark.parametrize(
    ("old", "new", "label"),
    [
        ('=VLOOKUP("Peer B",A2:B4,2,FALSE)', '=VLOOKUP("Peer C",A2:B4,2,FALSE)', "Peer C"),  # a fix
        ('=VLOOKUP("Peer C",A2:B4,2,FALSE)', '=VLOOKUP("Peer B",A2:B4,2,FALSE)', "Selected peer"),
    ],
)
def test_other_key_changes_stay_reviews(old, new, label):
    report = audit_files(_book(old, label), _book(new, label))

    assert not [f for f in report.findings if f.severity == "blocking" and f.kind != "not_calculated"]
    assert _kinds(report) == ["formula_changed"]
