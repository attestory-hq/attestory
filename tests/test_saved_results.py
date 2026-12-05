"""A formula whose saved result is empty text (=IF(A1="","",...)) has a
result: Excel saves it as <c t="str"><f>..</f><v></v></c>. Only a formula
saved without one (as openpyxl writes them) has none. Both cores agree."""

import io
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import openpyxl
import pytest

from attestory.core import audit, read_workbook
from attestory.core.lint import lint

DRIVER = Path(__file__).resolve().parent / "js" / "parity_driver.mjs"


def _workbook() -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "S"
    sheet["A1"] = '=IF(B1="","","x")'  # saved below as empty text, as Excel does
    sheet["A2"] = "=B1*2"  # left without a result, as openpyxl saves it
    buffer = io.BytesIO()
    book.save(buffer)
    source = zipfile.ZipFile(io.BytesIO(buffer.getvalue()))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as package:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                data = re.sub(
                    rb'<c r="A1"[^>]*><f>(.*?)</f>(?:<v\s*/>|<v>[^<]*</v>)?</c>',
                    rb'<c r="A1" t="str"><f>\1</f><v></v></c>',
                    data,
                )
            package.writestr(item, data)
    return output.getvalue()


def test_an_empty_text_result_is_a_saved_result():
    snapshot = read_workbook(_workbook())
    assert (snapshot.cells["S!A1"].value, snapshot.cells["S!A1"].value_type) == ("", "text")
    assert not snapshot.cells["S!A1"].uncalculated
    assert snapshot.cells["S!A2"].uncalculated
    [finding] = lint(snapshot, select=["CALC001"]).findings
    assert finding.locations == ["S!A2"]
    assert audit(snapshot, snapshot).outcome == "PASS"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_both_cores_read_it_the_same(tmp_path):
    from test_js_parity import _first_difference

    path = tmp_path / "saved.xlsx"
    path.write_bytes(_workbook())
    case = {"id": "saved", "original": str(path), "edited": str(path), "rules": None, "artifact": None}
    (tmp_path / "manifest.json").write_text(json.dumps({"cases": [case]}), encoding="utf-8")
    run = subprocess.run(["node", str(DRIVER), str(tmp_path / "manifest.json"), str(tmp_path / "js.json")],
                         capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    javascript = json.loads((tmp_path / "js.json").read_text())["saved"]
    snapshot = read_workbook(path)
    python = json.loads(json.dumps({"original": snapshot.to_dict(), "edited": snapshot.to_dict(),
                                    "report": audit(snapshot, snapshot).to_dict()}))
    assert _first_difference(python, javascript) is None
