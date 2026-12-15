"""The public Python API: lint_workbook and compare_workbooks, the two commands
as functions, returning the reports `--json` prints (docs/JSON.md)."""

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

import openpyxl
import pytest
from edit_check import findings, problems
from test_corpus import CASES, build
from typer.testing import CliRunner

import attestory
from attestory import WorkbookReadError, compare_workbooks, lint_workbook
from attestory.cli import app
from attestory.core import audit, read_workbook

runner = CliRunner()


def _write_workbook(path: Path, hardcode_total: bool = False) -> Path:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = 250
    sheet["B3"] = 162
    sheet["B4"] = 412 if hardcode_total else "=SUM(B2:B3)"
    workbook.save(path)
    return path


def _bytes(cells: dict, title: str = "Revenue") -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = title
    for ref, value in cells.items():
        sheet[ref] = value
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _misaligned(path: Path) -> Path:
    """A workbook with an ERR001 problem (ranges a row apart) and a review item."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Model"
    for row, (region, amount) in enumerate(
        [("North", 1), ("South", 2), ("North", 3), ("East", 4), ("North", 5)], start=2
    ):
        sheet[f"A{row}"], sheet[f"B{row}"] = region, amount
    sheet["D2"] = '=SUMIFS(B3:B6,A2:A5,"North")'
    book.save(path)
    return path


# ------------------------------------------------------------------ the API


def test_public_names():
    assert attestory.__all__ == [
        "WorkbookReadError",
        "__version__",
        "compare_workbooks",
        "lint_workbook",
        "notify_app",
    ]
    for name in attestory.__all__:
        assert getattr(attestory, name) is not None
    assert issubclass(attestory.WorkbookReadError, ValueError)
    for removed in (
        "verify_excel_edit", "audit_excel_edit", "edit_and_verify_excel", "prepare_excel_edit",
        "ExcelEditResult", "PreparedExcelEdit", "snapshot", "verify", "AuditResult",
    ):
        assert not hasattr(attestory, removed), removed
    assert "receipt" not in " ".join(dir(attestory)).lower()


# ------------------------------------------------------------------ lint_workbook


def test_lint_workbook_from_a_path_and_from_bytes(tmp_path: Path):
    path = _misaligned(tmp_path / "Sales.xlsx")

    from_path = lint_workbook(path)
    from_bytes = lint_workbook(path.read_bytes())

    assert from_path["format_version"] == 1
    assert from_path["file"] == str(path) and from_bytes["file"] is None
    assert from_path["outcome"] == from_bytes["outcome"] == "FAIL"
    assert from_path["findings"] == from_bytes["findings"]
    assert from_path["candidate_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert from_path["baseline_sha256"] is None
    [problem] = [f for f in from_path["findings"] if f["severity"] == "blocking"]
    assert (problem["code"], problem["location"]) == ("ERR001", "Model!D2")


@pytest.mark.parametrize("select", ["ERR001", ["ERR001"], "err", ("ERR",), " ERR001 , STR "])
def test_lint_workbook_select_takes_text_or_a_list(tmp_path: Path, select):
    report = lint_workbook(_misaligned(tmp_path / "Sales.xlsx"), select=select)
    assert {check["id"] for check in report["checks"]} <= {
        code for code in ("ERR001", "ERR002", "ERR003", "ERR004", "ERR005", "ERR006", "ERR007", "ERR008", "ERR009",
                          "STR001", "STR002", "STR003", "STR004")
    }
    assert "ERR001" in {check["id"] for check in report["checks"]}
    assert report["outcome"] == "FAIL"


@pytest.mark.parametrize("ignore", ["ERR001", ["ERR001"], "ERR"])
def test_lint_workbook_ignore(tmp_path: Path, ignore):
    report = lint_workbook(_misaligned(tmp_path / "Sales.xlsx"), ignore=ignore)
    assert "ERR001" not in {check["id"] for check in report["checks"]}
    assert report["outcome"] == "PASS"


def test_lint_workbook_runs_every_rule_with_all(tmp_path: Path):
    path = _misaligned(tmp_path / "Sales.xlsx")
    default = {check["id"] for check in lint_workbook(path)["checks"]}
    every = {check["id"] for check in lint_workbook(path, select="ALL")["checks"]}
    assert default < every
    assert {"ERR003", "PERF001", "PERF002", "COMP001"} <= every - default


def test_lint_workbook_reads_no_settings_file(tmp_path: Path, monkeypatch):
    (tmp_path / ".attestory.toml").write_text('[lint]\nignore = ["ERR001"]\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    path = _misaligned(tmp_path / "Sales.xlsx")
    assert lint_workbook(path)["outcome"] == "FAIL"  # the API ignores the file
    result = runner.invoke(app, ["lint", str(path)])
    assert result.exit_code == 0  # the command reads it


def test_lint_workbook_html_report(tmp_path: Path):
    path = _misaligned(tmp_path / "Sales.xlsx")
    target = tmp_path / "reports" / "lint.html"

    report = lint_workbook(path, html_report=target)

    assert report["html_report"] == str(target)
    html = target.read_text(encoding="utf-8")
    assert "<h1>Workbook check report</h1>" in html
    assert "Sales.xlsx" in html and "ERR001" in html
    assert "nothing (checked on its own)" in html
    # Without html_report, nothing is written.
    before = sorted(tmp_path.rglob("*"))
    assert "html_report" not in lint_workbook(path)
    assert sorted(tmp_path.rglob("*")) == before


def test_lint_workbook_matches_the_cli_json(tmp_path: Path):
    path = _misaligned(tmp_path / "Sales.xlsx")
    for options in ([], ["--select", "ALL"], ["--ignore", "ERR001,STR"]):
        result = runner.invoke(app, ["lint", str(path), "--json", *options])
        cli = json.loads(result.stdout)
        keyword = {"--select": "select", "--ignore": "ignore"}
        kwargs = {keyword[options[0]]: options[1]} if options else {}
        api = lint_workbook(path, **kwargs)
        assert api == {"format_version": cli["format_version"], **cli["results"][0]}


# ------------------------------------------------------------------ compare_workbooks


def test_compare_workbooks_accepts_paths_and_bytes(tmp_path: Path):
    before = _write_workbook(tmp_path / "before.xlsx")
    after = _write_workbook(tmp_path / "after.xlsx", hardcode_total=True)

    from_paths = compare_workbooks(before, after)
    from_bytes = compare_workbooks(before.read_bytes(), after.read_bytes())

    assert from_paths["outcome"] == from_bytes["outcome"] == "FAIL"
    assert from_paths["passed"] is False
    assert from_paths["format_version"] == 1
    assert (from_paths["before"], from_paths["after"], from_paths["file"]) == (
        str(before), str(after), "after.xlsx"
    )
    assert (from_bytes["before"], from_bytes["after"], from_bytes["file"]) == (None, None, None)
    assert from_paths["baseline_sha256"] == hashlib.sha256(before.read_bytes()).hexdigest()
    assert from_paths["candidate_sha256"] == hashlib.sha256(after.read_bytes()).hexdigest()
    assert from_paths["findings"] == from_bytes["findings"]
    assert [f["kind"] for f in from_paths["findings"] if f["severity"] == "blocking"] == [
        "formula_replaced"
    ]
    assert compare_workbooks(before, before)["outcome"] == "PASS"


def test_compare_workbooks_writes_nothing_and_leaves_the_inputs_alone(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    before = _write_workbook(tmp_path / "before.xlsx")
    after = _write_workbook(tmp_path / "after.xlsx", hardcode_total=True)
    original, edited = before.read_bytes(), after.read_bytes()
    contents = sorted(tmp_path.iterdir())

    compare_workbooks(before, after, rules={"must_be_formula": ["Revenue!B4"]})
    compare_workbooks(original, edited)

    assert sorted(tmp_path.iterdir()) == contents
    assert before.read_bytes() == original and after.read_bytes() == edited


def test_compare_workbooks_html_report(tmp_path: Path):
    before = _write_workbook(tmp_path / "before.xlsx")
    after = _write_workbook(tmp_path / "after.xlsx", hardcode_total=True)
    target = tmp_path / "out" / "report.html"

    report = compare_workbooks(before, after, html_report=target)

    assert report["html_report"] == str(target)
    html = target.read_text(encoding="utf-8")
    assert "<h1>Workbook check report</h1>" in html
    assert "Formula replaced by a typed value" in html
    assert "Compared with before.xlsx" in html
    assert report["candidate_sha256"] in html
    # From bytes, filename names the file in the report.
    from_bytes = compare_workbooks(
        before.read_bytes(), after.read_bytes(), filename="Q4.xlsx", html_report=tmp_path / "b.html"
    )
    page = (tmp_path / "b.html").read_text(encoding="utf-8")
    assert "Q4.xlsx" in page and from_bytes["file"] == "Q4.xlsx"


def test_compare_workbooks_matches_the_core(tmp_path: Path):
    before = _write_workbook(tmp_path / "before.xlsx")
    after = _write_workbook(tmp_path / "after.xlsx", hardcode_total=True)
    expected = audit(read_workbook(before), read_workbook(after), artifact="after.xlsx")
    report = compare_workbooks(before, after)
    assert {key: report[key] for key in expected.to_dict()} == expected.to_dict()


def test_compare_workbooks_matches_the_cli_json(tmp_path: Path):
    before = _write_workbook(tmp_path / "before.xlsx")
    after = _write_workbook(tmp_path / "after.xlsx", hardcode_total=True)
    rules = tmp_path / "rules.yaml"
    rules.write_text("must_be_formula: [Revenue!B4]\n", encoding="utf-8")
    for options, kwargs in (([], {}), (["--rules", str(rules)], {"rules": rules})):
        result = runner.invoke(app, ["compare", str(before), str(after), "--json", *options])
        assert json.loads(result.stdout) == compare_workbooks(before, after, **kwargs)


# ------------------------------------------------------------------ errors


@pytest.mark.parametrize(
    ("source", "message", "error"),
    [
        ("missing.xlsx", "file not found", FileNotFoundError),
        ("notes.csv", "isn't an Excel workbook", WorkbookReadError),
        ("folder.xlsx", "isn't a file", WorkbookReadError),
        ("broken.xlsx", "couldn't read the workbook", WorkbookReadError),
        (b"", "workbook is empty", WorkbookReadError),
        (b"not a zip file", "couldn't read the workbook", WorkbookReadError),
    ],
)
def test_bad_workbooks_raise_clear_errors(tmp_path: Path, source, message, error):
    good = _write_workbook(tmp_path / "good.xlsx")
    (tmp_path / "notes.csv").write_text("a,b\n", encoding="utf-8")
    (tmp_path / "broken.xlsx").write_bytes(b"not a zip file")
    (tmp_path / "folder.xlsx").mkdir()
    source = tmp_path / source if isinstance(source, str) else source
    with pytest.raises(error, match=message):
        compare_workbooks(source, good)
    with pytest.raises(error, match=message):
        compare_workbooks(good, source)
    with pytest.raises(error, match=message):
        lint_workbook(source)


def test_bad_options_raise_value_error(tmp_path: Path):
    good = _write_workbook(tmp_path / "good.xlsx")
    with pytest.raises(ValueError, match="No rule matches 'NOPE'"):
        lint_workbook(good, select="NOPE")
    with pytest.raises(ValueError, match="No rule matches"):
        lint_workbook(good, ignore=["ERR001", "XYZ"])
    with pytest.raises(ValueError, match="Unknown key in the rules"):
        compare_workbooks(good, good, rules={"must_be_formulas": ["Revenue!B4"]})
    with pytest.raises(ValueError, match="no requests list"):
        compare_workbooks(good, good, change_list={"version": 1})
    with pytest.raises(FileNotFoundError, match="rules file not found"):
        compare_workbooks(good, good, rules=tmp_path / "none.yaml")
    # Bad options fail before anything is read or written.
    with pytest.raises(ValueError):
        lint_workbook(tmp_path / "missing.xlsx", select="NOPE")


def test_a_report_that_cant_be_written_raises_os_error(tmp_path: Path):
    good = _write_workbook(tmp_path / "good.xlsx")
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    with pytest.raises(OSError, match="couldn't write the HTML report"):
        lint_workbook(good, html_report=blocker / "r.html")
    with pytest.raises(OSError, match="couldn't write the HTML report"):
        compare_workbooks(good, good, html_report=blocker / "r.html")


# ------------------------------------------------------------------ scenarios


BASE = {"A2": "North", "B2": 200000, "A3": "South", "B3": 212000, "A4": "Total", "B4": "=SUM(B2:B3)"}


def test_the_supplied_original_is_the_reference_even_with_findings():
    def workbook_bytes(total: object) -> bytes:
        return _bytes({"B2": 250000, "B3": 162000, "B4": total, "C1": "#REF!"})

    report = compare_workbooks(
        workbook_bytes("=SUM(B2:B3)"), workbook_bytes(412000), filename="forecast.xlsx"
    )
    assert report["outcome"] == "FAIL"
    assert findings(report, "formula_replaced")
    assert not findings(report, "no_baseline")


def test_formula_replaced_and_number_as_text_findings():
    report = compare_workbooks(_bytes(BASE), _bytes({**BASE, "B4": 412000, "B2": "200000"}))
    [hardcode] = findings(report, "formula_replaced")
    assert hardcode["location"] == "Revenue!B4"
    assert hardcode["before"] == {"formula": "=SUM(B2:B3)", "value": 412000, "value_type": "number"}
    assert hardcode["after"] == {"value": 412000, "value_type": "number"}
    [retyped] = findings(report, "number_stored_as_text")
    assert retyped["location"] == "Revenue!B2"
    assert (retyped["before"]["value"], retyped["after"]["value"]) == (200000, "200000")
    assert report["outcome"] == "FAIL"
    assert problems(report) == {
        ("formula_replaced", "Revenue!B4"), ("number_stored_as_text", "Revenue!B2")
    }


def test_constant_on_a_reference_to_a_moved_cell_is_found():
    # A row is inserted, so the total moves from B4 to B5 and C1's =B4*2
    # becomes =B5*2. Someone also adds "+100". Only a comparison that first
    # moves the old references (the core's) sees that the only real change is
    # the constant.
    moved = {"A2": "North", "B2": 200000, "A3": "South", "B3": 212000,
             "A4": "East", "B4": 50000, "A5": "Total", "B5": "=SUM(B2:B4)"}
    report = compare_workbooks(_bytes({**BASE, "C1": "=B4*2"}), _bytes({**moved, "C1": "=B5*2+100"}))
    [constant] = findings(report, "constant_added")
    assert constant["location"] == "Revenue!C1"
    assert constant["constants"] == ["100"]
    assert "100" in constant["explanation"]


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_compare_verdict_matches_the_core(case):
    """compare_workbooks reaches the core's verdict on every corpus case."""
    original, edited = build(case["baseline"]), build(case["candidate"])
    expected = audit(read_workbook(original), read_workbook(edited)).outcome
    assert compare_workbooks(original, edited, filename="Model.xlsx")["outcome"] == expected


def test_clean_edit_passes_and_leaves_the_original_untouched():
    original = _bytes({"B2": 250, "B3": 162, "B4": 412})
    capture = bytes(original)

    report = compare_workbooks(original, _bytes({"B2": 260, "B3": 162, "B4": 412}))

    assert report["outcome"] == "PASS"
    assert report["passed"] is True
    assert report["baseline_sha256"] == hashlib.sha256(capture).hexdigest()
    assert report["candidate_sha256"]
    assert original == capture


def test_same_value_formula_override_fails():
    report = compare_workbooks(
        _bytes({"B2": 250, "B3": 162, "B4": "=SUM(B2:B3)"}),
        _bytes({"B2": 250, "B3": 162, "B4": 412}),
        filename="Revenue.xlsx",
    )
    assert report["outcome"] == "FAIL"
    assert report["passed"] is False
    assert [f["location"] for f in findings(report, "formula_replaced")] == ["Revenue!B4"]


def test_new_errors_fail_without_an_original():
    """#77: problems in a workbook fail even with nothing to compare it with."""
    buffer = io.BytesIO(_bytes({"B2": 250, "B3": "=B2/0"}))
    source = zipfile.ZipFile(buffer)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                data = re.sub(
                    rb'<c r="B3"><f>B2/0</f>(<v\s*/>|<v></v>)?</c>',
                    rb'<c r="B3" t="e"><f>B2/0</f><v>#DIV/0!</v></c>',
                    data,
                )
            target.writestr(item, data)

    report = lint_workbook(output.getvalue())

    assert report["outcome"] == "FAIL"
    assert report["passed"] is False
    [error] = [f for f in report["findings"] if f.get("code") == "ERR006"]
    assert error["location"] == "Revenue!B3"
    assert error["severity"] == "blocking"


def test_lint_workbook_time_limit(tmp_path: Path):
    path = _write_workbook(tmp_path / "model.xlsx")
    assert lint_workbook(path)["outcome"] == "PASS"  # 10 s per rule by default
    stopped = lint_workbook(path, time_limit=0)  # every rule that reads a formula stops
    assert stopped["outcome"] == "INCOMPLETE"
    assert {c["id"]: c["status"] for c in stopped["checks"]}["ERR001"] == "incomplete"
    assert lint_workbook(path, time_limit=None)["outcome"] == "PASS"


def test_lint_command_exits_3_when_a_required_rule_stops(tmp_path: Path):
    path = _write_workbook(tmp_path / "model.xlsx")
    stopped = runner.invoke(app, ["lint", str(path), "--time-limit", "0"])
    assert stopped.exit_code == 3, stopped.output
    assert "INCOMPLETE" in stopped.output and "stopped at the time limit" in stopped.output
    assert runner.invoke(app, ["lint", str(path), "--time-limit", "0", "--no-time-limit"]).exit_code == 0
    assert runner.invoke(app, ["lint", str(path)]).exit_code == 0
