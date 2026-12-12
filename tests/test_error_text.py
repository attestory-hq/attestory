"""ERR006 follows the cell's stored type, not the characters it shows.

Cell G2 shows exactly "#REF!" in each workbook below; only the type saved in
the file tells a genuine error from text, in both the Python and browser cores.
"""

import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pytest
import xlsxwriter

from attestory.core import read_workbook
from attestory.core.lint import lint

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "tests" / "js" / "parity_driver.mjs"
MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _write(path: Path, write) -> Path:
    book = xlsxwriter.Workbook(str(path))
    sheet = book.add_worksheet("Model")
    sheet.write_string("A1", "Label")
    write(sheet)
    book.close()
    return path


def literal_text(tmp_path: Path) -> Path:
    """G2 typed in as text: "#REF!" (a shared string)."""
    return _write(tmp_path / "literal_text.xlsx", lambda s: s.write_string("G2", "#REF!"))


def genuine_error(tmp_path: Path) -> Path:
    """G2 is a formula whose saved result is the error #REF!."""
    return _write(tmp_path / "genuine_error.xlsx", lambda s: s.write_formula("G2", "=#REF!", None, "#REF!"))


def formula_text(tmp_path: Path) -> Path:
    """G2 is ="#REF!", a formula whose saved result is the text "#REF!".

    XlsxWriter saves any cached result spelled like an error as t="e", so the
    cell is retyped to t="str", as Excel saves a formula's text result.
    """
    path = _write(tmp_path / "formula_text.xlsx", lambda s: s.write_formula("G2", '="#REF!"', None, "#REF!"))
    with zipfile.ZipFile(path) as package:
        parts = {name: package.read(name) for name in package.namelist()}
    sheet = parts["xl/worksheets/sheet1.xml"].decode()
    sheet, count = re.subn(r'(<c r="G2"[^>]*?) t="e"', r'\1 t="str"', sheet)
    assert count == 1
    parts["xl/worksheets/sheet1.xml"] = sheet.encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in parts.items():
            package.writestr(name, data)
    return path


def _stored(path: Path) -> tuple[str, bool, str]:
    """G2's type attribute, whether it has a formula, and the text it shows,
    read from the XML without Attestory or openpyxl."""
    with zipfile.ZipFile(path) as package:
        sheet = ElementTree.fromstring(package.read("xl/worksheets/sheet1.xml"))
        strings = ElementTree.fromstring(package.read("xl/sharedStrings.xml"))
    cell = next(c for c in sheet.iter(f"{MAIN}c") if c.get("r") == "G2")
    value = cell.find(f"{MAIN}v").text
    kind = cell.get("t", "n")
    shown = "".join(strings[int(value)].itertext()) if kind == "s" else value
    return kind, cell.find(f"{MAIN}f") is not None, shown


FIXTURES = {
    # name: (build, stored type, has formula, G2 value_type, ERR006 findings, default outcome)
    "literal_text": (literal_text, "s", False, "text", [], "PASS"),
    "genuine_error": (genuine_error, "e", True, "error", [("Model!G2", "blocking")], "FAIL"),
    "formula_text": (formula_text, "str", True, "text", [], "PASS"),
}


@pytest.mark.parametrize("name", FIXTURES)
def test_fixture_stores_the_intended_cell_type(tmp_path, name):
    build, kind, has_formula, *_ = FIXTURES[name]
    assert _stored(build(tmp_path)) == (kind, has_formula, "#REF!")


@pytest.mark.parametrize("name", FIXTURES)
def test_err006_follows_the_stored_type(tmp_path, name):
    build, _, _, value_type, err006, outcome = FIXTURES[name]
    snapshot = read_workbook(build(tmp_path).read_bytes())
    assert (snapshot.cells["Model!G2"].value, snapshot.cells["Model!G2"].value_type) == ("#REF!", value_type)

    report = lint(snapshot)
    assert [(f.location, f.severity) for f in report.findings if f.code == "ERR006"] == err006
    assert report.outcome == outcome
    if err006:
        assert report.findings[0].title == "#REF! error"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_browser_checker_follows_the_stored_type(tmp_path):
    from test_js_parity import _first_difference

    cases = [
        {"id": f"{name}#{index}", "edited": str(build(tmp_path)), "lint": option}
        for name, (build, *_) in FIXTURES.items()
        for index, option in enumerate([{}, {"select": ["ALL"]}])
    ]
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"cases": cases}), encoding="utf-8")
    run = subprocess.run(
        ["node", str(DRIVER), str(manifest), str(tmp_path / "js.json")],
        capture_output=True, text=True, check=False,
    )
    assert run.returncode == 0, run.stderr
    javascript = json.loads((tmp_path / "js.json").read_text(encoding="utf-8"))

    for case in cases:
        _, _, _, value_type, err006, outcome = FIXTURES[case["id"].partition("#")[0]]
        result = javascript[case["id"]]
        assert "error" not in result, result
        cell = result["edited"]["cells"]["Model!G2"]
        assert (cell["value"], cell["value_type"]) == ("#REF!", value_type), case["id"]
        report = result["report"]
        found = [(f["location"], f["severity"]) for f in report["findings"] if f["code"] == "ERR006"]
        assert found == err006, case["id"]
        assert report["outcome"] == outcome, case["id"]

        snapshot = read_workbook(case["edited"])
        python = {"edited": snapshot.to_dict(), "report": lint(snapshot, case["lint"].get("select")).to_dict()}
        assert not _first_difference(python, result), f"{case['id']}: {_first_difference(python, result)}"
