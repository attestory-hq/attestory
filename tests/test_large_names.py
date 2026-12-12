"""Names over many cells: following an edit through them stays exact and fast,
and the browser core reads a name over hundreds of thousands of cells as the
Python core does."""

import io
import json
import random
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

import openpyxl
import pytest
from openpyxl.workbook.defined_name import DefinedName

from attestory.core import read_workbook
from attestory.core.locations import canonical_boxes, describe_boxes, name_cell_count
from attestory.core.reach import _name_boxes, reached

DRIVER = Path(__file__).resolve().parent / "js" / "parity_driver.mjs"


def _reference_boxes(cells):
    """The decomposition the reader used to make from a name's list of cells:
    runs of rows in each column, then side-by-side columns with the same run."""
    rows = defaultdict(set)
    for sheet, col, row in cells:
        rows[(sheet, col)].add(row)
    columns = defaultdict(list)
    for (sheet, col), found in rows.items():
        found = sorted(found)
        start = found[0]
        for previous, row in zip(found, found[1:] + [None]):
            if row != previous + 1:
                columns[(sheet, start, previous)].append(col)
                start = row
    boxes = []
    for (sheet, r1, r2), cols in sorted(columns.items()):
        cols.sort()
        start = cols[0]
        for previous, col in zip(cols, cols[1:] + [None]):
            if col != previous + 1:
                boxes.append((sheet, start, r1, previous, r2))
                start = col
    return boxes


def test_canonical_boxes_are_the_cells_own_decomposition():
    """However a name writes its areas (overlapping, split, repeated), its
    canonical boxes are the same as those made from its cells one by one, so
    two names cover the same cells exactly when their areas are equal."""
    rng = random.Random(7)
    for _ in range(500):
        boxes = []
        for _ in range(rng.randint(1, 6)):
            c1, r1 = rng.randint(1, 8), rng.randint(1, 8)
            boxes.append((rng.choice("ST"), c1, r1, c1 + rng.randint(0, 4), r1 + rng.randint(0, 4)))
        cells = {
            (sheet, col, row)
            for sheet, c1, r1, c2, r2 in boxes
            for col in range(c1, c2 + 1)
            for row in range(r1, r2 + 1)
        }
        assert canonical_boxes(boxes) == _reference_boxes(cells), boxes
        assert canonical_boxes(list(reversed(boxes))) == canonical_boxes(boxes)


def test_a_name_is_kept_as_areas():
    info = describe_boxes([("S", 1, 1, 2, 2), ("S", 1, 4, 1, 4), ("S", 3, 5, 3, 5), ("T", 2, 3, 2, 3), ("S", 2, 2, 2, 2)])
    assert info == {"status": "range", "areas": ["S!A1:B2", "S!A4", "S!C5", "T!B3"]}
    assert name_cell_count(info) == 7
    assert describe_boxes([("S", 3, 3, 3, 3), ("S", 3, 3, 3, 3)]) == {"status": "single", "location": "S!C3"}
    assert sorted(_name_boxes(info, {"S", "T"})) == [("S", (1, 1, 2, 2)), ("S", (1, 4, 1, 4)), ("S", (3, 5, 3, 5)), ("T", (2, 3, 2, 3))]
    assert _name_boxes({"status": "single", "location": "S!C3"}, {"S"}) == [("S", (3, 3, 3, 3))]
    assert _name_boxes({"status": "range", "areas": ["X!A1:A2"]}, {"S"}) is None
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
    # 26 million cells: kept as one area, never as a list of its cells.
    book.defined_names["Filter"] = DefinedName("Filter", attr_text="Data!$A$2:$Z$1000001")
    book.save(path)
    case = {"id": "big", "original": None, "edited": str(path), "rules": None, "artifact": None}
    (tmp_path / "manifest.json").write_text(json.dumps({"cases": [case]}), encoding="utf-8")
    run = subprocess.run(["node", str(DRIVER), str(tmp_path / "manifest.json"), str(tmp_path / "js.json")],
                         capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    name = json.loads((tmp_path / "js.json").read_text())["big"]["edited"]["defined_names"]["Filter"]
    assert name == {"status": "range", "areas": ["Data!A2:Z1000001"]}
    assert read_workbook(path).defined_names["Filter"] == name


def _filtered(target: str) -> bytes:
    book = openpyxl.Workbook()
    book.active.title = "Data"
    book.active["A1"] = 1
    book.defined_names["Filter"] = DefinedName("Filter", attr_text=target)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_large_name_is_compared_the_same_in_both_cores(tmp_path):
    from attestory.core import audit_files

    pairs = {
        "same": (_filtered("Data!$A$2:$S$20000"), _filtered("Data!$A$2:$S$20000")),
        "moved": (_filtered("Data!$A$2:$S$20000"), _filtered("Data!$A$3:$S$20001")),
    }
    cases = []
    for key, (before, after) in pairs.items():
        (tmp_path / f"{key}-a.xlsx").write_bytes(before)
        (tmp_path / f"{key}-b.xlsx").write_bytes(after)
        cases.append({"id": key, "original": str(tmp_path / f"{key}-a.xlsx"),
                      "edited": str(tmp_path / f"{key}-b.xlsx"), "rules": None, "artifact": None})
    (tmp_path / "manifest.json").write_text(json.dumps({"cases": cases}), encoding="utf-8")
    run = subprocess.run(["node", str(DRIVER), str(tmp_path / "manifest.json"), str(tmp_path / "js.json")],
                         capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    javascript = json.loads((tmp_path / "js.json").read_text())
    for key, (before, after) in pairs.items():
        kinds = [f.kind for f in audit_files(before, after).findings if f.kind.startswith("name_")]
        assert kinds == ([] if key == "same" else ["name_redirected"])
        assert [f["kind"] for f in javascript[key]["report"]["findings"] if f["kind"].startswith("name_")] == kinds
