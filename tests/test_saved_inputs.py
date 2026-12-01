"""Edits that change results without changing any formula's text must fail.

Three misses from manual testing:
- A formula replaced by text that reads like it ("=D13/D2-1") was read as
  the same formula: PASS, with the growth number gone.
- A defined name pointed at another cell (TaxRate B1 -> B2): formulas
  unchanged, now using a 0% rate; PASS with no finding.
- An input edited in the file's XML with the saved totals left as they were:
  the totals no longer match the inputs; PASS.
"""

import io
from pathlib import Path

import openpyxl
import pytest
import yaml
from openpyxl.workbook.defined_name import DefinedName
from test_core_layout import _set_cache

from attestory.core import audit_files, read_workbook
from attestory.core.evaluate import stale_results
from attestory.engine import commit_file, init_workspace


def _book(cells, cache=None, names=None, text=()) -> bytes:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "S"
    for ref, value in cells.items():
        sheet[ref] = value
        if ref in text:
            sheet[ref].data_type = "s"  # stored as text, not as a formula
    for name, target in (names or {}).items():
        workbook.defined_names[name] = DefinedName(name, attr_text=target)
    buffer = io.BytesIO()
    workbook.save(buffer)
    data = buffer.getvalue()
    for ref, value in (cache or {}).items():
        data = _set_cache(data, 1, ref, value)
    return data


def _kinds(report):
    return [(f.kind, f.location) for f in report.findings]


GROWTH = {"D2": 100, "D13": 120, "E1": "=D13/D2-1"}
TAX = {"A1": "Tax", "B1": 0.3, "B2": 0, "A4": "Profit", "B4": 1000, "B5": "=B4*(1-TaxRate)"}


# -- 1. formula turned into text ------------------------------------------


def test_text_that_reads_like_a_formula_is_text():
    cell = read_workbook(_book(GROWTH, text={"E1"})).cells["S!E1"]
    assert (cell.formula, cell.value, cell.value_type) == (None, "=D13/D2-1", "text")


def test_formula_turned_into_text_fails():
    report = audit_files(_book(GROWTH, {"E1": 0.2}), _book(GROWTH, text={"E1"}))

    assert report.outcome == "FAIL"
    [finding] = report.findings
    assert (finding.kind, finding.location, finding.severity) == (
        "formula_replaced",
        "S!E1",
        "blocking",
    )
    assert finding.title == "Formula turned into text"
    assert 'the text "=D13/D2-1"' in finding.explanation


def test_engine_fails_formula_turned_into_text_and_its_formula_rule(tmp_path: Path):
    init_workspace(tmp_path)
    (tmp_path / ".attestory" / "rules.yaml").write_text(
        yaml.safe_dump({"must_be_formula": ["S!E1"]}), encoding="utf-8"
    )
    workbook = tmp_path / "Model.xlsx"
    workbook.write_bytes(_book(GROWTH, {"E1": 0.2}))
    commit_file(tmp_path, workbook)
    workbook.write_bytes(_book(GROWTH, text={"E1"}))

    record = commit_file(tmp_path, workbook)["record"]

    assert record["audit_status"] == "FAIL"
    assert {f["location"] for f in record["findings"] if f["kind"] == "hardcode_override"} == {
        "S!E1"
    }
    assert any(v["location"] == "S!E1" for v in record["rule_violations"])


# -- 2. defined name pointed elsewhere --------------------------------------


def test_name_pointed_at_another_cell_fails():
    report = audit_files(
        _book(TAX, {"B5": 700}, {"TaxRate": "S!$B$1"}),
        _book(TAX, {"B5": 1000}, {"TaxRate": "S!$B$2"}),
    )

    assert report.outcome == "FAIL"
    [finding] = [f for f in report.findings if f.kind == "name_redirected"]
    assert (finding.location, finding.severity) == ("TaxRate", "blocking")
    assert finding.before == {"refers_to": "cell B1 on the S sheet"}
    assert finding.after == {"refers_to": "cell B2 on the S sheet"}
    assert "1 formula uses TaxRate" in finding.explanation
    check = next(c for c in report.checks if c.id == "formula_inputs_kept")
    assert check.status == "failed"


def test_unused_name_pointed_elsewhere_fails():
    # Charts, data validation and rules can use a name without any formula.
    report = audit_files(
        _book({"B1": 1, "B2": 2}, names={"Spare": "S!$B$1"}),
        _book({"B1": 1, "B2": 2}, names={"Spare": "S!$B$2"}),
    )

    assert report.outcome == "FAIL"
    [finding] = report.findings
    assert (finding.kind, finding.severity) == ("name_redirected", "blocking")
    assert "No formula uses it" in finding.explanation


def test_name_moved_by_an_inserted_row_passes():
    inserted = {"A1": "Note", "A2": "Tax", "B2": 0.3, "B3": 0, "A5": "Profit", "B5": 1000,
                "B6": "=B5*(1-TaxRate)"}
    report = audit_files(
        _book(TAX, {"B5": 700}, {"TaxRate": "S!$B$1"}),
        _book(inserted, {"B6": 700}, {"TaxRate": "S!$B$2"}),
    )

    assert report.outcome == "PASS"
    assert "name_redirected" not in {kind for kind, _ in _kinds(report)}


def test_engine_fails_a_name_pointed_elsewhere(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    workbook.write_bytes(_book(TAX, {"B5": 700}, {"TaxRate": "S!$B$1"}))
    commit_file(tmp_path, workbook)
    workbook.write_bytes(_book(TAX, {"B5": 1000}, {"TaxRate": "S!$B$2"}))

    record = commit_file(tmp_path, workbook)["record"]

    assert record["audit_status"] == "FAIL"
    assert ("name_redirected", "TaxRate") in {
        (v["rule"], v["location"]) for v in record["rule_violations"]
    }


# -- 3. inputs edited, saved results kept -------------------------------------

INPUTS = {"B2": 100, "B3": 200, "B4": "=SUM(B2:B3)", "B5": "=B4*2"}
RESULTS = {"B4": 300, "B5": 600}


def test_saved_results_that_no_longer_match_their_inputs_fail():
    report = audit_files(_book(INPUTS, RESULTS), _book({**INPUTS, "B2": 500}, RESULTS))

    assert report.outcome == "FAIL"
    [stale] = [f for f in report.findings if f.kind == "result_out_of_date"]
    # B5 is consistent with the (out-of-date) total it uses; B4 is the one
    # whose saved result doesn't match its inputs.
    assert (stale.location, stale.calculated) == ("S!B4", 700)
    assert "gives 700, but the file's saved result is 300" in stale.explanation
    check = next(c for c in report.checks if c.id == "results_current")
    assert (check.status, check.detail) == ("failed", "1 formula has an out-of-date saved result.")


def test_stale_results_fail_without_an_original_too():
    report = audit_files(None, _book({**INPUTS, "B2": 500}, RESULTS))
    assert any(f.kind == "result_out_of_date" for f in report.findings)


@pytest.mark.parametrize(
    ("formula", "result"),
    [
        ("=SUM(B2:B3)", 300),
        ("=B2+B3*2", 500),
        ("=-B2^2", 10000),  # Excel negates before raising to a power
        ("=B2%", 1),
        ("=(B2+B3)/3", 100),
        ("=AVERAGE(B2:B3,B6)", 150),  # B6 is text: skipped by AVERAGE
        ("=MIN(B2:B3)+MAX(B2,B3)", 300),
        ("=SUM(B2:B3,B7)", 300),  # B7 is empty
        ("=B2*Rate", 50),
    ],
)
def test_recomputed_formulas_match_consistent_saved_results(formula, result):
    cells = {"B2": 100, "B3": 200, "B6": "n/a", "C1": 0.5, "D1": formula}
    snapshot = read_workbook(_book(cells, {"D1": result}, {"Rate": "S!$C$1"}))
    assert stale_results(snapshot) == []
    snapshot = read_workbook(_book(cells, {"D1": result + 1}, {"Rate": "S!$C$1"}))
    assert [item["location"] for item in stale_results(snapshot)] == ["S!D1"]


@pytest.mark.parametrize(
    "formula",
    [
        "=IF(B2>1,1,0)",  # other functions
        "=B2&B3",  # text
        "=B6+1",  # text in arithmetic: Excel may coerce it
        "=B2/B7",  # division by zero
        "=SUM(B:B)",  # whole columns
        "=SUM(D1:D2)",  # refers to itself
        "=Other!B2",  # a sheet that doesn't exist
    ],
)
def test_formulas_that_are_not_recomputed_are_skipped(formula):
    cells = {"B2": 100, "B3": 200, "B6": "n/a", "D1": formula}
    snapshot = read_workbook(_book(cells, {"D1": 123456}))
    assert stale_results(snapshot) == []


def test_engine_fails_stale_saved_results(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    workbook.write_bytes(_book(INPUTS, RESULTS))
    commit_file(tmp_path, workbook)
    workbook.write_bytes(_book({**INPUTS, "B2": 500}, RESULTS))

    record = commit_file(tmp_path, workbook)["record"]

    assert record["audit_status"] == "FAIL"
    [violation] = [v for v in record["rule_violations"] if v["rule"] == "result_out_of_date"]
    assert violation["location"] == "S!B4"
    assert violation["expected"] == "700 (calculated from the saved inputs)"
    assert violation["actual"] == "300 (saved result)"
