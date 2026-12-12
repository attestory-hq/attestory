"""The openpyxl-only Excel audit core (attestory.core)."""

import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import openpyxl
import pytest
from openpyxl.chart import BarChart, Reference
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.worksheet.table import Table

from attestory.core import (
    WorkbookReadError,
    WorkbookSnapshot,
    audit,
    audit_files,
    read_workbook,
)

SRC = Path(__file__).resolve().parents[1] / "src"


def _save(book: openpyxl.Workbook) -> bytes:
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _cache(data: bytes, values: dict[str, object], sheet_index: int = 1) -> bytes:
    """Give formula cells a saved result, as Excel would."""
    source = zipfile.ZipFile(io.BytesIO(data))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == f"xl/worksheets/sheet{sheet_index}.xml":
                text = contents.decode("utf-8")
                for ref, value in values.items():
                    error = isinstance(value, str) and value.startswith("#")
                    pattern = re.compile(
                        rf'<c r="{ref}"([^>]*)>(<f[^>]*>.*?</f>|<f[^>]*/>)(<v>.*?</v>|<v\s*/>)?</c>'
                    )
                    attributes = ' t="e"' if error else ""
                    text, count = pattern.subn(
                        lambda m, r=ref, v=value, a=attributes: (
                            f'<c r="{r}"{m.group(1)}{a}>{m.group(2)}<v>{v}</v></c>'
                        ),
                        text,
                    )
                    assert count == 1, ref
                contents = text.encode("utf-8")
            target.writestr(item, contents)
    return output.getvalue()


def _forecast(total: object = "=SUM(B2:B3)", *, cached: bool = True, b2=200000) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    sheet["B2"] = b2
    sheet["B3"] = 212000
    sheet["B4"] = total
    data = _save(book)
    if cached and isinstance(total, str) and total.startswith("="):
        # SUM skips text, so a B2 retyped as text drops out of the total.
        data = _cache(data, {"B4": (b2 if isinstance(b2, int | float) else 0) + 212000})
    return data


def _kinds(report) -> list[str]:
    return [finding.kind for finding in report.findings]


def _check(report, check_id: str):
    return next(check for check in report.checks if check.id == check_id)


def test_core_imports_without_the_cli_and_data_stack():
    code = (
        "import sys\n"
        "for name in ['duckdb', 'pyarrow', 'typer', 'rich', 'fastapi', 'yaml', "
        "'pandas', 'watchdog', 'pptx', 'bs4', 'cryptography']:\n"
        "    sys.modules[name] = None\n"
        "from attestory.core import audit_files\n"
        "import attestory\n"
        "print(attestory.__version__)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": str(SRC)},
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_hardcoded_formula_fails_with_a_plain_explanation():
    report = audit_files(_forecast(), _forecast(412000))
    assert report.outcome == "FAIL"
    assert report.headline == "1 problem found. Review it before sharing this workbook."
    finding = report.findings[0]
    assert finding.kind == "formula_replaced"
    assert finding.location == "Revenue!B4"
    assert finding.explanation.startswith("Cell B4 on the Revenue sheet used to calculate")
    assert "=SUM(B2:B3)" in finding.explanation
    assert "412,000" in finding.explanation
    assert finding.next_step


@pytest.mark.parametrize("candidate", [None, "delete"])
def test_cleared_or_deleted_formula_fails(candidate):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    sheet["B2"] = 200000
    sheet["B3"] = 212000
    if candidate is None:
        sheet["B4"] = None
    report = audit_files(_forecast(), _save(book))
    assert report.outcome == "FAIL"
    assert _kinds(report)[0] == "formula_removed"


def test_clean_edit_passes_and_reports_changes():
    report = audit_files(_forecast(), _forecast(b2=250000))
    assert report.outcome == "PASS"
    assert report.headline == "No finding reached the failure threshold; warnings or advisories may still appear."
    assert {(f.kind, f.location) for f in report.findings} >= {
        ("value_changed", "Revenue!B2")
    }


def test_formula_change_passes_but_is_flagged_for_review():
    report = audit_files(_forecast(), _forecast("=B2+B3"))
    assert report.outcome == "PASS"
    assert report.headline.startswith("No finding reached the failure threshold; 1 formula change")
    assert report.findings[0].kind == "formula_changed"


def test_uncalculated_formulas_are_incomplete_with_next_step():
    # ROUND isn't one of the formulas Attestory calculates itself (#75).
    total = "=ROUND(SUM(B2:B3),0)"
    # B2 changed, so B4's result may have changed too.
    report = audit_files(_forecast(total), _forecast(total, cached=False, b2=210000))
    assert report.outcome == "INCOMPLETE"
    assert "open and save the file in Excel" in report.headline
    finding = next(f for f in report.findings if f.kind == "not_calculated")
    assert finding.locations == ["Revenue!B4"]


def test_new_errors_fail_but_existing_errors_do_not():
    original = _cache(_forecast(cached=False), {"B4": "#REF!"})
    report = audit_files(original, original)
    assert report.outcome == "PASS"
    assert _kinds(report) == ["existing_error"]

    report = audit_files(_forecast(), _cache(_forecast(cached=False), {"B4": "#DIV/0!"}))
    assert report.outcome == "FAIL"
    assert "new_error" in _kinds(report)


def test_missing_original_is_incomplete_but_errors_still_fail():
    report = audit_files(None, _forecast())
    assert report.outcome == "INCOMPLETE"
    assert "original workbook wasn't provided" in report.headline

    report = audit_files(None, _cache(_forecast(cached=False), {"B4": "#REF!"}))
    assert report.outcome == "FAIL"


def test_number_to_text_fails_and_fails_numeric_rules():
    rules = {"assertions": [{"location": "Revenue!B2", "min_value": 0}]}
    report = audit_files(_forecast(), _forecast(b2="200000"), rules)
    assert report.outcome == "FAIL"
    retyped = next(f for f in report.findings if f.kind == "number_stored_as_text")
    assert retyped.location == "Revenue!B2"
    assert "SUM and most formulas skip text" in retyped.explanation
    assert _check(report, "numbers_kept").status == "failed"
    rule = next(f for f in report.findings if f.kind == "rule_failed")
    assert "not a number" in rule.explanation


def test_non_numeric_text_over_a_number_is_a_value_change():
    report = audit_files(_forecast(), _forecast(b2="n/a"))
    assert "number_stored_as_text" not in _kinds(report)
    change = next(f for f in report.findings if f.kind == "value_changed")
    assert "from a number to a text" in change.explanation
    assert _check(report, "numbers_kept").status == "passed"


def test_array_formula_replaced_by_value_fails():
    def book(anchor) -> bytes:
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = "Calc"
        sheet["B2"] = 1
        sheet["E1"] = anchor
        return _save(workbook)

    report = audit_files(book(ArrayFormula("E1:E1", "=B2*2")), book(2))
    assert report.outcome == "FAIL"
    assert report.findings[0].kind == "formula_replaced"


def test_shared_formulas_filled_down_are_read_per_cell():
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "S"
    for row in range(1, 4):
        sheet[f"A{row}"] = row
    sheet["B1"] = "=A1*2"
    data = _save(book)
    source = zipfile.ZipFile(io.BytesIO(data))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                text = contents.decode()
                text = re.sub(
                    r'<c r="B1"><f>A1\*2</f>(<v>.*?</v>|<v\s*/>)?</c>',
                    '<c r="B1"><f t="shared" ref="B1:B3" si="0">A1*2</f><v>2</v></c>',
                    text,
                )
                for row in (2, 3):
                    text = re.sub(
                        rf'(<c r="A{row}"[^>]*><v>{row}</v></c>)',
                        rf'\1<c r="B{row}"><f t="shared" si="0"/><v>{2 * row}</v></c>',
                        text,
                    )
                contents = text.encode()
            target.writestr(item, contents)
    snapshot = read_workbook(output.getvalue())
    assert snapshot.cells["S!B3"].formula == "=A3*2"
    assert snapshot.cells["S!B3"].value == 6


def test_chartsheets_wrong_dimensions_and_tables_are_handled():
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Data"
    sheet.append(["Item", "Amt"])
    sheet.append(["a", 1])
    sheet.append(["b", 2])
    sheet.add_table(Table(displayName="T1", ref="A1:B3"))
    sheet["D1"] = "=SUM(T1[Amt])"
    sheet["D2"] = "='[Budget.xlsx]Revenue'!B4"
    chart = BarChart()
    chart.add_data(Reference(sheet, min_col=2, min_row=1, max_row=3))
    book.create_chartsheet("Chart").add_chart(chart)
    data = _save(book)
    source = zipfile.ZipFile(io.BytesIO(data))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                contents = re.sub(rb'<dimension ref="[^"]*"/>', b'<dimension ref="A1"/>', contents)
            target.writestr(item, contents)

    snapshot = read_workbook(output.getvalue())
    assert snapshot.sheets == ["Data"]
    assert "Data!D1" in snapshot.cells
    assert snapshot.external_references == ["Data!D2"]
    report = audit(snapshot, snapshot)
    assert any("other workbooks" in item for item in report.not_inspected)


def test_rules_accept_excel_style_references_and_names():
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Q4 Plan"
    sheet["A1"] = 5
    sheet["A3"] = "=A1*2"
    sheet.defined_names["Total"] = DefinedName("Total", attr_text="'Q4 Plan'!$A$3")
    book.defined_names["Input"] = DefinedName("Input", attr_text="'Q4 Plan'!$A$1")
    data = _cache(_save(book), {"A3": 10})
    rules = {
        "must_be_formula": ["'Q4 Plan'!$A$3", "'q4 plan'!a3", "Total", "'Q4 Plan'!Total"],
        "assertions": [
            {"location": "input", "equals": 5},
            {"location": "Total", "min_value": 1, "max_value": 20},
        ],
    }
    report = audit_files(data, data, rules)
    assert report.outcome == "PASS", [c for c in report.checks if c.status != "passed"]
    assert sum(check.id == "rule" for check in report.checks) == 6


def test_rule_problems_are_reported_clearly():
    rules = {
        "must_be_formula": ["Revenue!B9", "NoSuchName"],
        "assertions": [{"location": "Revenue!B4", "max_value": 1}],
        "cross_file_checks": [{"file_a": "a.csv", "file_b": "b.xlsx"}],
    }
    report = audit_files(_forecast(), _forecast(), rules)
    statuses = {check.label: check.status for check in report.checks}
    assert statuses["Revenue!B9 must stay a formula"] == "failed"
    assert statuses["NoSuchName must stay a formula"] == "incomplete"
    assert statuses["Revenue!B4 must meet its limits"] == "failed"
    assert statuses["Cross-file checks"] == "incomplete"
    assert report.outcome == "FAIL"


def test_file_key_limits_rules_to_one_workbook():
    rules = {"must_be_formula": [{"location": "Revenue!B9", "file": "Budget.xlsx"}]}
    data = _forecast()
    assert audit_files(data, data, rules, artifact="reports/Q4.xlsx").outcome == "PASS"
    assert audit_files(data, data, rules, artifact="reports/Budget.xlsx").outcome == "FAIL"


def test_assertion_on_uncalculated_formula_is_incomplete():
    rules = {"assertions": [{"location": "Revenue!B4", "equals": 412000}]}
    total = "=ROUND(SUM(B2:B3),0)"
    report = audit_files(
        _forecast(total, cached=False), _forecast(total, cached=False), rules
    )
    assert report.outcome == "INCOMPLETE"
    rule = next(c for c in report.checks if c.id == "rule")
    assert rule.status == "incomplete"


def test_snapshot_and_report_are_json_serializable():
    snapshot = read_workbook(_forecast())
    restored = WorkbookSnapshot.from_dict(json.loads(json.dumps(snapshot.to_dict())))
    assert restored == snapshot
    report = audit(snapshot, read_workbook(_forecast(412000)))
    payload = json.loads(json.dumps(report.to_dict()))
    assert payload["outcome"] == "FAIL"
    assert payload["findings"][0]["kind"] == "formula_replaced"


def test_unreadable_files_raise_a_clear_error():
    with pytest.raises(WorkbookReadError, match="Not a readable .xlsx workbook"):
        read_workbook(b"not a workbook")


def test_plain_formulas_normalize_as_their_tokens_do():
    import random

    from attestory.core.formulas import _normalize_tokens, normalize_formula

    pieces = list("AbcZ019$:!._,+-*/^&=<>%()") + ["SUM(", "Sheet1!", "1E+5", "e-3", "B$2"]
    rng = random.Random(7)
    for _ in range(20000):
        formula = "=" + "".join(rng.choice(pieces) for _ in range(rng.randint(0, 12)))
        try:
            expected = _normalize_tokens(formula)
        except IndexError:
            # openpyxl's tokenizer fails on ")" with nothing open; so does this.
            with pytest.raises(IndexError):
                normalize_formula(formula)
            continue
        assert normalize_formula(formula) == expected, formula
    # Text, spaces and arrays take the token path.
    assert normalize_formula('=sum(a1:a2) & "x y"') == 'SUM(A1:A2)&"x y"'
    assert normalize_formula("=sum(a1:b2 b1:b3)") == "SUM(A1:B2 B1:B3)"
