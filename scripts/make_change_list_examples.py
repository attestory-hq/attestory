"""Write the example workbooks for docs/CHANGE_LIST.md.

docs/examples/change-list/Forecast - original.xlsx  the model before the edit
docs/examples/change-list/Forecast - edited.xlsx    after an AI edit, with its change list

In the edited file:
  1 Raise 2027 growth to 6%                  done
  2 Make EBITDA a formula for 2026-2030      done wrong (2029 typed in)
  3 Include Other income in the total        not done
  Inputs!B5 (tax rate)                       edited without a request

Formula results are saved in the files as Excel saves them, so checkers can
read them without recalculating. Run: python scripts/make_change_list_examples.py
"""

import io
import re
import zipfile
from pathlib import Path

import openpyxl
from openpyxl.styles import Font

OUT = Path(__file__).resolve().parents[1] / "docs" / "examples" / "change-list"
YEARS = ["C", "D", "E", "F", "G"]  # 2026-2030
MARGIN = 0.2


def _model(*, growth: float, tax: float, ebitda: dict[str, object], change_list: bool):
    book = openpyxl.Workbook()
    inputs = book.active
    inputs.title = "Inputs"
    for ref, value in {
        "A3": "Revenue 2026",
        "B3": 1_000_000,
        "A4": "Growth from 2027",
        "B4": growth,
        "A5": "Tax rate",
        "B5": tax,
        "A6": "EBITDA margin",
        "B6": MARGIN,
    }.items():
        inputs[ref] = value
    inputs["B4"].number_format = inputs["B5"].number_format = "0%"
    inputs["B6"].number_format = "0%"

    model = book.create_sheet("Model")
    model["A4"] = "Year"
    model["A5"] = "Revenue"
    model["A8"] = "EBITDA"
    model["A11"] = "Other income"
    model["A12"] = "Total income"
    model["A13"] = "Tax"
    results = {}
    revenue = 1_000_000.0
    for index, col in enumerate(YEARS):
        model[f"{col}4"] = 2026 + index
        if index == 0:
            model[f"{col}5"] = "=Inputs!$B$3"
        else:
            prev = YEARS[index - 1]
            model[f"{col}5"] = f"={prev}5*(1+Inputs!$B$4)"
            revenue *= 1 + growth
        results[f"{col}5"] = revenue
        typed = ebitda.get(col)
        if typed is None:
            model[f"{col}8"] = f"={col}5*Inputs!$B$6"
            ebitda_value = revenue * MARGIN
            results[f"{col}8"] = ebitda_value
        else:
            model[f"{col}8"] = typed
            ebitda_value = typed
        model[f"{col}11"] = 25_000
        model[f"{col}12"] = f"={col}8"
        results[f"{col}12"] = ebitda_value
        model[f"{col}13"] = f"={col}12*Inputs!$B$5"
        results[f"{col}13"] = ebitda_value * tax

    if change_list:
        sheet = book.create_sheet("AI change list")
        sheet["A1"] = "change-list v1"
        sheet["B1"] = (
            "Lists the changes requested from an AI tool and what it says it did. "
            "Checked by tools such as Attestory."
        )
        headers = [
            "ID", "Batch", "Request", "Covers", "Check", "Check cell",
            "Expected", "Status", "Note",
        ]
        rows = [
            [1, "2026-12-03 14:05", "Raise 2027 growth to 6%", "Inputs!B4",
             "equals", "Inputs!B4", 0.06, "done", None],
            [2, "2026-12-03 14:05", "Make EBITDA a formula for 2026-2030",
             "Model!C8:G8", "is formula", "Model!C8:G8", None, "done", None],
            [3, "2026-12-03 14:05", "Include Other income in the total",
             "Model!C12:G12", "formula contains", "Model!C12", "C11", "not done",
             "Waiting for the Other income source."],
        ]
        for col, header in enumerate(headers, start=1):
            sheet.cell(row=2, column=col, value=header).font = Font(bold=True)
        for row_index, row in enumerate(rows, start=3):
            for col, value in enumerate(row, start=1):
                sheet.cell(row=row_index, column=col, value=value)
    return book, results


def _with_results(book, results: dict[str, float]) -> bytes:
    """Save, then write the formula results into the Model sheet, as Excel does."""
    buffer = io.BytesIO()
    book.save(buffer)
    part = f"xl/worksheets/sheet{book.sheetnames.index('Model') + 1}.xml"
    source = zipfile.ZipFile(io.BytesIO(buffer.getvalue()))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == part:
                text = contents.decode("utf-8")
                for ref, value in results.items():
                    text, count = re.subn(
                        rf'<c r="{ref}"([^>]*)>(<f>.*?</f>)(<v>.*?</v>|<v\s*/>)?</c>',
                        rf'<c r="{ref}"\1>\2<v>{value!r}</v></c>',
                        text,
                    )
                    assert count == 1, ref
                contents = text.encode("utf-8")
            target.writestr(item, contents)
    return output.getvalue()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    typed = {col: 200_000 + 10_000 * index for index, col in enumerate(YEARS)}
    original, results = _model(growth=0.05, tax=0.25, ebitda=typed, change_list=False)
    (OUT / "Forecast - original.xlsx").write_bytes(_with_results(original, results))
    # The AI made EBITDA a formula except 2029 (F8, typed in), raised growth,
    # changed the tax rate without a request, and didn't touch the total.
    edited, results = _model(
        growth=0.06, tax=0.21, ebitda={"F": 250_000}, change_list=True
    )
    (OUT / "Forecast - edited.xlsx").write_bytes(_with_results(edited, results))
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
