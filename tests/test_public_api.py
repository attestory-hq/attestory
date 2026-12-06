import hashlib
import io
from pathlib import Path

import openpyxl
import pytest
from test_corpus import CASES, build

import attestory
from attestory import (
    ExcelEditResult,
    audit_excel_edit,
    compare_workbooks,
    edit_and_verify_excel,
    prepare_excel_edit,
    verify_excel_edit,
)
from attestory.core import audit, read_workbook


def _write_workbook(path: Path, hardcode_total: bool = False) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = 250
    sheet["B3"] = 162
    sheet["B4"] = 412 if hardcode_total else "=SUM(B2:B3)"
    workbook.save(path)


def test_public_names():
    assert sorted(attestory.__all__) == [
        "ExcelEditResult",
        "PreparedExcelEdit",
        "__version__",
        "audit_excel_edit",
        "compare_workbooks",
        "edit_and_verify_excel",
        "prepare_excel_edit",
        "verify_excel_edit",
    ]
    for name in attestory.__all__:
        assert getattr(attestory, name) is not None
    for removed in ("snapshot", "verify", "verify_audit", "load_public_key", "AuditResult",
                    "deterministic_json"):
        assert not hasattr(attestory, removed)


def test_compare_workbooks_accepts_paths_and_bytes(tmp_path: Path):
    before, after = tmp_path / "before.xlsx", tmp_path / "after.xlsx"
    _write_workbook(before)
    _write_workbook(after, hardcode_total=True)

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
    assert from_paths["findings"] == from_bytes["findings"]
    assert [f["kind"] for f in from_paths["findings"] if f["severity"] == "blocking"] == [
        "formula_replaced"
    ]
    assert compare_workbooks(before, before)["outcome"] == "PASS"


def test_compare_workbooks_writes_nothing(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    before, after = tmp_path / "before.xlsx", tmp_path / "after.xlsx"
    _write_workbook(before)
    _write_workbook(after, hardcode_total=True)
    contents = sorted(tmp_path.iterdir())

    compare_workbooks(before, after, rules={"must_be_formula": ["Revenue!B4"]})

    assert sorted(tmp_path.iterdir()) == contents


def test_compare_workbooks_matches_the_core(tmp_path: Path):
    before, after = tmp_path / "before.xlsx", tmp_path / "after.xlsx"
    _write_workbook(before)
    _write_workbook(after, hardcode_total=True)
    expected = audit(read_workbook(before), read_workbook(after), artifact="after.xlsx")
    report = compare_workbooks(before, after)
    assert {key: report[key] for key in expected.to_dict()} == expected.to_dict()


@pytest.mark.parametrize(
    ("before", "message", "error"),
    [
        ("missing.xlsx", "file not found", FileNotFoundError),
        ("notes.csv", "isn't an Excel workbook", ValueError),
        ("broken.xlsx", "couldn't read the workbook", ValueError),
        (b"", "workbook is empty", ValueError),
    ],
)
def test_compare_workbooks_rejects_bad_inputs(tmp_path: Path, before, message, error):
    good = tmp_path / "good.xlsx"
    _write_workbook(good)
    (tmp_path / "notes.csv").write_text("a,b\n", encoding="utf-8")
    (tmp_path / "broken.xlsx").write_bytes(b"not a zip file")
    source = tmp_path / before if isinstance(before, str) else before
    with pytest.raises(error, match=message):
        compare_workbooks(source, good)


def test_edit_functions_return_the_same_result_type():
    def workbook_bytes(total: object) -> bytes:
        workbook = openpyxl.Workbook()
        workbook.active["B4"] = total
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    original, candidate = workbook_bytes("=1+1"), workbook_bytes(2)
    prepared = prepare_excel_edit(original, filename="Model.xlsx")
    for function in (verify_excel_edit, audit_excel_edit, edit_and_verify_excel):
        result = function(prepared, candidate)
        assert isinstance(result, ExcelEditResult)
        assert result.status == "FAIL"
        assert result.baseline_sha256 == prepared.original_sha256
        assert set(result.to_dict()) == {
            "status", "outcome", "verified", "passed", "original_sha256",
            "candidate_sha256", "baseline_sha256", "findings", "cell_findings",
            "incomplete_findings", "required_checks", "receipt",
        }


def test_edit_and_verify_uses_the_supplied_original_even_with_findings():
    def workbook_bytes(total: object) -> bytes:
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = "Revenue"
        sheet["B2"] = 250000
        sheet["B3"] = 162000
        sheet["B4"] = total
        sheet["C1"] = "#REF!"
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    result = verify_excel_edit(
        workbook_bytes("=SUM(B2:B3)"),
        workbook_bytes(412000),
        filename="forecast.xlsx",
    )
    assert result.status == "FAIL"
    kinds = {finding["kind"] for finding in result.findings}
    assert "hardcode_override" in kinds
    assert not any(
        finding.get("rule") == "missing_baseline" for finding in result.findings
    )


def _bytes(cells: dict) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    for ref, value in cells.items():
        sheet[ref] = value
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


BASE = {"A2": "North", "B2": 200000, "A3": "South", "B3": 212000, "A4": "Total", "B4": "=SUM(B2:B3)"}


def test_edit_result_categories_come_from_the_core():
    result = verify_excel_edit(_bytes(BASE), _bytes({**BASE, "B4": 412000, "B2": "200000"}))
    [hardcode] = result.diff["hardcode_overrides"]
    assert hardcode == {
        "location": "Revenue!B4",
        "old_formula": "=SUM(B2:B3)",
        "old_val": "412000",
        "new_hardcoded_val": "412000",
    }
    assert result.diff["numbers_stored_as_text"] == [
        {"location": "Revenue!B2", "old_val": "200000", "new_val": "200000"}
    ]
    assert result.status == "FAIL"
    assert [v["rule"] for v in result.record["rule_violations"]] == ["number_stored_as_text"]


def test_constant_on_a_reference_to_a_moved_cell_is_found():
    # A row is inserted, so the total moves from B4 to B5 and C1's =B4*2
    # becomes =B5*2. Someone also adds "+100". Only a comparison that first
    # moves the old references (the core's) sees that the only real change is
    # the constant.
    moved = {"A2": "North", "B2": 200000, "A3": "South", "B3": 212000,
             "A4": "East", "B4": 50000, "A5": "Total", "B5": "=SUM(B2:B4)"}
    result = verify_excel_edit(_bytes({**BASE, "C1": "=B4*2"}), _bytes({**moved, "C1": "=B5*2+100"}))
    [constant] = result.diff["formula_constants_added"]
    assert constant["location"] == "Revenue!C1"
    assert constant["constants"] == ["100"]
    assert "100" in constant["reason"]


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_edit_verdict_matches_the_core(case):
    """verify_excel_edit and compare reach the core's verdict on every corpus case."""
    original, edited = build(case["baseline"]), build(case["candidate"])
    expected = audit(read_workbook(original), read_workbook(edited)).outcome

    result = verify_excel_edit(original, edited, filename="Model.xlsx")
    assert result.status == expected, [
        (f["kind"], f.get("rule"), f.get("location")) for f in result.findings[:10]
    ]
    assert compare_workbooks(original, edited)["outcome"] == expected


def test_excel_edit_workflow_accepts_clean_edit_and_preserves_original():
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = 250
    sheet["B3"] = 162
    sheet["B4"] = 412

    import io

    original_buffer = io.BytesIO()
    workbook.save(original_buffer)
    original_bytes = original_buffer.getvalue()

    prepared = prepare_excel_edit(original_bytes, filename="Revenue.xlsx")
    assert prepared.working_copy == original_bytes
    assert prepared.original_sha256 != ""

    sheet["B2"] = 260
    candidate_buffer = io.BytesIO()
    workbook.save(candidate_buffer)
    candidate_bytes = candidate_buffer.getvalue()

    result = audit_excel_edit(prepared, candidate_bytes, filename="Revenue.xlsx")

    assert result.status == "PASS"
    assert result.verified is True
    assert result.original_sha256 == prepared.original_sha256
    assert result.candidate_sha256
    assert result.receipt is not None
    assert result.receipt["candidate_sha256"] == result.candidate_sha256
    assert prepared.working_copy == original_bytes


def test_excel_edit_workflow_detects_same_value_formula_override():
    import io

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = 250
    sheet["B3"] = 162
    sheet["B4"] = "=SUM(B2:B3)"
    original_buffer = io.BytesIO()
    workbook.save(original_buffer)

    sheet["B4"] = 412
    candidate_buffer = io.BytesIO()
    workbook.save(candidate_buffer)

    result = audit_excel_edit(
        original_buffer.getvalue(),
        candidate_buffer.getvalue(),
        filename="Revenue.xlsx",
    )

    assert result.status == "FAIL"
    assert result.verified is False
    assert any(
        finding["kind"] == "hardcode_override"
        and finding["location"] == "Revenue!B4"
        for finding in result.findings
    )


def test_excel_edit_workflow_returns_incomplete_for_missing_baseline():
    import io

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = 250
    candidate_buffer = io.BytesIO()
    workbook.save(candidate_buffer)

    result = audit_excel_edit(
        None,
        candidate_buffer.getvalue(),
        filename="Revenue.xlsx",
    )

    assert result.status == "INCOMPLETE"
    assert result.verified is False
    assert result.outcome["incomplete_findings"]
    assert "baseline" in result.outcome["incomplete_findings"][0]["reason"].lower()


def test_excel_edit_without_baseline_still_fails_on_new_errors():
    """#77: problems in the candidate itself fail even without the original."""
    import io
    import re
    import zipfile

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = 250
    sheet["B3"] = "=B2/0"
    buffer = io.BytesIO()
    workbook.save(buffer)
    source = zipfile.ZipFile(io.BytesIO(buffer.getvalue()))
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

    result = audit_excel_edit(None, output.getvalue(), filename="Revenue.xlsx")

    assert result.status == "FAIL"
    assert result.verified is False
    assert result.outcome["incomplete_findings"][0]["rule"] == "missing_baseline"
    assert any(
        finding.get("kind") == "formula_error" and finding["location"] == "Revenue!B3"
        for finding in result.cell_findings
    )
