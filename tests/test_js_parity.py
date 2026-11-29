"""The browser's JavaScript core must read and audit workbooks exactly like
attestory.core. Every case compares the full snapshots and the full report,
including the plain-language wording."""

import datetime as dt
import io
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import openpyxl
import pytest
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Font
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.worksheet.table import Table

from attestory.core import audit, read_workbook

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "tests" / "js" / "parity_driver.mjs"
pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="node is not installed"
)


# ------------------------------------------------------------------ helpers


def _save(book) -> bytes:
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _edit_xml(data: bytes, part: str, change) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(data))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == part:
                contents = change(contents.decode("utf-8")).encode("utf-8")
            target.writestr(item, contents)
    return output.getvalue()


def _cache(data: bytes, values: dict, sheet: int = 1) -> bytes:
    def change(text):
        for ref, value in values.items():
            kind = ""
            if isinstance(value, str):
                kind = ' t="e"' if value.startswith("#") else ' t="str"'
                try:
                    float(value)
                    kind = ""
                except ValueError:
                    pass
            pattern = re.compile(
                rf'<c r="{ref}"([^>]*)>(<f[^>]*>.*?</f>|<f[^>]*/>)(<v>.*?</v>|<v\s*/>)?</c>'
            )
            text, count = pattern.subn(
                lambda m, r=ref, v=value, k=kind: (
                    f'<c r="{r}"{m.group(1)}{k}>{m.group(2)}<v>{v}</v></c>'
                ),
                text,
            )
            assert count == 1, ref
        return text

    return _edit_xml(data, f"xl/worksheets/sheet{sheet}.xml", change)


def _forecast(total="=SUM(B2:B3)", *, b2=200000, cached=True, title="Revenue") -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = title
    sheet["A1"] = "Segment"
    sheet["B2"] = b2
    sheet["B3"] = 212000
    sheet["B4"] = total
    data = _save(book)
    if cached and isinstance(total, str) and total.startswith("="):
        data = _cache(data, {"B4": 412000})
    return data


def _shared_formulas() -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "S"
    for row in range(1, 5):
        sheet[f"A{row}"] = row
    sheet["B1"] = "=A1*2+$A$1"
    sheet["C1"] = "=SUM(A$1:A1)"

    def change(text):
        text = re.sub(
            r'<c r="B1"><f>(.*?)</f>(<v>.*?</v>|<v\s*/>)?</c>',
            r'<c r="B1"><f t="shared" ref="B1:B4" si="0">\1</f><v>3</v></c>',
            text,
        )
        text = re.sub(
            r'<c r="C1"><f>(.*?)</f>(<v>.*?</v>|<v\s*/>)?</c>',
            r'<c r="C1"><f t="shared" ref="C1:C4" si="1">\1</f><v>1</v></c>',
            text,
        )
        for row in range(2, 5):
            text = re.sub(
                rf'(<c r="A{row}"[^>]*><v>{row}</v></c>)',
                rf'\1<c r="B{row}"><f t="shared" si="0"/><v>{2 * row + 1}</v></c>'
                rf'<c r="C{row}"><f t="shared" si="1"/></c>',
                text,
            )
        return text

    return _edit_xml(_save(book), "xl/worksheets/sheet1.xml", change)


def _everything() -> bytes:
    """Many cell kinds, names and parts in one workbook."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Bob's Plan"
    sheet["A1"] = "Text with spaces  "
    sheet["A2"] = True
    sheet["A3"] = 1.5
    sheet["A4"] = -0.25
    sheet["A5"] = dt.datetime(2026, 3, 1, 14, 30, 15)  # noqa: DTZ001 - Excel dates have no time zone
    sheet["A6"] = dt.date(2025, 12, 31)
    sheet["A7"] = dt.time(9, 15)
    sheet["A8"] = "#N/A"
    sheet["A9"] = 123456789012
    sheet["A10"] = 'He said "hi" & <left>'
    sheet["A11"].value = "styled"
    sheet["A11"].font = Font(bold=True)
    sheet["A12"] = 1e-7
    sheet["B1"] = '=IF(A3>1,"yes","no")'
    sheet["B2"] = "=sum( A3 , A4 )"
    sheet["B3"] = "=A1:A3 A2:A4"
    sheet["B4"] = "='Bob''s Plan'!A3*2"
    sheet["B5"] = "=[1]Inputs!$B$2+1"
    sheet["B6"] = '=CONCATENATE("a b", "C")'
    sheet["B7"] = "=1.5E+3*A3"
    sheet["B8"] = "=SUM(T1[Amt])"
    sheet["D1"], sheet["E1"] = "Item", "Amt"
    sheet["D2"], sheet["E2"] = "a", 1
    sheet["D3"], sheet["E3"] = "b", 2
    sheet.add_table(Table(displayName="T1", ref="D1:E3"))
    sheet["G1"] = ArrayFormula("G1:G2", "=E2:E3*2")
    sheet.defined_names["Local"] = DefinedName("Local", attr_text="'Bob''s Plan'!$A$3")
    sheet.print_area = "A1:B8"
    second = book.create_sheet("Inputs")
    second["B2"] = 7
    second.defined_names["Local"] = DefinedName("Local", attr_text="Inputs!$B$2")
    book.defined_names["Rate"] = DefinedName("Rate", attr_text="Inputs!$B$2")
    book.defined_names["Block"] = DefinedName("Block", attr_text="Inputs!$A$1:$B$2")
    book.defined_names["Ext"] = DefinedName("Ext", attr_text="[1]Inputs!$B$2")
    book.defined_names["Const"] = DefinedName("Const", attr_text="0.21")
    book.defined_names["Cols"] = DefinedName("Cols", attr_text="Inputs!$A:$A")
    chart = BarChart()
    chart.add_data(Reference(second, min_col=2, min_row=1, max_row=2))
    book.create_chartsheet("Chart").add_chart(chart)
    data = _save(book)
    return _cache(
        data,
        {"B1": "yes", "B2": "1.25", "B4": "3", "B5": "8", "B6": "a bC", "B7": "2250"},
    )


def _wrong_dimension(data: bytes) -> bytes:
    return _edit_xml(
        data,
        "xl/worksheets/sheet1.xml",
        lambda text: re.sub(r'<dimension ref="[^"]*"/>', '<dimension ref="A1"/>', text),
    )


def _inline_and_rich_strings() -> bytes:
    book = openpyxl.Workbook()
    book.active.title = "S"
    book.active["A1"] = "plain"
    book.active["A2"] = 5

    def change(text):
        return text.replace(
            '<c r="A2" t="n"><v>5</v></c>',
            '<c r="A2" t="inlineStr"><is><t>inline</t></is></c>'
            '<c r="B2" t="inlineStr"><is><r><t>ri</t></r><r><t>ch</t></r></is></c>'
            '<c r="C2" t="str"><f>"x"&amp;"y"</f><v>xy</v></c>'
            '<c r="D2" t="b"><v>0</v></c>'
            '<c r="E2" t="e"><f>1/0</f><v>#DIV/0!</v></c>',
        )

    return _edit_xml(_save(book), "xl/worksheets/sheet1.xml", change)


def _libreoffice_saved(tmp_path: Path) -> bytes | None:
    soffice = shutil.which("soffice")
    if soffice is None:
        return None
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Model"
    for row in range(2, 8):
        sheet[f"A{row}"] = f"Line {row}"
        sheet[f"B{row}"] = row * 1000
        sheet[f"C{row}"] = f"=B{row}*1.1"
    sheet["B9"] = "=SUM(B2:B7)"
    sheet["C9"] = "=SUM(C2:C7)"
    sheet["D2"] = dt.date(2026, 1, 15)
    source = tmp_path / "lo_source.xlsx"
    book.save(source)
    out = tmp_path / "lo_out"
    profile = tmp_path / "lo_profile"
    subprocess.run(
        [
            soffice,
            f"-env:UserInstallation={profile.as_uri()}",
            "--headless",
            "--convert-to",
            "xlsx",
            "--outdir",
            str(out),
            str(source),
        ],
        capture_output=True,
        timeout=180,
        check=False,
    )
    result = out / "lo_source.xlsx"
    return result.read_bytes() if result.is_file() else None


# ------------------------------------------------------------------ cases


def _cases(tmp_path: Path) -> list[dict]:
    forecast = _forecast()
    everything = _everything()
    rules_rich = {
        "must_be_formula": [
            "Revenue!B4",
            "'revenue'!$b$4",
            "Revenue!B9",
            "NoSuchName",
            {"location": "Revenue!B4", "file": "Other.xlsx"},
            {"location": None},
            7,
        ],
        "assertions": [
            {"location": "Revenue!B4", "min_value": 1, "max_value": 400000},
            {"location": "Revenue!B2", "equals": 200000},
            {"location": "Revenue!B2", "equals": 199999, "tolerance": 2},
            {
                "location": "Revenue!A1",
                "min_value": 0,
                "description": "Header is numeric",
            },
            {"location": "Revenue!Z9", "min_value": 0},
            "not a mapping",
        ],
        "cross_file_checks": [{"file_a": "a.csv", "file_b": "b.xlsx"}],
    }
    rules_names = {
        "must_be_formula": [
            "'Bob''s Plan'!B1",
            "Local",
            "'Bob''s Plan'!Local",
            "Block",
            "Ext",
            "Const",
        ],
        "assertions": [
            {"location": "rate", "equals": 7},
            {"location": "Inputs!Local", "min_value": 10},
            {"location": "'Bob''s Plan'!B5", "min_value": 0},
            {"location": "'Bob''s Plan'!A3", "max_value": 1.25},
        ],
    }
    cases = [
        ("hardcode", forecast, _forecast(412000), None),
        ("clean_value_edit", forecast, _forecast(b2=250000), None),
        ("formula_change", forecast, _forecast("=B2+B3"), None),
        ("cleared", forecast, _forecast(None), None),
        ("uncalculated", forecast, _forecast(cached=False), None),
        ("no_original", None, forecast, None),
        ("new_error", forecast, _cache(_forecast(cached=False), {"B4": "#REF!"}), None),
        (
            "existing_error",
            _cache(_forecast(cached=False), {"B4": "#N/A"}),
            _cache(_forecast(cached=False), {"B4": "#N/A"}),
            None,
        ),
        ("number_to_text", forecast, _forecast(b2="200000"), None),
        ("rules", forecast, _forecast(412000), rules_rich),
        (
            "rules_pass",
            forecast,
            forecast,
            {
                "must_be_formula": ["Revenue!B4"],
                "assertions": [{"location": "Revenue!B4", "equals": 412000}],
            },
        ),
        ("shared_formulas", _shared_formulas(), _shared_formulas(), None),
        ("everything_self", everything, everything, rules_names),
        ("everything_vs_forecast", forecast, everything, rules_names),
        (
            "wrong_dimension",
            _wrong_dimension(forecast),
            _wrong_dimension(_forecast(412000)),
            None,
        ),
        (
            "strings_and_types",
            _inline_and_rich_strings(),
            _inline_and_rich_strings(),
            None,
        ),
        (
            "quoted_sheet",
            _forecast(title="Q4 Plan"),
            _forecast(412000, title="Q4 Plan"),
            {"must_be_formula": ["'Q4 Plan'!B4"]},
        ),
    ]
    saved = _libreoffice_saved(tmp_path)
    if saved is not None:
        book = openpyxl.load_workbook(io.BytesIO(saved))
        book["Model"]["C9"] = 26950
        book["Model"]["B2"] = 2500
        cases.append(
            (
                "libreoffice_then_script",
                saved,
                _save(book),
                {"must_be_formula": ["Model!C9"]},
            )
        )
        cases.append(("libreoffice_self", saved, saved, None))

    manifest = []
    for case_id, original, edited, rules in cases:
        entry = {"id": case_id, "rules": rules, "artifact": "reports/Q4.xlsx"}
        if original is not None:
            entry["original"] = str(tmp_path / f"{case_id}_original.xlsx")
            Path(entry["original"]).write_bytes(original)
        entry["edited"] = str(tmp_path / f"{case_id}_edited.xlsx")
        Path(entry["edited"]).write_bytes(edited)
        manifest.append(entry)
    return manifest


def _python(case: dict) -> dict:
    original = read_workbook(case["original"]) if case.get("original") else None
    edited = read_workbook(case["edited"])
    report = audit(original, edited, case["rules"], artifact=case["artifact"])
    return {
        "original": original.to_dict() if original else None,
        "edited": edited.to_dict(),
        "report": report.to_dict(),
    }


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("parity")
    cases = _cases(tmp_path)
    (tmp_path / "manifest.json").write_text(
        json.dumps({"cases": cases}), encoding="utf-8"
    )
    run = subprocess.run(
        [
            "node",
            str(DRIVER),
            str(tmp_path / "manifest.json"),
            str(tmp_path / "js.json"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    javascript = json.loads((tmp_path / "js.json").read_text(encoding="utf-8"))
    return [(case, _python(case), javascript[case["id"]]) for case in cases]


def _first_difference(expected, actual, path="") -> str | None:
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in sorted(set(expected) | set(actual)):
            if key not in actual or key not in expected:
                return (
                    f"{path}/{key}: python={expected.get(key)!r} js={actual.get(key)!r}"
                )
            found = _first_difference(expected[key], actual[key], f"{path}/{key}")
            if found:
                return found
        return None
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            return f"{path}: python has {len(expected)} items, js has {len(actual)}"
        for index, (left, right) in enumerate(zip(expected, actual, strict=True)):
            found = _first_difference(left, right, f"{path}[{index}]")
            if found:
                return found
        return None
    if expected != actual or type(expected) is bool and type(actual) is not bool:
        return f"{path}: python={expected!r} js={actual!r}"
    return None


def test_corpus_covers_the_interesting_outcomes(results):
    outcomes = {python["report"]["outcome"] for _, python, _ in results}
    assert outcomes == {"PASS", "FAIL", "INCOMPLETE"}
    assert len(results) >= 17


def test_javascript_matches_python(results):
    differences = []
    for case, python, javascript in results:
        if "error" in javascript:
            differences.append(
                f"{case['id']}: JavaScript failed: {javascript['error']}"
            )
            continue
        found = _first_difference(python, javascript)
        if found:
            differences.append(f"{case['id']}: {found}")
    assert not differences, "\n".join(differences)


def test_unreadable_files_fail_in_both(tmp_path: Path):
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"not a workbook")
    manifest = tmp_path / "m.json"
    manifest.write_text(
        json.dumps({"cases": [{"id": "bad", "edited": str(bad), "rules": None}]})
    )
    subprocess.run(
        ["node", str(DRIVER), str(manifest), str(tmp_path / "o.json")], check=True
    )
    result = json.loads((tmp_path / "o.json").read_text())["bad"]
    assert result["error"].startswith(
        "WorkbookReadError: Not a readable .xlsx workbook"
    )
