"""ERR005 compares lookup keys by the numbers Excel stores, in either date system.

A date-formatted key is read as a date; its sort key must be the serial the
file holds, counted from the workbook's own epoch (1899-12-30, or 1904-01-01
in the 1904 date system), so formatting a key as a date never changes whether
the keys are in order.
"""

import io
import re
import zipfile

import openpyxl
import pytest
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900

from attestory.core import audit_files, read_workbook
from attestory.core.lint import lint

DATE, DATE_TIME, GENERAL = "yyyy-mm-dd", "yyyy-mm-dd hh:mm", "General"
EPOCHS = {"1900": CALENDAR_WINDOWS_1900, "1904": CALENDAR_MAC_1904}
COLUMN = {"B1": 10, "B2": 20}
ROW = {"A2": 10, "B2": 20}
VLOOKUP = "=VLOOKUP(40002,A1:B2,2,TRUE)"

# name: ({key cell: (number stored, number format)}, other cells, D1, unsorted)
CASES = {
    "vlookup": ({"A1": (40000, DATE), "A2": (40001, GENERAL)}, COLUMN, VLOOKUP, False),
    "vlookup_date_on_the_other_key": (
        {"A1": (40000, GENERAL), "A2": (40001, DATE)}, COLUMN, VLOOKUP, False
    ),
    "hlookup": (
        {"A1": (40000, DATE), "B1": (40001, GENERAL)}, ROW, "=HLOOKUP(40002,A1:B2,2,TRUE)", False
    ),
    "lookup": ({"A1": (40000, DATE), "A2": (40001, GENERAL)}, COLUMN, "=LOOKUP(40002,A1:A2,B1:B2)", False),
    "match_ascending": ({"A1": (40000, DATE), "A2": (40001, GENERAL)}, COLUMN, "=MATCH(40002,A1:A2,1)", False),
    "match_descending": ({"A1": (40001, DATE), "A2": (40000, GENERAL)}, COLUMN, "=MATCH(39999,A1:A2,-1)", False),
    "match_descending_date_on_the_other_key": (
        {"A1": (40001, GENERAL), "A2": (40000, DATE)}, COLUMN, "=MATCH(39999,A1:A2,-1)", False
    ),
    "times_of_day": ({"A1": (40000.25, DATE_TIME), "A2": (40000.5, GENERAL)}, COLUMN, VLOOKUP, False),
    # Genuinely out of order.
    "unsorted_vlookup": ({"A1": (40001, DATE), "A2": (40000, GENERAL)}, COLUMN, VLOOKUP, True),
    "unsorted_date_on_the_other_key": ({"A1": (40001, GENERAL), "A2": (40000, DATE)}, COLUMN, VLOOKUP, True),
    "unsorted_hlookup": (
        {"A1": (40001, DATE), "B1": (40000, GENERAL)}, ROW, "=HLOOKUP(40002,A1:B2,2,TRUE)", True
    ),
    "unsorted_lookup": ({"A1": (40001, DATE), "A2": (40000, GENERAL)}, COLUMN, "=LOOKUP(40002,A1:A2,B1:B2)", True),
    "unsorted_match_ascending": ({"A1": (40001, DATE), "A2": (40000, GENERAL)}, COLUMN, "=MATCH(40002,A1:A2,1)", True),
    "unsorted_match_descending": (
        {"A1": (40000, DATE), "A2": (40001, GENERAL)}, COLUMN, "=MATCH(39999,A1:A2,-1)", True
    ),
    "unsorted_times_of_day": ({"A1": (40000.75, DATE_TIME), "A2": (40000.5, GENERAL)}, COLUMN, VLOOKUP, True),
}


def book(keys, others, formula, epoch, formatted=True) -> bytes:
    workbook = openpyxl.Workbook()
    workbook.epoch = epoch
    sheet = workbook.active
    sheet.title = "Data"
    for ref, (number, number_format) in keys.items():
        sheet[ref] = number
        sheet[ref].number_format = number_format if formatted else GENERAL
    for ref, value in others.items():
        sheet[ref] = value
    if formula:
        sheet["D1"] = formula
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def stored(data: bytes) -> tuple[bool, dict[str, float]]:
    """The workbook's date system and the numbers its cells hold, read from
    the XML itself (not through openpyxl's date conversion)."""
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        workbook = package.read("xl/workbook.xml").decode()
        sheet = package.read("xl/worksheets/sheet1.xml").decode()
    numbers = {ref: float(v) for ref, v in re.findall(r'<c r="([A-Z]+\d+)"[^>]*><v>([^<]*)</v>', sheet)}
    return 'date1904="1"' in workbook, numbers


def unsorted(data: bytes, original: bytes) -> tuple[bool, bool]:
    """(lint finds ERR005, compare finds the lookup added on unsorted data)."""
    linted = lint(read_workbook(data), select=["ERR005"]).findings
    compared = audit_files(original, data).findings
    return (
        any(f.code == "ERR005" for f in linted),
        any(f.kind == "lookup_on_unsorted_data" for f in compared),
    )


@pytest.mark.parametrize("epoch", EPOCHS)
@pytest.mark.parametrize("name", CASES)
def test_lookup_keys_sort_by_the_stored_number(epoch, name):
    keys, others, formula, expected = CASES[name]
    data = book(keys, others, formula, EPOCHS[epoch])
    is1904, numbers = stored(data)
    assert is1904 == (epoch == "1904")
    assert {ref: numbers[ref] for ref in keys} == {ref: number for ref, (number, _) in keys.items()}

    original = book(keys, others, None, EPOCHS[epoch])
    assert unsorted(data, original) == (expected, expected)
    # Formatting alone doesn't change the verdict.
    plain = book(keys, others, formula, EPOCHS[epoch], formatted=False)
    assert unsorted(plain, book(keys, others, None, EPOCHS[epoch], formatted=False)) == (expected, expected)


def test_the_reader_records_the_date_system():
    for epoch, is1904 in ((CALENDAR_WINDOWS_1900, False), (CALENDAR_MAC_1904, True)):
        snapshot = read_workbook(book({"A1": (40000, DATE)}, {}, None, epoch))
        assert snapshot.date1904 is is1904
        assert snapshot.to_dict()["date1904"] is is1904
        assert type(snapshot).from_dict(snapshot.to_dict()).date1904 is is1904
    # The same number reads as dates four years and a day apart.
    assert read_workbook(book({"A1": (40000, DATE)}, {}, None, CALENDAR_WINDOWS_1900)).cells[
        "Data!A1"
    ].value == "2009-07-06T00:00:00"
    assert read_workbook(book({"A1": (40000, DATE)}, {}, None, CALENDAR_MAC_1904)).cells[
        "Data!A1"
    ].value == "2013-07-07T00:00:00"


def test_early_1900_serials_keep_their_number():
    # openpyxl reads serials below 60 (before Excel's 29 February 1900) a day
    # later; the sort key takes that day back: 59 is before 59.5.
    keys = {"A1": (59, DATE), "A2": (59.5, GENERAL)}
    data = book(keys, COLUMN, "=VLOOKUP(60,A1:B2,2,TRUE)", CALENDAR_WINDOWS_1900)
    assert unsorted(data, book(keys, COLUMN, None, CALENDAR_WINDOWS_1900)) == (False, False)
    swapped = {"A1": (59.5, GENERAL), "A2": (59, DATE)}
    data = book(swapped, COLUMN, "=VLOOKUP(60,A1:B2,2,TRUE)", CALENDAR_WINDOWS_1900)
    assert unsorted(data, book(swapped, COLUMN, None, CALENDAR_WINDOWS_1900)) == (True, True)
