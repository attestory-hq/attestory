"""A workbook stays readable when one part is damaged, as files saved by other
apps sometimes are: a link to another workbook whose cached values aren't
valid XML, a name whose text can't be read as a formula, an autofilter on
whole rows, or a formula that can't be read. Both cores read them the same way."""

import hashlib
import io
import json
import shutil
import subprocess
import warnings
import zipfile
from pathlib import Path

import openpyxl
import pytest
from test_core_layout import _book
from test_resaved_workbooks import BOOK_A, _named, _with_links

from attestory.core import read_workbook

DRIVER = Path(__file__).resolve().parent / "js" / "parity_driver.mjs"
CELLS = {"S": {"A1": 1, "B1": "=[1]Data!A1*2"}}


def _broken_link() -> bytes:
    """A link part with cached values holding an unescaped & (invalid XML)."""
    data = _with_links(_book(CELLS, {"S": {"B1": 2}}), [BOOK_A])
    source = zipfile.ZipFile(io.BytesIO(data))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as package:
        for item in source.infolist():
            text = source.read(item.filename)
            if item.filename == "xl/externalLinks/externalLink1.xml":
                text = text.replace(
                    b"</externalLink>",
                    b"<sheetDataSet><sheetData sheetId=\"0\"><row r=\"1\"><cell r=\"A1\" t=\"str\">"
                    b"<v>P G & E</v></cell></row></sheetData></sheetDataSet></externalLink>",
                )
            package.writestr(item, text)
    return output.getvalue()


def _garbled_name() -> bytes:
    return _named({"S": {"A1": 1}}, {"Canada": (None, "OFFSET(#REF!,#REF!,4,ROWS(#NAME!CANADA),1)")})


def _whole_row_filter() -> bytes:
    """An autofilter on whole rows (3:6), with a filter column inside it."""
    data = _book({"S": {"A3": "Region", "B3": "Amount", "A4": "North", "B4": 10, "B5": 20, "B7": "=SUM(B4:B5)"}},
                 {"S": {"B7": 30}})
    source = zipfile.ZipFile(io.BytesIO(data))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as package:
        for item in source.infolist():
            text = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                text = text.replace(
                    b"</sheetData>",
                    b'</sheetData><autoFilter ref="3:6"><filterColumn colId="0"/></autoFilter>',
                )
            package.writestr(item, text)
    return output.getvalue()


def _unbalanced_formula() -> bytes:
    """A ")" with nothing open, as a tool that rewrote formula text can leave."""
    cells = {"A1": "Units", "B1": "Price", "C1": "Total", "D1": "Check", "E1": "Next"}
    for row in range(2, 9):
        cells |= {f"A{row}": row, f"B{row}": row * 2, f"C{row}": f"=A{row}*B{row}", f"E{row}": f"=A{row}+1"}
    cells |= {"C5": "=A5*B5)", "D2": "=[Item_3],0)", "E6": "=A6+2"}
    return _book({"Plan": cells})


def _notes_saved_as_formulas() -> bytes:
    """Notes typed with a leading "=" and saved as formulas: "# of" is no error
    code, so they can't be read, in a row of formulas that follow a pattern."""
    cells = {f"{column}1": f"Head {column}" for column in "ABCDEFGHIJ"}
    for row, (left, right) in {2: (11, 1), 3: (10, 2), 5: (7, 5), 6: (6, 6)}.items():
        cells |= {f"A{row}": f"Item {row}", f"B{row}": f'=IF(A{row}<>"",A{row}+7,"")', f"C{row}": row,
                  f"D{row}": row * 3, f"E{row}": "note", f"H{row}": f"=(C{row}*D{row})/12*{left}",
                  f"I{row}": f"=(C{row}*D{row})/12*{right}", f"J{row}": f"=SUM(H{row}:I{row})"}
    cells |= {"B4": '=IF(A4<>"",A4+7,"")', "F2": "=(Units*Hours Saved)/# of Weeks Left",
              "F5": "=(Units*Hours Saved)/# of Weeks Left", "G2": "=(Units*Hours Saved)/# of Weeks Next Year",
              "G5": "=(Units*Hours Saved)/# of Weeks Next Year", "F3": "=(Units*Cost Saved)/# of Weeks Left",
              "G3": "=(Units*Cost Saved)/# of Weeks Left", "F4": "note", "G4": "note", "F6": "note", "G6": "note"}
    return _book({"Plan": cells})


@pytest.mark.parametrize("build", [_unbalanced_formula, _notes_saved_as_formulas])
def test_a_formula_that_cant_be_read_leaves_the_rest_checked(build):
    from attestory import lint_workbook

    report = lint_workbook(build(), select="ALL")
    assert report["outcome"] != "CRASH"
    if build is _unbalanced_formula:
        assert "Plan!E6" in {finding["location"] for finding in report["findings"] if finding["code"] == "STR001"}


def test_compare_reads_past_a_formula_that_cant_be_read():
    from attestory.core import audit

    before = _book({"Plan": {"A2": 2, "B2": 4, "C2": "=A2*B2", "A3": 3, "B3": 6, "C3": "=A3*B3",
                             "A4": 4, "B4": 8, "C4": 32}})
    after = _book({"Plan": {"A2": 2, "B2": 4, "C2": "=A2*B2", "A3": 3, "B3": 6, "C3": "=A3*B3",
                            "A4": 4, "B4": 8, "C4": "=A4*B4)"}})
    report = audit(read_workbook(before), read_workbook(after)).to_dict()
    assert any(finding["location"] == "Plan!C4" for finding in report["findings"])


def test_an_autofilter_on_whole_rows_is_still_read():
    data = _whole_row_filter()
    snapshot = read_workbook(data)
    assert snapshot.cells["S!B7"].formula == "=SUM(B4:B5)"
    assert snapshot.cells["S!B7"].value == 30
    assert snapshot.cells["S!A4"].value == "North"
    assert snapshot.sha256 == hashlib.sha256(data).hexdigest()  # the file as given


def test_a_link_with_invalid_cached_values_is_still_read():
    snapshot = read_workbook(_broken_link())
    assert snapshot.cells["S!B1"].normalized_formula == "[ACTUALS_2024_XLS]DATA!A1*2"
    assert snapshot.external_references == ["S!B1"]


def test_a_name_that_cant_be_read_as_a_formula_is_unsupported():
    snapshot = read_workbook(_garbled_name())
    assert snapshot.defined_names["Canada"] == {
        "status": "unsupported", "refers_to": "OFFSET(#REF!,#REF!,4,ROWS(#NAME!CANADA),1)"
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_both_cores_read_them_the_same(tmp_path):
    from test_js_parity import _first_difference

    from attestory.core import audit

    cases = []
    for name, data in (("link", _broken_link()), ("name", _garbled_name()), ("filter", _whole_row_filter()),
                       ("unbalanced", _unbalanced_formula()), ("notes", _notes_saved_as_formulas())):
        path = tmp_path / f"{name}.xlsx"
        path.write_bytes(data)
        cases.append({"id": name, "original": str(path), "edited": str(path), "rules": None, "artifact": None})
    (tmp_path / "manifest.json").write_text(json.dumps({"cases": cases}), encoding="utf-8")
    run = subprocess.run(["node", str(DRIVER), str(tmp_path / "manifest.json"), str(tmp_path / "js.json")],
                         capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    javascript = json.loads((tmp_path / "js.json").read_text())
    for case in cases:
        snapshot = read_workbook(case["edited"])
        python = json.loads(json.dumps({"original": snapshot.to_dict(), "edited": snapshot.to_dict(),
                                        "report": audit(snapshot, snapshot).to_dict()}))
        assert _first_difference(python, javascript[case["id"]]) is None, case["id"]


def _unsettable_print_area() -> bytes:
    """A print area of whole rows (Model!$1:$14), which openpyxl can't set and
    warns about, as Excel writes for some workbooks."""
    book = openpyxl.Workbook()
    book.active.title = "Model"
    book.active["A1"] = 1
    data = io.BytesIO()
    book.save(data)
    source = zipfile.ZipFile(io.BytesIO(data.getvalue()))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as package:
        for item in source.infolist():
            content = source.read(item)
            if item.filename == "xl/workbook.xml":
                content = content.replace(
                    b"<definedNames />",
                    b'<definedNames><definedName name="_xlnm.Print_Area" localSheetId="0">'
                    b"Model!$1:$14</definedName></definedNames>",
                )
            package.writestr(item, content)
    return output.getvalue()


def test_openpyxl_warnings_are_not_shown():
    data = _unsettable_print_area()
    with warnings.catch_warnings(record=True) as shown:
        warnings.simplefilter("always")
        openpyxl.load_workbook(io.BytesIO(data), read_only=True)
    assert shown, "the workbook should make openpyxl warn"
    with warnings.catch_warnings(record=True) as shown:
        warnings.simplefilter("always")
        snapshot = read_workbook(data)
    assert shown == []
    assert snapshot.cells["Model!A1"].value == 1


def _filled_right_of_a_new_formula() -> tuple[bytes, bytes]:
    # C2:F4 each read the cell two columns to their left, A2 has a formula of
    # its own. A formula typed into B2 breaks the pattern, and the pattern
    # written at B2 would read a column left of A.
    rows = {f"{col}{row}": f"={left}{row}*2" for row in (2, 3, 4)
            for col, left in zip("CDEF", "ABCD")}
    return (_book({"Plan": {"A2": "=1+1", "B2": 5, **rows}}),
            _book({"Plan": {"A2": "=1+1", "B2": "=7*2", **rows}}))


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_both_cores_compare_past_a_pattern_that_runs_off_the_sheet(tmp_path):
    from test_js_parity import _first_difference

    from attestory.core import audit

    before, after = _filled_right_of_a_new_formula()
    (tmp_path / "before.xlsx").write_bytes(before)
    (tmp_path / "after.xlsx").write_bytes(after)
    case = {"id": "edge", "original": str(tmp_path / "before.xlsx"), "edited": str(tmp_path / "after.xlsx"),
            "rules": None, "artifact": None}
    (tmp_path / "manifest.json").write_text(json.dumps({"cases": [case]}), encoding="utf-8")
    run = subprocess.run(["node", str(DRIVER), str(tmp_path / "manifest.json"), str(tmp_path / "js.json")],
                         capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    original, edited = read_workbook(before), read_workbook(after)
    python = json.loads(json.dumps({"original": original.to_dict(), "edited": edited.to_dict(),
                                    "report": audit(original, edited).to_dict()}))
    assert _first_difference(python, json.loads((tmp_path / "js.json").read_text())["edge"]) is None
