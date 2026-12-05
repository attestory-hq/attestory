"""Names over many cells: following an edit through them stays exact and fast,
and the browser core reads a name over hundreds of thousands of cells as the
Python core does."""

import io
import json
import shutil
import subprocess
from pathlib import Path

import openpyxl
import pytest
from openpyxl.workbook.defined_name import DefinedName

from attestory.core import read_workbook
from attestory.core.reach import _name_boxes, reached

DRIVER = Path(__file__).resolve().parent / "js" / "parity_driver.mjs"


def _cells(boxes):
    return {
        (sheet, col, row)
        for sheet, (c1, r1, c2, r2) in boxes
        for col in range(c1, c2 + 1)
        for row in range(r1, r2 + 1)
    }


def test_a_names_boxes_cover_exactly_its_cells():
    cells = ["S!A1", "S!A2", "S!B1", "S!B2", "S!C5", "S!A4", "T!B3", "S!B2"]
    boxes = _name_boxes({"status": "range", "locations": cells}, {"S", "T"})
    assert sorted(boxes) == [("S", (1, 1, 2, 2)), ("S", (1, 4, 1, 4)), ("S", (3, 5, 3, 5)), ("T", (2, 3, 2, 3))]
    assert _cells(boxes) == {("S", 1, 1), ("S", 1, 2), ("S", 2, 1), ("S", 2, 2), ("S", 3, 5), ("S", 1, 4), ("T", 2, 3)}
    assert _name_boxes({"status": "single", "location": "S!C3"}, {"S"}) == [("S", (3, 3, 3, 3))]
    assert _name_boxes({"status": "range", "locations": ["X!A1", "X!A2"]}, {"S"}) is None
    assert _name_boxes({"status": "external", "refers_to": "[1]S!A1"}, {"S"}) is None


def _book(rows: int, gap: bool) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "S"
    for row in range(1, rows + 1):
        sheet[f"A{row}"] = row
        sheet[f"B{row}"] = "=SUM(Data)"
    sheet["D1"] = 1
    text = f"S!$A$1:$A${rows // 2},S!$A${rows // 2 + 2}:$A${rows}" if gap else f"S!$A$1:$A${rows}"
    book.defined_names["Data"] = DefinedName("Data", attr_text=text)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def test_edits_reach_formulas_through_a_large_name():
    snapshot = read_workbook(_book(2000, gap=True))
    every = {f"S!B{row}" for row in range(1, 2001)}
    assert reached(snapshot, snapshot, ["S!A7"]) == every
    assert reached(snapshot, snapshot, ["S!A1001"]) == set()  # the gap in the name
    assert reached(snapshot, snapshot, ["S!D1"]) == set()


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_browser_core_reads_a_name_over_many_cells(tmp_path):
    path = tmp_path / "big.xlsx"
    book = openpyxl.Workbook()
    book.active.title = "Data"
    book.active["A1"] = 1
    book.defined_names["Filter"] = DefinedName("Filter", attr_text="Data!$A$2:$S$20000")
    book.save(path)
    case = {"id": "big", "original": None, "edited": str(path), "rules": None, "artifact": None}
    (tmp_path / "manifest.json").write_text(json.dumps({"cases": [case]}), encoding="utf-8")
    run = subprocess.run(["node", str(DRIVER), str(tmp_path / "manifest.json"), str(tmp_path / "js.json")],
                         capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    name = json.loads((tmp_path / "js.json").read_text())["big"]["edited"]["defined_names"]["Filter"]
    assert name["status"] == "range"
    assert name["locations"] == read_workbook(path).defined_names["Filter"]["locations"]
    assert len(name["locations"]) == 19 * 19999
