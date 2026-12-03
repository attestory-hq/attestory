"""Reports separate cells edited directly from values that changed as a result (#124)."""

import io
import re
import zipfile

import openpyxl

from attestory.core import audit_files

INPUTS = {"B1": 2, "B2": 100}
FORMULAS = {
    "C1": "=B2*B1",
    "C2": "=C1+B2",
    "C3": "=C2+C1",
    "C4": "=SUM(C1:C3)",
    "D1": "=B1*10",
}


def _results(b1: int, b2: int) -> dict:
    c1 = b2 * b1
    c2 = c1 + b2
    c3 = c2 + c1
    return {"C1": c1, "C2": c2, "C3": c3, "C4": c1 + c2 + c3, "D1": b1 * 10}


def model(*, b2: int = 100, formulas: dict | None = None, extra: dict | None = None) -> bytes:
    """A small chained model saved with its calculated results, as Excel saves it."""
    formulas = {**FORMULAS, **(formulas or {})}
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Model"
    sheet["B1"] = INPUTS["B1"]
    sheet["B2"] = b2
    for ref, formula in formulas.items():
        sheet[ref] = formula
    for ref, value in (extra or {}).items():
        sheet[ref] = value
    buffer = io.BytesIO()
    book.save(buffer)
    results = _results(INPUTS["B1"], b2)

    source = zipfile.ZipFile(io.BytesIO(buffer.getvalue()))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                text = contents.decode("utf-8")
                for ref, value in results.items():
                    if formulas.get(ref) != FORMULAS[ref]:
                        continue
                    text = re.sub(
                        rf'<c r="{ref}"([^>]*)>(<f>.*?</f>)(<v>.*?</v>|<v\s*/>)?</c>',
                        rf'<c r="{ref}"\1>\2<v>{value}</v></c>',
                        text,
                    )
                contents = text.encode("utf-8")
            target.writestr(item, contents)
    return output.getvalue()


def test_one_input_change_is_one_direct_edit_with_knock_on_changes():
    report = audit_files(model(), model(b2=110))
    assert report.outcome == "PASS"
    assert report.direct_edits == ["Model!B2"]
    assert report.knock_on_changes == ["Model!C1", "Model!C2", "Model!C3", "Model!C4"]
    assert report.edit_summary == "1 cell edited directly; 4 values changed as a result."


def test_formula_edits_and_added_cells_are_direct():
    edited = model(formulas={"D1": "=B1*20"}, extra={"E5": "note"})
    report = audit_files(model(), edited)
    assert report.direct_edits == ["Model!D1", "Model!E5"]
    assert report.knock_on_changes == []
    assert report.edit_summary == "2 cells edited directly."


def test_removed_cells_are_direct_edits():
    report = audit_files(model(extra={"E5": "note"}), model())
    assert report.direct_edits == ["Model!E5"]


def test_unchanged_workbook():
    report = audit_files(model(), model())
    assert report.direct_edits == []
    assert report.knock_on_changes == []
    assert report.edit_summary == "No cell contents changed."


def test_no_original_has_no_edit_lists():
    report = audit_files(None, model())
    assert report.direct_edits == []
    assert report.knock_on_changes == []
    assert report.edit_summary == ""


def test_json_keeps_both_lists():
    data = audit_files(model(), model(b2=110)).to_dict()
    assert data["direct_edits"] == ["Model!B2"]
    assert len(data["knock_on_changes"]) == 4
    assert data["edit_summary"].startswith("1 cell edited directly")
