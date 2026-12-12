"""A workbook saved again by another spreadsheet app, with no edits, must not
read as changed: apps rewrite name definitions in another case or with their
sheet, write ranges as Sheet!A1:Sheet!B2, renumber links to other workbooks,
show a different error where an add-in is missing, and round saved values to
15 digits."""

import io
import re
import zipfile

import openpyxl
import pytest
from openpyxl.workbook.defined_name import DefinedName
from test_core_layout import _book

from attestory.core import audit_files, read_workbook
from attestory.core.formulas import link_name, name_links, normalize_formula


def _with_links(data: bytes, targets: list[str]) -> bytes:
    """Add links to other workbooks, numbered [1], [2]... in this order."""
    source = zipfile.ZipFile(io.BytesIO(data))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as package:
        for item in source.infolist():
            text = source.read(item.filename)
            if item.filename == "xl/workbook.xml":
                namespace = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
                refs = "".join(
                    f'<externalReference xmlns:r="{namespace}" r:id="rIdLink{n}"/>'
                    for n in range(1, len(targets) + 1)
                )
                text = re.sub(
                    rb"(</sheets>)", rb"\1<externalReferences>" + refs.encode() + rb"</externalReferences>",
                    text,
                )
            elif item.filename == "xl/_rels/workbook.xml.rels":
                rels = "".join(
                    f'<Relationship Id="rIdLink{n}" Type="http://schemas.openxmlformats.org/'
                    f'officeDocument/2006/relationships/externalLink" '
                    f'Target="externalLinks/externalLink{n}.xml"/>'
                    for n in range(1, len(targets) + 1)
                )
                text = text.replace(b"</Relationships>", rels.encode() + b"</Relationships>")
            elif item.filename == "[Content_Types].xml":
                types = "".join(
                    f'<Override PartName="/xl/externalLinks/externalLink{n}.xml" '
                    'ContentType="application/vnd.openxmlformats-officedocument.'
                    'spreadsheetml.externalLink+xml"/>'
                    for n in range(1, len(targets) + 1)
                )
                text = text.replace(b"</Types>", types.encode() + b"</Types>")
            package.writestr(item, text)
        for n, target in enumerate(targets, start=1):
            package.writestr(
                f"xl/externalLinks/externalLink{n}.xml",
                '<externalLink xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<externalBook r:id="rId1"/></externalLink>',
            )
            package.writestr(
                f"xl/externalLinks/_rels/externalLink{n}.xml.rels",
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                f'2006/relationships/externalLinkPath" Target="{target}" TargetMode="External"/>'
                "</Relationships>",
            )
    return output.getvalue()


def _named(cells: dict, names: dict[str, tuple[str | None, str]], cached=None) -> bytes:
    """A workbook with names: {name: (sheet or None for the workbook, refers to)}."""
    book = openpyxl.load_workbook(io.BytesIO(_book(cells, cached)))
    for name, (sheet, text) in names.items():
        defined = DefinedName(name, attr_text=text)
        if sheet is None:
            book.defined_names[name] = defined
        else:
            book[sheet].defined_names[name] = defined
    buffer = io.BytesIO()
    book.save(buffer)
    data = buffer.getvalue()
    # Saving with openpyxl drops the saved results: put them back.
    if cached:
        from test_core_layout import _set_cache

        for index, (sheet, values) in enumerate(cells.items(), start=1):
            for ref, value in cached.get(sheet, {}).items():
                data = _set_cache(data, index, ref, value)
    return data


BOOK_A = "file:///C:/Budgets/Actuals%202024.xls"
BOOK_B = "../../Forecast.xls"
SALES = {"S": {"A1": 1, "A2": 2, "B1": "=[1]Data!A1+[2]Data!A1"}}


def test_link_names_are_the_linked_files():
    assert link_name(BOOK_A) == "ACTUALS_2024_XLS"
    assert link_name("C:\\Models\\Q4 plan.xls") == "Q4_PLAN_XLS"
    links = {"1": "ACTUALS_2024_XLS"}
    assert name_links("[1]DATA!A1+\"[1]\"", links) == '[ACTUALS_2024_XLS]DATA!A1+"[1]"'


def test_renumbered_links_are_the_same_formulas():
    before = _with_links(_book(SALES, {"S": {"B1": 3}}), [BOOK_A, BOOK_B])
    swapped = {"S": {"A1": 1, "A2": 2, "B1": "=[2]Data!A1+[1]Data!A1"}}
    after = _with_links(_book(swapped, {"S": {"B1": 3}}), [BOOK_B, BOOK_A])
    snapshot = read_workbook(before)
    assert snapshot.cells["S!B1"].normalized_formula == "[ACTUALS_2024_XLS]DATA!A1+[FORECAST_XLS]DATA!A1"
    assert snapshot.cells["S!B1"].formula == "=[1]Data!A1+[2]Data!A1"  # shown as written
    report = audit_files(before, after)
    assert report.outcome == "PASS"
    assert not [f for f in report.findings if f.severity != "info"]


def test_a_link_pointed_at_another_workbook_is_a_change():
    before = _with_links(_book(SALES, {"S": {"B1": 3}}), [BOOK_A, BOOK_B])
    after = _with_links(_book(SALES, {"S": {"B1": 3}}), [BOOK_B, BOOK_A])
    report = audit_files(before, after)
    assert [f.kind for f in report.findings if f.location == "S!B1"] == ["formula_changed"]


def test_names_rewritten_in_another_case_or_with_their_sheet_are_unchanged():
    cells = {"S": {"A1": 1}}
    before = _named(
        cells,
        {"Rate": (None, "S!$A$1"), "Yearly": (None, "Rate*12"), "Roll": ("S", "Liquids")},
    )
    after = _named(
        cells,
        {"Rate": (None, "s!$a$1"), "Yearly": (None, "rate*12"), "Roll": ("S", "S!Liquids")},
    )
    report = audit_files(before, after)
    assert not [f for f in report.findings if f.kind.startswith("name_")]
    # A real change still counts.
    moved = _named(
        cells,
        {"Rate": (None, "S!$A$1"), "Yearly": (None, "Rate*13"), "Roll": ("S", "Liquids")},
    )
    assert [f.kind for f in audit_files(before, moved).findings if f.kind.startswith("name_")] == [
        "name_redirected"
    ]


def test_a_range_written_with_its_sheet_on_both_ends_is_the_same_range():
    assert normalize_formula("=SUM(Deals!F6:Deals!F8)") == "SUM(DEALS!F6:F8)"
    assert normalize_formula("=SUM('Q 4'!A1:'Q 4'!A2)") == "SUM('Q 4'!A1:A2)"
    assert normalize_formula("=SUM(Jan:Dec!B4)") == "SUM(JAN:DEC!B4)"  # 3D: unchanged
    assert normalize_formula("=SUM(A!A1:B!B2)") == "SUM(A!A1:B!B2)"  # two sheets: unchanged
    cells = {"Deals": {"F6": 1, "F7": 2}, "S": {"B1": "=SUM(Deals!F6:F7)"}}
    rewritten = {"Deals": {"F6": 1, "F7": 2}, "S": {"B1": "=SUM(Deals!F6:Deals!F7)"}}
    report = audit_files(_book(cells, {"S": {"B1": 3}}), _book(rewritten, {"S": {"B1": 3}}))
    assert not [f for f in report.findings if f.severity != "info"]


def test_a_chain_of_ranges_is_the_range_holding_them_all():
    assert normalize_formula("=SUM(I8:K8:M8)") == normalize_formula("=SUM(I8:M8)")
    assert normalize_formula("=SUM($I$8:K8:$M$8)") == "SUM($I$8:$M$8)"
    assert normalize_formula("=S!A3:B1:C2") == "S!A1:C3"
    assert normalize_formula("=SUM(A:B:C)") == "SUM(A:B:C)"  # whole columns: unchanged
    assert normalize_formula('="I8:K8:M8"') == '"I8:K8:M8"'  # text: unchanged
    assert normalize_formula("=SUM(I8:K8:M9)") != normalize_formula("=SUM(I8:M8)")
    cells = {"S": {"I8": 1, "K8": 2, "M8": 3, "N8": "=SUM(I8:K8:M8)"}}
    rewritten = {"S": {"I8": 1, "K8": 2, "M8": 3, "N8": "=SUM(I8:M8)"}}
    report = audit_files(_book(cells, {"S": {"N8": 6}}), _book(rewritten, {"S": {"N8": 6}}))
    assert report.outcome == "PASS"
    assert not [f for f in report.findings if f.severity != "info"]


def test_an_error_that_becomes_another_error_is_not_new():
    cells = {"S": {"A1": 1, "B1": "=MYADDIN(A1)"}}
    report = audit_files(
        _book(cells, {"S": {"B1": "#VALUE!"}}), _book(cells, {"S": {"B1": "#NAME?"}})
    )
    assert report.outcome == "PASS"
    [finding] = [f for f in report.findings if f.location == "S!B1" and "error" in f.kind]
    assert finding.kind == "existing_error"
    assert "It showed #VALUE! before the edit" in finding.explanation


@pytest.mark.parametrize("saved, stale", [(0, False), (1, True)])
def test_sums_that_cancel_are_not_out_of_date(saved, stale):
    # Inputs saved to 15 digits: N8 + U8 is 1e-9, saved as 0.
    cells = {"S": {"N8": 578867.695196627, "U8": -578867.695196626, "V8": "=N8+U8"}}
    report = audit_files(_book(cells, {"S": {"V8": 0}}), _book(cells, {"S": {"V8": saved}}))
    assert ("result_out_of_date" in {f.kind for f in report.findings}) is stale
