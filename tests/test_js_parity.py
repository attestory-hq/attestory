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
import test_calculated_results as calculated
import test_change_list as change_lists
import test_core_layout as layouts
import test_direct_edits as direct_edits
import test_errors_and_lookups as masking
import test_formula_rewrites as rewrites
import test_lint as lint_cases
import test_moved_formulas as moved
import test_repeated_labels as repeated
import test_resaved_workbooks as resaved
import test_row_column_alignment as alignment
import test_subtotals as subtotals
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
    sheet["A5"] = dt.datetime(2026, 3, 1, 14, 30, 15)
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


def _sheets(cells: dict, cached: dict | None = None) -> bytes:
    """Workbook with one sheet per key; ``cached`` sets saved formula results."""
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, values in cells.items():
        sheet = book.create_sheet(name)
        for ref, value in values.items():
            sheet[ref] = value
    data = _save(book)
    for index, name in enumerate(cells, start=1):
        if cached and cached.get(name):
            data = _cache(data, cached[name], sheet=index)
    return data


def _input_cases() -> list[tuple]:
    """Formulas turned into text, names pointed elsewhere, stale saved results."""
    from openpyxl.workbook.defined_name import DefinedName

    def book(cells, cache=None, names=None, text=(), title="S"):
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = title
        for ref, value in cells.items():
            sheet[ref] = value
            if ref in text:
                sheet[ref].data_type = "s"
        for name, target in (names or {}).items():
            workbook.defined_names[name] = DefinedName(name, attr_text=target)
        data = _save(workbook)
        return _cache(data, cache) if cache else data

    growth = {"D2": 100, "D13": 120, "E1": "=D13/D2-1"}
    tax = {"A1": "Tax", "B1": 0.3, "B2": 0, "A4": "Profit", "B4": 1000, "B5": "=B4*(1-TaxRate)"}
    # A row inserted at the top, in Excel: everything moves down, the name with it.
    inserted_tax = {"A1": "Note", "A2": "Tax", "B2": 0.3, "B3": 0, "A5": "Profit", "B5": 1000,
                    "B6": "=B5*(1-TaxRate)"}
    inputs = {
        "B2": 100, "B3": 200, "B4": "=SUM(B2:B3)", "B5": "=B4*2", "B6": "=-2^2+B2%",
        "B7": "=AVERAGE(B2:B3,10)", "B8": "=MAX(B2:B3)-MIN(B2,B3)", "B9": "=IF(B2>1,1,0)",
        "B10": "=B2/3", "B11": "=SUM(Data)*Rate", "C1": 0.5,
    }
    consistent = {"B4": 300, "B5": 600, "B6": 5, "B7": 103.33333333333333, "B8": 100, "B9": 1,
                  "B10": 33.333333333333336, "B11": 150}
    data_names = {"Data": "S!$B$2:$B$3", "Rate": "S!$C$1"}
    sales = {"A1": "Sales", "B2": 10, "B3": 20, "B4": 30, "B5": 40, "B7": "=SUM(Data)"}
    sales_inserted = {"A1": "Sales", "B2": 10, "B3": 20, "B4": 5, "B5": 30, "B6": 40, "B8": "=SUM(Data)"}
    sales_deleted = {"A1": "Sales", "B2": 10, "B3": 30, "B4": 40, "B6": "=SUM(Data)"}
    return [
        ("formula_to_text", book(growth, {"E1": 0.2}), book(growth, text={"E1"}), None),
        ("text_like_formula_unchanged", book(growth, text={"E1"}), book(growth, text={"E1"}), None),
        ("name_retargeted", book(tax, {"B5": 700}, {"TaxRate": "S!$B$1"}),
         book(tax, {"B5": 1000}, {"TaxRate": "S!$B$2"}), None),
        ("name_retargeted_unused", book({"B1": 1, "B2": 2}, None, {"Spare": "S!$B$1"}),
         book({"B1": 1, "B2": 2}, None, {"Spare": "S!$B$2"}), None),
        ("name_range_narrowed", book(inputs, consistent, data_names),
         book(inputs, {**consistent, "B11": 50}, {**data_names, "Data": "S!$B$2:$B$2"}), None),
        ("name_follows_inserted_row", book(tax, {"B5": 700}, {"TaxRate": "S!$B$1"}),
         book(inserted_tax, {"B6": 700}, {"TaxRate": "S!$B$2"}), None),
        ("name_follows_deleted_row", book(inserted_tax, {"B6": 700}, {"TaxRate": "S!$B$2"}),
         book(tax, {"B5": 700}, {"TaxRate": "S!$B$1"}), None),
        ("name_grows_with_inserted_row",
         book(sales, {"B7": 100}, {"Data": "S!$B$2:$B$5"}),
         book(sales_inserted, {"B8": 105}, {"Data": "S!$B$2:$B$6"}), None),
        ("name_shrinks_with_deleted_row",
         book(sales, {"B7": 100}, {"Data": "S!$B$2:$B$5"}),
         book(sales_deleted, {"B6": 80}, {"Data": "S!$B$2:$B$4"}), None),
        ("name_left_behind_by_inserted_row",
         book(sales, {"B7": 100}, {"Data": "S!$B$2:$B$5"}),
         book(sales_inserted, {"B8": 70}, {"Data": "S!$B$2:$B$5"}), None),
        ("name_over_several_areas",
         book({**sales, "D2": 1, "D3": 2}, {"B7": 103}, {"Data": "S!$B$2:$B$5,S!$D$2:$D$3,S!$B$3"}),
         book({**sales, "D2": 1, "D3": 2}, {"B7": 101}, {"Data": "S!$B$2:$B$5,S!$D$2"}), None),
        ("name_follows_renamed_sheet", book(tax, {"B5": 700}, {"TaxRate": "S!$B$1"}),
         book(tax, {"B5": 700}, {"TaxRate": "Tax!$B$1"}, title="Tax"), None),
        ("name_removed_in_use", book(tax, {"B5": 700}, {"TaxRate": "S!$B$1"}),
         book(tax, {"B5": 700}, {"Spare": "S!$B$2"}), None),
        ("name_removed_unused", book({"B1": 1, "B2": 2}, None, {"Spare": "S!$B$1"}),
         book({"B1": 1, "B2": 2}), None),
        ("results_consistent", book(inputs, consistent, data_names),
         book(inputs, consistent, data_names), None),
        ("results_stale", book(inputs, consistent, data_names),
         book({**inputs, "B2": 500}, consistent, data_names), None),
        ("results_stale_no_baseline", None, book({**inputs, "B3": 0.1}, consistent, data_names), None),
    ]


def _swap_cases() -> list[tuple]:
    """References pointed elsewhere and signs flipped (tests/test_swapped_terms.py)."""
    inputs = {"A1": "WACC", "B1": 0.09, "A2": "Terminal growth", "B2": 0.02, "A3": "Tax rate", "B3": 0.25}
    years = {"A1": "Year", "B1": 2026, "C1": 2027, "D1": 2028, "B2": 100, "C2": 110, "D2": 121}
    bridge = {"A2": "Operating income", "B2": 400, "A6": "Adjustments", "B6": 30, "B3": 5}

    def model(cells):
        return _sheets({"Inputs": inputs, "Model": cells})

    anchored = {**years, **{f"{c}4": f"={c}2*(1-Inputs!$B$3)" for c in "BCD"}}
    dropped = {**years, **{f"{c}4": f"={c}2*(1-Inputs!{c}3)" for c in "BCD"}}
    column = {f"B{r}": r for r in range(1, 6)}
    return [
        ("swap_reads_empty_cells", model(anchored), model(dropped), None),
        ("swap_reads_empty_range", model({"B9": "=SUM(Inputs!B1:B3)"}), model({"B9": "=SUM(Inputs!D1:D3)"}), None),
        ("swap_repointed_labelled", model({"B9": "=100*(1+Inputs!$B$2)/(Inputs!$B$1-Inputs!$B$2)"}),
         model({"B9": "=100*(1+Inputs!$B$3)/(Inputs!$B$1-Inputs!$B$3)"}), None),
        ("swap_repointed_between_empty", model({"B9": "=Inputs!D7*2"}), model({"B9": "=Inputs!D8*2"}), None),
        ("swap_range_extended", model({"B9": "=SUM(Inputs!B1:B2)"}), model({"B9": "=SUM(Inputs!B1:B3)"}), None),
        ("swap_range_shifted", model({"B9": "=SUM(Inputs!B1:B2)"}), model({"B9": "=SUM(Inputs!B2:B3)"}), None),
        ("swap_sign_infix", model({**bridge, "B7": "=B2+B6"}), model({**bridge, "B7": "=B2-B6"}), None),
        ("swap_sign_prefix", model({**bridge, "B7": "=-B6"}), model({**bridge, "B7": "=B6"}), None),
        ("swap_sign_function", model({**bridge, "B7": "=B2-SUM(B3:B6)"}), model({**bridge, "B7": "=B2+SUM(B3:B6)"}), None),
        ("swap_sign_and_repoint", model({**bridge, "B7": "=B2+B6"}), model({**bridge, "B7": "=B3-B6"}), None),
        ("swap_repoint_grouped", model({**column, **{f"C{r}": f"=B{r}*Inputs!$B$2" for r in range(1, 6)}}),
         model({**column, **{f"C{r}": f"=B{r}*Inputs!$B$3" for r in range(1, 6)}}), None),
    ]


def _rescale_cases() -> list[tuple]:
    """Typed numbers in other units (tests/test_rescaled_inputs.py)."""
    model = {"A1": "Revenue", "B1": 1250000, "C1": 900000, "D1": "=B1+C1",
             "A2": "Tax rate", "B2": 0.25, "A4": "Net", "B4": "=D1*(1-B2)", "F9": 5000}

    def book(cells):
        return _sheets({"P": cells})

    return [
        ("rescale_thousands", book(model), book({**model, "B1": 1250}), None),
        ("rescale_rounded", book(model), book({**model, "B1": 1251}), None),
        ("rescale_rate", book(model), book({**model, "B2": 25}), None),
        ("rescale_block", book(model), book({**model, "B1": 1250, "C1": 900}), None),
        ("rescale_unused", book(model), book({**model, "F9": 5}), None),
        ("rescale_not_a_rate", book(model), book({**model, "F9": 500000}), None),
    ]


def _lookup_key_cases() -> list[tuple]:
    """Lookup keys retyped (tests/test_lookup_keys.py)."""
    peers = {"A1": "Peer", "A2": "Peer A", "B2": 8.5, "A3": "Peer B", "B3": 10.2, "A4": "Peer C", "B4": 9.1}

    def book(formula, label="Peer C"):
        return _sheets({"Comps": {**peers, "A11": label, "B11": formula}})

    xl = '=_xlfn.XLOOKUP("{}",A2:A4,B2:B4)'
    vl = '=VLOOKUP("{}",A2:B4,2,FALSE)'
    return [
        ("key_away_from_label", book(xl.format("Peer C")), book(xl.format("Peer B")), None),
        ("key_match_in_index", book('=INDEX(B2:B4,MATCH("Peer C",A2:A4,0))'),
         book('=INDEX(B2:B4,MATCH("Peer B",A2:A4,0))'), None),
        ("key_label_case", book(vl.format("PEER C"), "peer c"), book(vl.format("Peer B"), "peer c"), None),
        ("key_fixed_to_label", book(vl.format("Peer B")), book(vl.format("Peer C")), None),
        ("key_unlabelled", book(vl.format("Peer C"), "Selected"), book(vl.format("Peer B"), "Selected"), None),
    ]


def _new_text_number_cases() -> list[tuple]:
    """Numbers entered as text into empty cells (tests/test_number_stored_as_text.py)."""
    base = {"A1": "Q1", "B1": 100, "A2": "Q2", "B2": 200, "A3": "Q3", "B4": 400,
            "A5": "Total", "B5": "=SUM(B1:B4)", "D1": "Notes"}

    def book(cells):
        return _sheets({"P": {**base, **cells}})

    return [
        (f"new_text_{name}", book({}), book(cells), None)
        for name, cells in [("number", {"B3": "300"}), ("typed", {"B3": 300}), ("identifier", {"B3": "00300"}),
                            ("unused", {"D2": "300"}), ("header", {"C1": "2027"})]
    ]


def _replacement_cases() -> list[tuple]:
    """A cell reference replaced by a typed number, and edits that aren't."""
    inputs = {"A1": "Inputs", "A2": "Tax", "B2": 0.3, "A3": "Growth", "B3": 0.15}
    shifted = {"A1": "Inputs", "A2": "Note", "A3": "Tax", "B3": 0.3, "A4": "Growth", "B4": 0.15}

    def model(formula, sheet=inputs):
        return _sheets({"Inputs": sheet, "Model": {"D3": 100, "E3": formula}},
                       {"Model": {"E3": 115}})

    def limit(test):
        return _sheets({"Params": {"A1": "Params", "B3": 1000},
                        "Model": {"F2": -1500, "G2": f'=IF(ABS(F2)>{test},"Check","OK")'}})

    def product(formula):
        return _sheets({"Model": {"B5": 10, "C5": 114, "D5": formula}}, {"Model": {"D5": 1140}})

    def row13(formula, value):
        return _sheets({"S": {"C13": 1, "G13": 5, "H13": 6, "I13": formula}}, {"S": {"I13": value}})

    def ledger(total, value):
        cells = {"C1": "Amount", **{f"C{row}": 1 for row in range(2, 61)}, "A2": 5, "F2": 7}
        return _sheets({"GL": cells, "Summary": {"B1": total}}, {"Summary": {"B1": value}})

    def plan(total, value):
        cells = {f"D{row}": 1000 for row in range(2, 14)}
        return _sheets({"Plan": {**cells, "D14": total}}, {"Plan": {"D14": value}})

    base = model("=D3*(1+Inputs!$B$3)")
    return [
        ("frozen_sum", plan("=SUM(D2:D13)", 12000), plan("=12000", 12000), None),
        ("frozen_existing_literal", plan("=MAX(D2,1000)", 1000), plan("=1000", 1000), None),
        ("limit_added_max", plan("=SUM(D2:D13)", 12000), plan("=MAX(SUM(D2:D13),20000)", 20000), None),
        ("limit_added_min", plan("=SUM(D2:D13)", 12000), plan("=MIN(-5%,SUM(D2:D13))", -0.05), None),
        ("limit_round_wrap", plan("=SUM(D2:D13)", 12000), plan("=ROUNDDOWN(SUM(D2:D13),-3)", 12000), None),
        ("whole_column_narrowed", ledger("=SUM(GL!C:C)", 59), ledger("=SUM(GL!C2:C50)", 49), None),
        ("whole_row_narrowed", ledger("=SUM(GL!2:2)", 13), ledger("=SUM(GL!A2:C2)", 6), None),
        ("whole_column_respelled", ledger("=SUM(GL!C:C)", 59),
         ledger("=SUM(GL!C1:C1048576)", 59), None),
        ("range_made_absolute", ledger("=SUM(GL!C2:C60)", 59), ledger("=SUM(GL!$C$2:$C$60)", 59), None),
        ("reference_replaced_arithmetic", base, model("=D3*(1+0.15)"), None),
        ("reference_replaced_comparison", limit("Params!$B$3"), limit("1000"), None),
        ("reference_replaced_by_result", product("=B5*C5"), product("=1140"), None),
        ("reference_range_extended", row13("=SUM(C13:G13)", 6), row13("=SUM(C13:H13)", 12), None),
        ("reference_shifted_by_insert", base, model("=D3*(1+Inputs!$B$4)", shifted), None),
        ("reference_wrapped_in_round", base, model("=ROUND(D3*(1+Inputs!$B$3),2)"), None),
    ]


def _layout_cases() -> list[tuple]:
    """Moved rows and columns, constants and numbers retyped as text (#104)."""
    revenue = {
        "A1": "Region", "B1": "Amount", "A2": "North", "B2": 200000,
        "A3": "South", "B3": 212000, "A4": "Total", "B4": "=SUM(B2:B3)",
    }
    base_cells = {"Revenue": revenue, "Summary": {"A1": "x2", "B1": "=Revenue!B4*2"}}
    base = _sheets(base_cells, {"Revenue": {"B4": 412000}, "Summary": {"B1": 824000}})

    def with_east(total, summary="=Revenue!B5*2", value=462000):
        cells = {k: v for k, v in revenue.items() if not k.endswith("4")}
        cells.update({"A4": "East", "B4": 50000, "A5": "Total", "B5": total})
        cache = {"Summary": {"B1": value * 2}}
        if isinstance(total, str):
            cache["Revenue"] = {"B5": value}
        return _sheets({"Revenue": cells, "Summary": {"A1": "x2", "B1": summary}}, cache)

    deleted = _sheets(
        {
            "Revenue": {"A1": "Region", "B1": "Amount", "A2": "North", "B2": 200000,
                        "A3": "Total", "B3": "=SUM(B2:B2)"},
            "Summary": {"A1": "x2", "B1": "=Revenue!B3*2"},
        },
        {"Revenue": {"B3": 200000}, "Summary": {"B1": 400000}},
    )

    def table(order):
        cells = {"A1": "Name", "B1": "Qty", "C1": "Price", "D1": "Total"}
        cache = {}
        for row, (name, qty, price) in enumerate(order, start=2):
            cells.update({f"A{row}": name, f"B{row}": qty, f"C{row}": price,
                          f"D{row}": f"=B{row}*C{row}"})
            cache[f"D{row}"] = qty * price
        return _sheets({"T": cells}, {"T": cache})

    rows = [("a", 5, 2), ("b", 1, 9), ("c", 3, 4), ("d", 8, 1)]
    columns_before = _sheets(
        {"S": {"A1": "x", "B1": 1, "C1": 2, "D1": "=B1+C1", "A2": "y", "B2": 3, "C2": 4, "D2": "=B2+C2"}},
        {"S": {"D1": 3, "D2": 7}},
    )
    columns_after = _sheets(
        {"S": {"A1": "x", "B1": "n", "C1": 1, "D1": 2, "E1": "=C1+D1",
               "A2": "y", "B2": "n", "C2": 3, "D2": 4, "E2": "=C2+D2"}},
        {"S": {"E1": 3, "E2": 7}},
    )
    error_before = _sheets({"S": {"A1": "x", "B1": "=NA()", "A2": "y", "B2": 1}}, {"S": {"B1": "#N/A"}})
    error_after = _sheets(
        {"S": {"A1": "new", "B1": 5, "A2": "x", "B2": "=NA()", "A3": "y", "B3": 1}},
        {"S": {"B2": "#N/A"}},
    )

    def formula(total, value):
        return _sheets(
            {"Revenue": {**revenue, "B4": total}, "Summary": base_cells["Summary"]},
            {"Revenue": {"B4": value}, "Summary": {"B1": value * 2}},
        )

    def renamed(name, summary):
        return _sheets(
            {name: revenue, "Summary": {"A1": "x2", "B1": summary}},
            {name: {"B4": 412000}, "Summary": {"B1": 824000}},
        )

    def b2(value):
        return _sheets(
            {"Revenue": {**revenue, "B2": value}, "Summary": base_cells["Summary"]},
            {"Revenue": {"B4": 412000}, "Summary": {"B1": 824000}},
        )

    return [
        ("row_inserted", base, with_east("=SUM(B2:B4)"), None),
        ("row_inserted_then_hardcoded", base, with_east(462000), None),
        ("row_inserted_range_not_extended", base, with_east("=SUM(B2:B3)", value=412000), None),
        ("row_inserted_stale_reference", base, with_east("=SUM(B2:B4)", summary="=Revenue!B4*2"), None),
        ("row_inserted_constant", base, with_east("=SUM(B2:B3)+100", value=412100), None),
        ("row_deleted", base, deleted, {"must_be_formula": ["Revenue!B3"]}),
        ("column_inserted", columns_before, columns_after, None),
        ("rows_sorted", table(rows), table([rows[1], rows[2], rows[0], rows[3]]), None),
        # The last row sorted to the top: read as a row inserted above unless the
        # row pushed out at the end counts as gone.
        ("rows_sorted_last_to_top", table(rows), table([rows[3], rows[0], rows[1], rows[2]]), None),
        ("moved_existing_error", error_before, error_after, None),
        ("constant_added", base, formula("=SUM(B2:B3)+5000", 417000), None),
        ("constants_percent", base, formula("=SUM(B2:B3)*(1+10%)", 453200), None),
        ("number_as_text", base, b2("200000"), {"assertions": [{"location": "Revenue!B2", "min_value": 0}]}),
        ("currency_text", base, b2("$200,000"), None),
        ("non_numeric_text", base, b2("n/a"), None),
        ("range_narrowed", base, formula("=SUM(B2:B2)", 200000), None),
        ("range_narrowed_to_one_cell", base, formula("=SUM(B2)", 200000), None),
        ("range_widened", base, formula("=SUM(B1:B3)", 412000), None),
        # openpyxl's insert_rows: cells move, formulas keep their old text.
        ("insert_rows_without_adjusting", base,
         with_east("=SUM(B2:B3)", summary="=Revenue!B4*2", value=250000), None),
        ("sheet_renamed", base, renamed("Sales", "=Sales!B4*2"), None),
        ("sheet_renamed_quoted", base, renamed("Q4 Sales", "='Q4 Sales'!B4*2"), None),
        ("sheet_renamed_reference_left", base, renamed("Sales", "=Revenue!B4*2"), None),
        ("sheet_replaced", base, _sheets(
            {"Other": {"A1": "Notes", "B1": "none"}, "Summary": {"A1": "x2", "B1": 0}}), None),
    ]


def _change_list_cases() -> list[tuple]:
    cl = change_lists
    base = cl.workbook({"Model": cl.model()})
    units = {"B1": 3, "C4": ("=B1*B2", 300), "C6": ("=SUM(C4:C5)", 350)}
    earlier = [[1, "b0", "Set E1 to 1", "Model!E1", "equals", "Model!E1", 1, "done", None]]
    new = [[2, "b1", "Set units to 3", "Model!B1", "equals", "Model!B1", 3, "done", None]]
    checks = [
        [10, "b1", "Tolerance", "Model!B1", "equals", "Model!B1", "2.5 ± 0.6", "", ""],
        [11, "b1", "Tolerance fails", "Model!B1", "equals", "Model!B1", "2.5 +/- 0.1", "", ""],
        [12, "b1", "Range covers", "Model!C6", "range covers", "Model!C6", "C5", "", ""],
        [13, "b1", "Range misses", "Model!C6", "range covers", "Model!C6", "Model!C7", "", ""],
        [14, "b1", "Contains", "Model!C4", "formula contains", "Model!C4", "$b$1", "", ""],
        [15, "b1", "Unknown", "Model!B1", "looks right", "Model!B1", None, "", ""],
        [16, "b1", "No sheet", "Model!B1", "equals", "Nowhere!B1", 3, "", ""],
        [17, "b1", "Too large", "Model!B1", "is formula", "Model!A:A", None, "", ""],
        [18, "b1", "Text", "Model!B3", "equals", "Model!B3", "draft", "", ""],
        [18, "b1", None, None, "is formula", "Model!B1:B2", None, None, None],
        [19, "b1", "No covers", None, "equals", "Model!B1", 3, "", ""],
        [20, "b1", "Shifted", "Model!C4:C6", "formula contains", "Model!C4:C6", "B1", "", ""],
        [21, "b1", "Shifted range", "Model!C6", "range covers", "Model!C4:C6", "C3", "", ""],
        [22, "b1", "Bad text", "Model!C4", "formula contains", "Model!C4:C5", "SUM(", "", ""],
    ]
    examples = ROOT / "docs" / "examples" / "change-list"
    return [
        ("change_list_six", *cl.six_requests(), None),
        (
            "change_list_example",
            (examples / "Forecast - original.xlsx").read_bytes(),
            (examples / "Forecast - edited.xlsx").read_bytes(),
            None,
        ),
        (
            "change_list_earlier",
            cl.workbook({"Model": cl.model(), "AI change list": cl.change_list(earlier)}),
            cl.workbook(
                {"Model": cl.model(**units), "AI change list": cl.change_list(earlier + new)}
            ),
            None,
        ),
        (
            "change_list_no_new",
            cl.workbook({"Model": cl.model(), "AI change list": cl.change_list(earlier)}),
            cl.workbook({"Model": cl.model(B4=9), "AI change list": cl.change_list(earlier)}),
            None,
        ),
        (
            "change_list_removed",
            cl.workbook({"Model": cl.model(), "AI change list": cl.change_list(earlier)}),
            base,
            None,
        ),
        (
            "change_list_two",
            base,
            cl.workbook({"Model": cl.model(), "A": cl.change_list([]), "B": cl.change_list([])}),
            None,
        ),
        (
            "change_list_v2",
            base,
            cl.workbook({"Model": cl.model(), "A": cl.change_list([], marker="change-list v2")}),
            None,
        ),
        (
            "change_list_checks",
            base,
            cl.workbook({"Model": cl.model(**units), "AI change list": cl.change_list(checks)}),
            None,
        ),
        (
            "change_list_no_original",
            None,
            cl.workbook({"Model": cl.model(), "AI change list": cl.change_list(new)}),
            None,
        ),
        ("change_list_provided", base, cl.workbook({"Model": cl.model(**units)}), None,
         change_lists.PROVIDED),
        (
            "change_list_requested_formulas",
            cl.workbook({"Model": cl._totals({"C": "=C10", "D": "=D10", "E": "=E10"})}),
            cl.workbook(
                {
                    "Model": cl._totals({"C": "=C10+C11", "D": "=D10+D11", "E": "=E10+E11"}),
                    "AI change list": cl.change_list(
                        [[1, "b1", "Totals", "Model!C12:D12", "formula contains",
                          "Model!C12:D12", "C11", "done", None],
                         [2, "b1", "Total E", "Model!E12", "formula contains",
                          "Model!E12", "E11", "done", None]]
                    ),
                }
            ),
            None,
        ),
    ]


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
    cases.append(("knock_on_changes", direct_edits.model(), direct_edits.model(b2=110), None))
    cases.append(
        (
            "direct_edits_mixed",
            direct_edits.model(extra={"E5": "note"}),
            direct_edits.model(b2=110, formulas={"D1": "=B1*20"}, extra={"F2": 7}),
            None,
        )
    )
    cases.extend(_change_list_cases())
    cases.extend(
        [
            (
                "calculated_chain",
                calculated.script_saved(calculated.CHAIN),
                calculated.script_saved({**calculated.CHAIN, "B2": 120}),
                {"assertions": [{"location": "Model!C2", "equals": 360}]},
            ),
            (
                "calculated_mixed",
                calculated.script_saved(calculated.FORECAST),
                calculated.script_saved(
                    {
                        **calculated.FORECAST,
                        "C1": "=ROUND(B2,0)",
                        "C2": "=C1*2",
                        "C3": "=B2/0",
                        "D1": "=D2+1",
                        "D2": "=D1+1",
                        "E1": "=B4*3",
                    }
                ),
                None,
            ),
            ("calculated_hardcode", calculated.script_saved(calculated.FORECAST),
             calculated.script_saved({**calculated.FORECAST, "B4": 412000}), None),
        ]
    )
    cases.extend(_reach_cases())
    for seed in range(3):
        # Without 1e17: messages show whole numbers above 2**53 differently.
        model = calculated._random_model(seed, large=False)
        cases.append(
            (f"calculated_random_{seed}", calculated.script_saved(model),
             calculated.script_saved({**model, "A1": 7, "D20": 0.25}), None)
        )
    cases.extend(_subtotal_cases())
    cases.extend(_fee_exception_cases())
    cases.extend(_lint_cases())
    cases.extend(_date_system_cases())
    cases.extend(_masking_cases())
    cases.extend(_rewrite_cases())
    cases.extend(_resaved_cases())
    cases.extend(_inserted_line_cases())
    cases.extend(_moved_formula_cases())
    cases.extend(_repeated_label_cases())
    cases.extend(_moved_column_cases())
    cases.extend(_column_reorder_cases())
    cases.extend(_layout_cases())
    cases.extend(_input_cases())
    cases.extend(_replacement_cases())
    cases.extend(_swap_cases())
    cases.extend(_rescale_cases())
    cases.extend(_lookup_key_cases())
    cases.extend(_new_text_number_cases())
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
    for case_id, original, edited, rules, *provided in cases:
        entry = {"id": case_id, "rules": rules, "artifact": "reports/Q4.xlsx"}
        entry["change_list"] = provided[0] if provided else None
        if original is not None:
            entry["original"] = str(tmp_path / f"{case_id}_original.xlsx")
            Path(entry["original"]).write_bytes(original)
        entry["edited"] = str(tmp_path / f"{case_id}_edited.xlsx")
        Path(entry["edited"]).write_bytes(edited)
        manifest.append(entry)
    return manifest


def _reach_cases() -> list[tuple]:
    """Script-saved workbooks: which uncalculated formulas an edit reaches."""
    cells = {
        "A1": "Revenue", "B1": 100, "B2": 200, "B3": 0.1,
        "C1": "=ROUND(B1,0)",  # uses B1
        "C2": "=C1*2",  # reaches B1 through C1
        "C3": "=MEDIAN(B2:B2)",  # uses only B2
        "C4": "=ROUND(SUM(B:B),0)",  # a whole column
        "C5": '=INDIRECT("B2")',  # inputs unknown
        "C6": "=ROUND(Rate,2)",  # a defined name
        "C7": "=_xlfn.LET(_xlpm.r,B2,_xlpm.r*2)",  # a LET variable is no input
    }

    def book(values, rate="$B$3"):
        workbook = openpyxl.load_workbook(io.BytesIO(calculated.script_saved(values)))
        workbook.defined_names["Rate"] = DefinedName("Rate", attr_text=f"Model!{rate}")
        return _save(workbook)

    return [
        ("reach_nothing_edited", book(cells), book(cells), None),
        ("reach_label_edited", book(cells), book({**cells, "A1": "Net revenue"}), None),
        ("reach_input_edited", book(cells), book({**cells, "B1": 120}), None),
        ("reach_let_input_edited", book(cells), book({**cells, "B2": 250}), None),
        ("reach_name_redirected", book(cells), book(cells, rate="$B$2"), None),
    ]


def _resaved_cases() -> list[tuple]:
    """Workbooks saved again by another app: links, names, ranges, errors."""
    book, links, named = layouts._book, resaved._with_links, resaved._named
    sales, a, b = resaved.SALES, resaved.BOOK_A, resaved.BOOK_B
    swapped = {"S": {"A1": 1, "A2": 2, "B1": "=[2]Data!A1+[1]Data!A1"}}
    cells = {"S": {"A1": 1}}
    deals = {"Deals": {"F6": 1, "F7": 2}, "S": {"B1": "=SUM(Deals!F6:F7)"}}
    addin = {"S": {"A1": 1, "B1": "=MYADDIN(A1)"}}
    cancel = {"S": {"N8": 578867.695196627, "U8": -578867.695196626, "V8": "=N8+U8"}}
    return [
        ("resaved_links_renumbered", links(book(sales, {"S": {"B1": 3}}), [a, b]),
         links(book(swapped, {"S": {"B1": 3}}), [b, a]), None),
        ("resaved_link_repointed", links(book(sales, {"S": {"B1": 3}}), [a, b]),
         links(book(sales, {"S": {"B1": 3}}), [b, a]), None),
        ("resaved_names", named(cells, {"Rate": (None, "S!$A$1"), "Yearly": (None, "Rate*12"),
                                        "Roll": ("S", "Liquids")}),
         named(cells, {"Rate": (None, "s!$a$1"), "Yearly": (None, "rate*13"),
                       "Roll": ("S", "S!Liquids")}), None),
        ("resaved_range_sheet_twice", book(deals, {"S": {"B1": 3}}),
         book({**deals, "S": {"B1": "=SUM(Deals!F6:Deals!F7)"}}, {"S": {"B1": 3}}), None),
        ("resaved_error_changed", book(addin, {"S": {"B1": "#VALUE!"}}),
         book(addin, {"S": {"B1": "#NAME?"}}), None),
        ("resaved_sum_cancels", book(cancel, {"S": {"V8": 0}}), book(cancel, {"S": {"V8": 0}}), None),
    ]


def _rewrite_cases() -> list[tuple]:
    """Full rewrites (review) and small edits (blocking), and a deleted row."""
    def book(formula):
        workbook = openpyxl.Workbook()
        model = workbook.active
        model.title = "Model"
        for row in range(1, 31):
            for col in "ABCDEF":
                model[f"{col}{row}"] = row
        model["Z1"] = formula
        for name in ("Inputs", "Params"):
            workbook.create_sheet(name)["B3"] = 0.1
        return _save(workbook)

    pairs = [(old, new) for old, new in rewrites.REWRITES]
    pairs += [(old, new) for old, new, _, _ in rewrites.SMALL_EDITS]
    cases = [(f"rewrite_{index}", book(old), book(new), None) for index, (old, new) in enumerate(pairs)]
    before = {"S": {"A1": "a", "B1": 1, "C1": "=B1*2", "A2": "b", "B2": 2, "C2": "=B2*3"}}
    after = {"S": {"A1": "b", "B1": 2, "C1": "=B1*3"}}
    cases.append(("rewrite_deleted_row", rewrites._book(before, {"S": {"C1": 2, "C2": 6}}),
                  rewrites._book(after, {"S": {"C1": 6}}), None))
    return cases


def _inserted_line_cases() -> list[tuple]:
    """Totals and other ranges next to inserted rows."""
    book = layouts._book
    base, base_cache = layouts.BASE, layouts.BASE_CACHE
    missed, missed_cache = layouts._with_east(total="=SUM(B2:B3)", total_value=412000)
    elsewhere, elsewhere_cache = layouts._with_east()
    elsewhere["Summary"].update({"A2": "First two", "B2": "=SUM(Revenue!B2:B3)"})
    elsewhere_cache["Summary"]["B2"] = 412000
    base_elsewhere = {**base, "Summary": {**base["Summary"], "A2": "First two",
                                          "B2": "=SUM(Revenue!B2:B3)"}}
    cache_elsewhere = {**base_cache, "Summary": {**base_cache["Summary"], "B2": 412000}}
    plan_before = {"Inputs": {"B3": 0.15}, "Plan": {
        "A1": "Month", "D1": "Amount", **{f"D{r}": 1000 for r in range(2, 14)},
        "A14": "Total", "D14": "=SUM(D2:D13)", "E14": "=D14*(1+Inputs!$B$3)",
    }}
    plan_after = {"Inputs": {"B3": 0.15}, "Plan": {
        "A1": "Month", "D1": "Amount", **{f"D{r}": 500 if r == 5 else 1000 for r in range(2, 15)},
        "A5": "New line", "A15": "Total", "D15": "=SUM(D2:D14)",
        "E15": "=D15*(1+Inputs!$B$3)",
    }}
    return [
        ("inserted_total_missed", book(base, base_cache), book(missed, missed_cache), None),
        ("inserted_range_elsewhere", book(base_elsewhere, cache_elsewhere),
         book(elsewhere, elsewhere_cache), None),
        ("inserted_beside_row_totals",
         book(layouts.ROW_TOTALS_BEFORE, layouts.ROW_TOTALS_BEFORE_CACHE),
         book(layouts.ROW_TOTALS_AFTER, layouts.ROW_TOTALS_AFTER_CACHE), None),
        ("inserted_moved_and_expanded_formulas",
         book(plan_before, {"Plan": {"D14": 12000, "E14": 13800}}),
         book(plan_after, {"Plan": {"D15": 12500, "E15": 14375}}), None),
    ]


def _moved_formula_cases() -> list[tuple]:
    """Correct edits that move formulas, and the mistakes that look like them."""
    book = layouts._book

    def pair(name, before_after, cached_after=None):
        before, after = before_after
        return (name, book(before), book(after, cached_after), None)

    changed_line = moved.side_table()
    changed_line[1]["Deal"]["B6"] = "=H6*2"
    forecast_zero = moved.extended_forecast(new_sale=False)
    forecast_left = moved.extended_forecast(old_sale=1500)
    deleted_label = moved.rebuilt_block()
    deleted_label[1]["Plan"]["A12"] = "vs target"
    return [
        pair("moved_assumption_labels", moved.assumption_labels()),
        pair("moved_side_table", moved.side_table()),
        pair("moved_rebuilt_block", moved.rebuilt_block()),
        pair("moved_extended_forecast", moved.extended_forecast()),
        pair("moved_forecast_not_moved", forecast_zero),
        pair("moved_forecast_number_left", forecast_left),
        pair("moved_label_kept", deleted_label),
        pair("moved_stale_label", moved.stale_label()),
        pair("moved_side_table_one_left", (moved.side_table()[0], moved.integration_above("=B6"))),
        pair("moved_side_table_both", (moved.side_table()[0], moved.integration_above("=B7"))),
        pair("moved_side_table_changed_line", changed_line),
    ]


def _moved_column_cases() -> list[tuple]:
    """Formulas that seem to move into a new column, with and without a
    reference that ties them to their period."""
    import test_moved_columns as columns

    book = layouts._book
    return [
        (f"column_{name}", book(before), book(after), None)
        for name, (before, after) in (
            ("fixed_alone", columns.fixed_alone()),
            ("fixed_with_sibling", columns.fixed_with_sibling()),
            ("fixed_sibling_elsewhere", columns.fixed_sibling_elsewhere()),
            ("fixed_siblings_only", columns.fixed_siblings_only()),
            ("mixed_reference", columns.mixed_reference()),
        )
    ]


def _repeated_label_cases() -> list[tuple]:
    """Stale references among repeated row labels, and long row labels."""
    book = layouts._book

    def pair(name, before_after):
        before, after = before_after
        return (name, book(before), book(after), None)

    unit_rows = [("Payroll", 900), ("Software", 40), ("Rent", 300), ("Travel", 70)]

    def unit(rows):
        cells = {"A1": "Account", "C1": "Amount", "E2": "Rent", "F2": "=C4"}
        for r, (name, amount) in enumerate(rows, start=2):
            cells[f"A{r}"], cells[f"B{r}"], cells[f"C{r}"] = name, "USD", amount
        return {"Costs": cells}

    long_before, _ = repeated.long_label_side_table()
    _, long_moved = repeated.long_label_side_table()
    for i, name in enumerate(["Acquirer", "Target", "Interest", "Integration", repeated.LONG]):
        long_moved["Deal"][f"A{3 + i}"] = name
        long_moved["Deal"][f"B{3 + i}"] = f"=H{3 + i}*1"
        long_moved["Deal"][f"H{3 + i}"] = 100 * (i + 1)
    return [
        pair("repeated_loans", repeated.loans()),
        pair("repeated_equal_loans", repeated.loans(balances=(400,) * 5, new_balance=400)),
        pair("repeated_totals", repeated.repeated_totals()),
        pair("repeated_unit", (unit(unit_rows), unit([unit_rows[0], ("Insurance", 55), *unit_rows[1:]]))),
        pair("long_label_in_place", repeated.long_label_side_table()),
        pair("long_label_moved", (long_before, long_moved)),
    ]


def _column_reorder_cases() -> list[tuple]:
    def book(swapped):
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = "S"
        for ref, value in {
            "A1": "Input",
            "B1": "Other" if swapped else "TaxRate",
            "C1": "TaxRate" if swapped else "Other",
            "B2": 0.2 if swapped else 0.3,
            "C2": 0.3 if swapped else 0.2,
            **({"C3": "=C2*2"} if swapped else {"B3": "=B2*2"}),
            "D2": "=C2*100" if swapped else "=B2*100",
            "E2": "=B2*2" if swapped else "=C2*2",
            "F2": "=TaxRate*100",
        }.items():
            sheet[ref] = value
        rate = "$C$2" if swapped else "$B$2"
        workbook.defined_names["TaxRate"] = DefinedName("TaxRate", attr_text=f"S!{rate}")
        return _save(workbook)

    def sheets(cells: dict) -> bytes:
        workbook = openpyxl.Workbook()
        workbook.remove(workbook.active)
        for name, values in cells.items():
            sheet = workbook.create_sheet(name)
            for ref, value in values.items():
                sheet[ref] = value
        return _save(workbook)

    label_value = alignment._label_value_books()
    return [
        ("excel_columns_swapped", book(False), book(True), None),
        # A lookup table's key and returned columns moved past each other
        # (lookup_columns_reordered), and two columns it doesn't read.
        ("lookup_columns_reordered", sheets(alignment._lookup_book()),
         sheets(alignment._lookup_book(("A", "B"))), None),
        ("lookup_other_columns_reordered", sheets(alignment._lookup_book()),
         sheets(alignment._lookup_book(("C", "D"))), None),
        ("label_and_value_columns_swapped", sheets(label_value[0]), sheets(label_value[1]), None),
        ("year_columns_swapped", sheets(alignment._year_book(False)), sheets(alignment._year_book(True)), None),
    ]


def _masking_cases() -> list[tuple]:
    """Formulas changed to hide errors or to match lookups approximately."""
    base, book = masking.BASE, masking._book
    edits = {
        "masking_iferror": {"C2": "=IFERROR(B3/B2-1,0)"},
        "masking_ifna_text": {"C2": '=_xlfn.IFNA(B3/B2-1,"n/a")'},
        "masking_two": {"C2": "=IFERROR(B3/B2-1,0)+IFERROR(B2/B3,)"},
        "masking_match_approximate": {"C3": '=INDEX(B2:B3,MATCH("South",A2:A3,1))'},
        "masking_both": {
            "C2": '=IFERROR(B3/B2-1,"")',
            "C3": '=INDEX(B2:B3,MATCH("South",A2:A3))',
            "D2": '=_xlfn.XLOOKUP("North",A2:A3,B2:B3,,-1)',
        },
    }
    with_lookup = {**base, "D2": '=_xlfn.XLOOKUP("North",A2:A3,B2:B3)'}
    return [(name, book(with_lookup), book({**with_lookup, **cells}), None)
            for name, cells in edits.items()] + [
        ("masking_xlookup_not_found", book(with_lookup),
         book({**with_lookup, "D2": '=_xlfn.XLOOKUP("North",A2:A3,B2:B3,0)'}), None),
    ]


def _date_system_cases() -> list[tuple]:
    """Lookups over date-formatted and plain keys, in both date systems."""
    import test_lookup_date_systems as dates

    cases = []
    for epoch, calendar in dates.EPOCHS.items():
        for name, (keys, others, formula, _) in dates.CASES.items():
            cases.append((f"dates_{epoch}_{name}", dates.book(keys, others, None, calendar),
                          dates.book(keys, others, formula, calendar), None))
    # date1904="on": openpyxl reads any value but false/f/0 as true.
    keys, others, formula, _ = dates.CASES["vlookup"]

    def on(data: bytes) -> bytes:
        source, out = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO()
        with zipfile.ZipFile(out, "w") as target:
            for item in source.infolist():
                body = source.read(item.filename)
                if item.filename == "xl/workbook.xml":
                    body = body.replace(b'date1904="1"', b'date1904="on"')
                target.writestr(item, body)
        return out.getvalue()

    cases.append(("dates_1904_on", on(dates.book(keys, others, None, dates.EPOCHS["1904"])),
                  on(dates.book(keys, others, formula, dates.EPOCHS["1904"])), None))
    return cases


def _lint_cases() -> list[tuple]:
    """Lint rules inside the audit: problems the edit added fail, older ones don't."""
    book = subtotals.workbook
    sales = {"A2": "North", "A3": "South", "A4": "North", "A5": "West",
             "B2": 10, "B3": 20, "B4": 30, "B5": 40, "D2": '=SUMIFS(B2:B5,A2:A5,"North")',
             "F2": "a", "F3": "b", "F4": "c", "G2": 1, "G3": 2, "G4": 3, "D3": '=VLOOKUP("b",F2:G4,2)',
             "H2": 1, "H3": 2, "H4": 3, "H5": 4, "H6": 5, "H7": 6}
    broken = {**sales, "D2": '=SUMIFS(B3:B6,A2:A5,"North")'}
    return [
        ("lint_range_added", book(sales), book(broken), None),
        ("lint_range_existing", book(broken), book({**broken, "B2": 15}), None),
        ("lint_lookup_unsorted_added", book(sales), book({**sales, "F2": "b", "F3": "a"}), None),
        ("lint_number_as_text", book(sales), book({**sales, "H4": "3"}), None),
        ("lint_number_as_text_new", book(sales), book({**sales, "H8": "7", "H9": 8}), None),
        *_evidence_cases(),
    ]


def _evidence_cases() -> list[tuple]:
    """Lint findings at the same place that got worse, changed, moved or stayed
    as they were (test_lint.EVIDENCE_PAIRS)."""
    return [
        (f"lint_evidence_{name}", lint_cases._bytes(before), lint_cases._bytes(after), None)
        for name, (before, after, _, _) in lint_cases.EVIDENCE_PAIRS.items()
    ]


def _fee_exception_cases() -> list[tuple]:
    """A fee typed over the rate by an edit: compare still fails it."""
    from test_neighbours import _fees

    return [
        ("anchored_edit", _fees(), _fees("=$B4*$F$1"), None),
        ("fee_waived_by_an_edit", _fees(), _fees("=B4*0"), None),
        ("fee_fixed_by_an_edit", _fees(), _fees("=B4*0.05"), None),
    ]


def _subtotal_cases() -> list[tuple]:
    """Totals that count a subtotal and the cells it adds up."""
    costs, book = subtotals.COSTS, subtotals.workbook
    lines = {**costs, "B5": 0, "B8": 0, "B10": "=SUM(B2:B8)"}
    summed = {**costs, "B5": "=SUBTOTAL(9,B2:B4)", "B8": "=SUBTOTAL(109,B6:B7)"}
    return [
        ("subtotal_two_blocks_half", book(costs), book({**costs, "B10": "=SUM(B2:B8)/2"}), None),
        ("subtotal_scaled", book(costs), book({**costs, "D10": "=C1*(SUM(B2:B6)-B5)"}), None),
        ("single_input_sum", book(lines), book({**lines, "B5": "=SUM(B4)"}), None),
        ("subtotal_new_total", book(costs), book({**costs, "D10": "=SUM(B:B)"}), None),
        ("subtotal_total_changed", book(costs), book({**costs, "B10": "=SUM(B2:B5)+B8"}), None),
        ("subtotal_added_inside", book(lines), book({**lines, "B5": "=SUM(B2:B4)"}), None),
        ("cell_added_twice", book(costs), book({**costs, "D10": "=B2+B3+B4+B3"}), None),
        ("cell_added_twice_through_subtotal", book(costs), book({**costs, "D10": "=B5+B3+B4"}), None),
        ("cell_added_twice_existing", book({**costs, "D10": "=SUM(B6:B7,B7)"}),
         book({**costs, "D10": "=SUM(B6:B7,B7)", "B2": 120}), None),
        ("subtotal_existing", book({**costs, "B10": "=SUM(B2:B8)"}),
         book({**costs, "B10": "=SUM(B2:B8)", "B2": 120}), None),
        ("subtotal_many", book({f"B{r}": (f"=SUM(B{r - 2}:B{r - 1})" if r % 3 == 1 else r) for r in range(2, 17)}),
         book({**{f"B{r}": (f"=SUM(B{r - 2}:B{r - 1})" if r % 3 == 1 else r) for r in range(2, 17)},
               "D1": "=SUM(B2:B16)"}), None),
        ("subtotal_of_subtotals", book(summed),
         book({**summed, "B10": "=SUBTOTAL(9,B2:B8)", "D10": "=SUM(B2:B8)"}), None),
        *(
            (f"subtotal_taken_out_{index}", book(subtotals.BLOCK), book({**subtotals.BLOCK, "D2": total}), None)
            for index, total in enumerate([
                "=SUM(B2:B4,B5)", "=B5+SUM(B2:B4)", "=SUM(B2:B5)-SUM(B2:B4)",
                "=SUM(B2:B5)/2", "=SUM(B2:B5)-B5+SUM(B2:B4)",
                "=SUM(B2:B5)-(B5)", "=SUM(B2:B5)-SUM(B5)", "=ROUND(SUM(B2:B5)-B5,2)",
                "=(SUM(B2:B5)-B5)/1000", '=IF(A1="",SUM(B2:B5)-B5,0)', "=ROUND(SUM(B2:B5),2)",
                "=SUM(B2:B5)-ABS(B5)", "=(SUM(B2:B5)-B5)/C1",
            ])
        ),
    ]


def _python(case: dict) -> dict:
    original = read_workbook(case["original"]) if case.get("original") else None
    edited = read_workbook(case["edited"])
    report = audit(
        original,
        edited,
        case["rules"],
        artifact=case["artifact"],
        change_list=case.get("change_list"),
    )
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
    assert len(results) >= 31
    kinds = {f["kind"] for _, python, _ in results for f in python["report"]["findings"]}
    assert {
        "rows_inserted", "rows_deleted", "columns_inserted", "range_not_extended",
        "constant_added", "number_stored_as_text", "existing_error",
        "references_not_updated", "range_narrowed", "sheet_renamed",
        "name_redirected", "name_removed", "name_added", "result_out_of_date",
        "reference_replaced", "limit_added", "subtotal_counted_twice",
        "existing_subtotal_counted_twice", "cell_counted_twice", "error_hidden", "lookup_made_approximate",
        "formula_deleted",
        "total_misses_inserted",
    } <= kinds
    assert any("moved_from" in f for _, p, _ in results for f in p["report"]["findings"])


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


def test_javascript_compares_lint_findings_by_what_they_show(results):
    """Not only the same as Python: right. Each pair's outcome and lint findings
    as test_lint.EVIDENCE_PAIRS expects them."""
    wrong = []
    for case, _, javascript in results:
        name = case["id"].removeprefix("lint_evidence_")
        if name == case["id"] or "error" in javascript:
            continue
        _, _, outcome, expected = lint_cases.EVIDENCE_PAIRS[name]
        report = javascript["report"]
        found = [(f["code"], f["location"], f["severity"]) for f in report["findings"] if f.get("code")]
        if (report["outcome"], found) != (outcome, expected):
            wrong.append(f"{name}: {report['outcome']} {found}, expected {outcome} {expected}")
    assert not wrong, "\n".join(wrong)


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
