"""Sample workbooks for `attestory demo` and the browser checker.

Needs only openpyxl, so scripts/build_web.py can use it without the CLI.

- ``sales_workbook()``: a sales list with a total whose SUMIFS ranges start a
  row apart (ERR001), saved with its result as Excel would save it; with
  ``fixed=True``, the same total with the ranges lined up.
- ``forecast_workbook()``: a small forecast before an edit, or after an edit
  that replaced its total's formula with the number it showed.
"""

from __future__ import annotations

import io
import re
import zipfile

import openpyxl

SALES = [
    ("North", 1200), ("South", 900), ("North", 1500), ("East", 700),
    ("South", 1100), ("North", 1300), ("East", 800), ("North", 1600),
]
# The total, as written by mistake (the amounts start one row lower than the
# regions) and as fixed.
SALES_TOTAL = '=SUMIFS(B3:B10,A2:A9,"North")'
SALES_TOTAL_FIXED = '=SUMIFS(B2:B9,A2:A9,"North")'


def _north_total(fixed: bool) -> int:
    """The result Excel saves for the total."""
    amounts = [amount for _, amount in SALES]
    paired = amounts if fixed else [*amounts[1:], 0]  # B10 is empty
    return sum(amount for (region, _), amount in zip(SALES, paired, strict=True) if region == "North")


def sales_workbook(*, fixed: bool = False) -> bytes:
    """The sales sample: one ERR001 finding, or none when ``fixed``."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Sales"
    sheet["A1"], sheet["B1"] = "Region", "Amount"
    for row, (region, amount) in enumerate(SALES, start=2):
        sheet[f"A{row}"], sheet[f"B{row}"] = region, amount
    sheet["D2"] = "North total"
    sheet["E2"] = SALES_TOTAL_FIXED if fixed else SALES_TOTAL
    buffer = io.BytesIO()
    book.save(buffer)
    return _repeatable(
        _with_result(buffer.getvalue(), "xl/worksheets/sheet1.xml", "E2", _north_total(fixed))
    )


def forecast_workbook(*, typed_total: bool = False) -> bytes:
    """A forecast whose total is =SUM(B2:B3), or the number it shows."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    sheet["A1"], sheet["B1"] = "Segment", "Revenue"
    sheet["A2"], sheet["B2"] = "Enterprise", 250000
    sheet["A3"], sheet["B3"] = "Mid-Market", 162000
    sheet["A4"], sheet["B4"] = "Total", 412000 if typed_total else "=SUM(B2:B3)"
    buffer = io.BytesIO()
    book.save(buffer)
    return _repeatable(buffer.getvalue())


_SAVED = (2026, 1, 1, 0, 0, 0)
_TIMESTAMP = re.compile(rb"(<dcterms:(?:created|modified)[^>]*>)[^<]*(</dcterms:)")


def _repeatable(data: bytes) -> bytes:
    """The same bytes every time: openpyxl stamps the zip entries and the
    document's created and modified dates with the time it saves."""
    source = zipfile.ZipFile(io.BytesIO(data))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == "docProps/core.xml":
                contents = _TIMESTAMP.sub(rb"\g<1>2026-01-01T00:00:00Z\g<2>", contents)
            fixed = zipfile.ZipInfo(item.filename, date_time=_SAVED)
            fixed.compress_type = zipfile.ZIP_DEFLATED
            fixed.external_attr = item.external_attr
            target.writestr(fixed, contents)
    return output.getvalue()


def _with_result(data: bytes, part: str, cell: str, value: int) -> bytes:
    """The workbook with a formula's saved result, which openpyxl doesn't write."""
    source = zipfile.ZipFile(io.BytesIO(data))
    output = io.BytesIO()
    pattern = re.compile(
        rf'(<c r="{cell}"[^>]*>)(<f>.*?</f>)(?:<v\s*/>|<v>.*?</v>)?(</c>)'.encode()
    )
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == part:
                contents, count = pattern.subn(rb"\1\2<v>" + str(value).encode() + rb"</v>\3", contents)
                if count != 1:
                    raise RuntimeError(f"Couldn't save the result of {cell}.")
            target.writestr(item, contents)
    return output.getvalue()
