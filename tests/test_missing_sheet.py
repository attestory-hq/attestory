"""Formulas that refer to a worksheet the workbook no longer has must fail.

A script that deletes a sheet (or renames it) leaves =Inputs!B1*2 with its
old saved result: nothing looks wrong until Excel recalculates it to #REF!.
The corpus (tests/fixtures/corpus/cases.yaml) covers whole edits through both
cores; this file covers how references are read and the engine's receipt.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from test_corpus import build

from attestory.core import audit, read_workbook
from attestory.core.formulas import sheet_references
from attestory.engine import commit_file, init_workspace

ROOT = Path(__file__).resolve().parents[1]

REFERENCES = [
    ("=Inputs!B1*2", ["Inputs"]),
    ("='Q4 Plan'!B4+'O''Brien'!A1", ["Q4 Plan", "O'Brien"]),
    ("=SUM(Jan:Dec!B4)", ["Jan", "Dec"]),
    ("=SUM('Jan 1:Dec 1'!B4)", ["Jan 1", "Dec 1"]),
    ("=SUM(Inputs!A1:Inputs!B2)", ["Inputs"]),
    ("=inputs!b1+INPUTS!B2", ["inputs"]),
    ("=SUM(Data!A:A)+Data!1:1", ["Data"]),
    ("=Inputs!Rate", ["Inputs"]),
    ("{=SUM(Inputs!B1:B3*2)}", []),  # not a formula without "="
    ("={SUM(Inputs!B1:B3*2)}", ["Inputs"]),
    # Not worksheets of this workbook.
    ("=[1]Inputs!B1", []),
    ("='[Book.xlsx]Q4 Plan'!B4", []),
    ("=[1]!Rate", []),
    ('=IF(A1="Inputs!B1",1,2)', []),
    ('=INDIRECT("\'Q4 Plan\'!B4")', []),
    ("=#REF!B1*2", []),
    ("=Rate*2", []),
    ("=SUM(Table1[Amount])", []),
    ("=SUM(", []),
]


@pytest.mark.parametrize(("formula", "sheets"), REFERENCES)
def test_sheet_references(formula, sheets):
    assert sheet_references(formula) == sheets


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_javascript_reads_sheet_references_the_same_way():
    script = (
        f"import {{sheetReferences}} from {json.dumps((ROOT / 'web' / 'attestory-core.mjs').as_uri())};"
        f"const formulas = {json.dumps([formula for formula, _ in REFERENCES])};"
        "console.log(JSON.stringify(formulas.map((f) => sheetReferences(f))));"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(run.stdout) == [sheets for _, sheets in REFERENCES]


INPUTS = {"Inputs": {"B1": 0.3}}
CACHE = {"Model": {"B1": 0.6}}
ORIGINAL = build({"sheets": {**INPUTS, "Model": {"B1": "=Inputs!B1*2"}}, "cache": CACHE})
DELETED = build({"sheets": {"Model": {"B1": "=Inputs!B1*2"}}, "cache": CACHE})


def test_reference_to_a_missing_sheet_fails_without_an_original():
    report = audit(None, read_workbook(DELETED))

    assert report.outcome == "FAIL"
    [finding] = [f for f in report.findings if f.kind == "missing_sheet"]
    assert (finding.location, finding.sheet) == ("Model!B1", "Inputs")
    assert finding.after["formula"] == "=Inputs!B1*2"
    assert finding.title == "Formula refers to a missing sheet"
    check = next(c for c in report.checks if c.id == "sheets_exist")
    assert (check.status, check.detail) == ("failed", "1 formula refers to a sheet that doesn't exist.")


def test_deleted_sheet_finding_names_cell_formula_and_sheet():
    report = audit(read_workbook(ORIGINAL), read_workbook(DELETED))

    assert report.outcome == "FAIL"
    [finding] = [f for f in report.findings if f.kind == "missing_sheet"]
    assert finding.severity == "blocking"
    assert finding.title == "Formula refers to a deleted sheet"
    assert finding.explanation == (
        "Cell B1 on the Model sheet has the formula =Inputs!B1*2, which uses the "
        "Inputs sheet. That sheet was deleted. Its saved result, 0.6, is left over "
        "from before, and Excel will show #REF! when it recalculates."
    )


def test_reference_that_was_already_missing_does_not_fail_the_edit():
    report = audit(read_workbook(DELETED), read_workbook(DELETED))

    assert report.outcome == "PASS"
    [finding] = [f for f in report.findings if f.sheet]
    assert (finding.kind, finding.severity) == ("existing_missing_sheet", "info")


def test_engine_fails_a_formula_left_on_a_deleted_sheet(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    workbook.write_bytes(ORIGINAL)
    commit_file(tmp_path, workbook)
    workbook.write_bytes(DELETED)

    record = commit_file(tmp_path, workbook)["record"]

    assert record["audit_status"] == "FAIL"
    [violation] = [v for v in record["rule_violations"] if v["rule"] == "missing_sheet"]
    assert violation["location"] == "Model!B1"
    assert violation["expected"] == "a sheet called Inputs"
    assert violation["actual"] == "no sheet called Inputs (formula =Inputs!B1*2)"


def test_engine_passes_an_unreferenced_sheet_deleted(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    workbook.write_bytes(
        build(
            {
                "sheets": {**INPUTS, "Model": {"B1": "=Inputs!B1*2"}, "Notes": {"A1": "Scratch"}},
                "cache": CACHE,
            }
        )
    )
    commit_file(tmp_path, workbook)
    workbook.write_bytes(ORIGINAL)

    record = commit_file(tmp_path, workbook)["record"]

    assert not [v for v in record["rule_violations"] if v["rule"] == "missing_sheet"]
