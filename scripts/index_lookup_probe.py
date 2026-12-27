"""Create an offline INDEX loop probe for manual testing in Excel."""
from pathlib import Path

import xlsxwriter


def build(path):
    with xlsxwriter.Workbook(path) as book:
        sheet = book.add_worksheet("Input")
        sheet.set_column("A:A", 18)
        sheet.set_column("B:C", 14)
        sheet.set_column("D:D", 72)
        header = book.add_format({"bold": True, "bg_color": "#173633", "font_color": "white"})
        entry = book.add_format({"bold": True, "bg_color": "#EDFA72"})
        for row, labels in [(0, ["Key", "Amount", "", "INDEX lookup test"]),
                            (5, ["Lookup key", "Result", "Factor", "Change only A7 to test the loop"]),
                            (9, ["Group", "Total", "", "Expected results with key 1"])]:
            sheet.write_row(row, 0, labels, header)
        sheet.write_row("A2", [1, 10])
        sheet.write_row("A3", [2, 20])
        sheet.write_number("A4", 3)
        sheet.write_formula("B4", "=SUMPRODUCT((B11:B12)*(A11:A12=A4))", None, 20)
        sheet.write_number("A7", 1, entry)
        sheet.write_formula("B7", "=INDEX(B2:B4,MATCH(A7,A2:A4,0))*C7", None, 20)
        sheet.write_number("C7", 2)
        sheet.write_row("A8", [2, 5, 1])
        sheet.write_number("A11", 3)
        sheet.write_formula("B11", "=SUMPRODUCT((B7:B8)*(A7:A8<>2))", None, 20)
        sheet.write_row("A12", [4, 7])
        sheet.write("D2", "Open alone with iterative calculation off. Check for circular references.")
        sheet.write("D3", "Recalculate. B4, B7 and B11 should all show 20.")
        sheet.write("D4", "The lookup range contains B4, but key 1 selects B2.")
        sheet.write("D7", "Then enter 3 in A7. This selects B4 and creates a real loop.")
        sheet.write("D8", "Check for a warning again. Close without saving.")
        sheet.write("D11", "B4 → B11 → B7 → B2 (key 1) or B4 (key 3)")


if __name__ == "__main__":
    build(Path.cwd() / "INDEX-lookup-probe.xlsx")
