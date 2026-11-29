"""LibreOffice recalculation must really recalculate (#66)."""

import shutil
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest

from attestory.engine import commit_file, init_workspace
from attestory.parsers.excel import recalculate_xlsx_with_metadata

NAMESPACE = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
requires_libreoffice = pytest.mark.skipif(
    shutil.which("soffice") is None, reason="LibreOffice (soffice) is not installed"
)


def _forecast(path: Path, b2: int = 200000) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = b2
    sheet["B3"] = 212000
    sheet["B4"] = "=SUM(B2:B3)"
    sheet["B5"] = "=B4*2"
    workbook.save(path)


def _set_cached_value(path: Path, cell_id: str, value: str, *, error: bool = False):
    temporary = path.with_suffix(".tmp.xlsx")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(
        temporary, "w", zipfile.ZIP_DEFLATED
    ) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                root = ET.fromstring(contents)
                cell = root.find(f".//{NAMESPACE}c[@r='{cell_id}']")
                cached = cell.find(f"{NAMESPACE}v")
                if cached is None:
                    cached = ET.SubElement(cell, f"{NAMESPACE}v")
                cached.text = value
                if error:
                    cell.set("t", "e")
                contents = ET.tostring(root, encoding="utf-8")
            target.writestr(item, contents)
    temporary.replace(path)


def test_profile_forces_recalculation_on_load(monkeypatch, tmp_path: Path):
    workbook = tmp_path / "Model.xlsx"
    _forecast(workbook)
    monkeypatch.setattr("attestory.parsers.excel.shutil.which", lambda _: "soffice")
    seen = {}

    def fake_soffice(command, **_kwargs):
        if "--version" in command:
            return SimpleNamespace(returncode=0, stdout="LibreOffice 24.2", stderr="")
        profile = Path(
            command[1].removeprefix("-env:UserInstallation=file://")
        )
        seen["xcu"] = (profile / "user" / "registrymodifications.xcu").read_text(
            encoding="utf-8"
        )
        return SimpleNamespace(returncode=1, stdout="", stderr="stop")

    monkeypatch.setattr("attestory.parsers.excel.subprocess.run", fake_soffice)
    recalculate_xlsx_with_metadata(workbook)
    ET.fromstring(seen["xcu"])
    assert '<prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value>' in seen[
        "xcu"
    ]


@requires_libreoffice
def test_stale_cached_values_are_recalculated(tmp_path: Path):
    workbook = tmp_path / "Model.xlsx"
    _forecast(workbook)
    _set_cached_value(workbook, "B4", "999")
    _set_cached_value(workbook, "B5", "1998")

    result = recalculate_xlsx_with_metadata(workbook)
    assert result["status"] == "success"
    by_location = {item["location"]: item for item in result["changed_cached_values"]}
    assert by_location["Revenue!B4"]["warning"] == "stale"
    assert by_location["Revenue!B4"]["recalculated_value"] == 412000
    assert by_location["Revenue!B5"]["recalculated_value"] == 824000
    Path(result["audit_path"]).unlink()


@requires_libreoffice
def test_recalculated_openpyxl_workbooks_can_pass(tmp_path: Path):
    init_workspace(tmp_path)
    (tmp_path / ".attestory" / "rules.yaml").write_text(
        "assertions:\n  - location: Revenue!B4\n    equals: 412000\n",
        encoding="utf-8",
    )
    workbook = tmp_path / "Model.xlsx"
    _forecast(workbook)
    first = commit_file(tmp_path, workbook, recalculate=True)["record"]
    assert not any(
        item["rule"] == "formula_cache" for item in first["incomplete_findings"]
    )

    _forecast(workbook, b2=200000)
    second = commit_file(tmp_path, workbook, recalculate=True)["record"]
    assert second["audit_status"] == "PASS", second["incomplete_findings"]


def test_functions_the_engine_cannot_evaluate_are_incomplete_not_errors(
    monkeypatch, tmp_path: Path
):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    sheet["B2"] = 1
    sheet["B4"] = "=_xlfn.XLOOKUP(1,B2:B2,B2:B2)"
    book.save(workbook)
    _set_cached_value(workbook, "B4", "1")
    (tmp_path / ".attestory" / "rules.yaml").write_text(
        "assertions:\n  - location: Revenue!B4\n    equals: 1\n", encoding="utf-8"
    )
    monkeypatch.setattr("attestory.parsers.excel.shutil.which", lambda _: "soffice")

    def fake_soffice(command, **_kwargs):
        if "--version" in command:
            return SimpleNamespace(returncode=0, stdout="LibreOffice 24.2", stderr="")
        source = Path(command[-1])
        output = Path(command[command.index("--outdir") + 1]) / source.name
        shutil.copy2(source, output)
        _set_cached_value(output, "B4", "#NAME?", error=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("attestory.parsers.excel.subprocess.run", fake_soffice)
    record = commit_file(tmp_path, workbook, recalculate=True)["record"]

    assert record["stats"]["errors"] == []
    assert record["rule_violations"] == []
    assert record["audit_status"] == "INCOMPLETE"
    assert {
        (item["rule"], item["location"]) for item in record["incomplete_findings"]
    } >= {("recalculation", "Revenue!B4"), ("numeric_assertion", "Revenue!B4")}
    assert record["recalculation"]["unsupported_formulas"][0]["location"] == (
        "Revenue!B4"
    )
