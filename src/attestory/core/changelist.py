"""Read a change list (docs/CHANGE_LIST.md) and check requests against an edit.

A change list is a sheet marked ``change-list v1`` in A1 that records what an
editor was asked to change, the cells each request covers, optional checks
and the editor's own status. Nothing here trusts the status: the checks run
against the saved workbook.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.formula.translate import Translator, TranslatorError

from attestory.core.align import (
    CELL_ID,
    DELETED_SUFFIX,
    MAX_COLUMN,
    MAX_ROW,
    formula_tokens,
    parse_reference,
    split_cell_id,
    split_operand,
)
from attestory.core.locations import split_sheet
from attestory.core.messages import show
from attestory.core.workbook import Cell, WorkbookSnapshot

MARKER = re.compile(r"^\s*change-list\s+v(\d+)\s*$", re.IGNORECASE)
COLUMNS = {
    "id": "id",
    "batch": "batch",
    "request": "request",
    "covers": "covers",
    "check": "check",
    "check cell": "check_cell",
    "expected": "expected",
    "status": "status",
    "note": "note",
}
CHECKS = {"equals", "is formula", "formula contains", "range covers"}
# Cells a check reads at most; larger ranges can't be checked.
MAX_CHECK_CELLS = 10_000
_MAX_ROWS = 5_000
_MAX_COLUMNS = 50
_TOLERANCE = re.compile(r"^(.*?)\s*(?:±|\+/-)\s*(.+)$")
_NUMBER = re.compile(r"^[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
_EMPTY = Cell(None, None, None, None, "empty")


class ChangeListError(ValueError):
    """The change list can't be read."""


@dataclass
class RequestCheck:
    check: str
    cell: str
    expected: object = None
    expected_type: str = "empty"


@dataclass
class Request:
    id: str
    batch: str
    request: str
    covers: list[str] = field(default_factory=list)
    checks: list[RequestCheck] = field(default_factory=list)
    status: str = ""
    note: str = ""

    def signature(self) -> tuple:
        return (
            self.id,
            self.batch,
            self.request,
            tuple(self.covers),
            tuple(
                (c.check, c.cell, _text(c.expected, c.expected_type)) for c in self.checks
            ),
        )


@dataclass
class ChangeList:
    sheet: str | None
    requests: list[Request]


# ------------------------------------------------------------------ reading


def _text(value: object, value_type: str | None = None) -> str:
    if value is None or value_type == "empty":
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def marked_sheets(snapshot: WorkbookSnapshot) -> list[tuple[str, int]]:
    """(sheet, version) for every sheet whose A1 holds a change-list marker."""
    found = []
    for sheet in snapshot.sheets:
        cell = snapshot.cells.get(f"{sheet}!A1")
        if cell is None or cell.value_type != "text":
            continue
        match = MARKER.match(str(cell.value))
        if match:
            found.append((sheet, int(match.group(1))))
    return found


def _column_letter(index: int) -> str:
    letters = ""
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def read_change_list(snapshot: WorkbookSnapshot) -> ChangeList | None:
    """The workbook's change list, or None when it has none.

    Raises ChangeListError when a list is present but can't be read.
    """
    marked = marked_sheets(snapshot)
    if not marked:
        return None
    if len(marked) > 1:
        names = ", ".join(sheet for sheet, _ in marked)
        raise ChangeListError(
            f"Several sheets are marked as change lists ({names}); keep only one."
        )
    sheet, version = marked[0]
    if version != 1:
        raise ChangeListError(
            f"The change list on the {sheet} sheet is version {version}; "
            "this version of Attestory reads version 1."
        )

    def cell(column: int, row: int) -> Cell:
        return snapshot.cells.get(f"{sheet}!{_column_letter(column)}{row}", _EMPTY)

    headers: dict[str, int] = {}
    for column in range(1, _MAX_COLUMNS + 1):
        name = _text(cell(column, 2).value, cell(column, 2).value_type).casefold()
        if name in COLUMNS and COLUMNS[name] not in headers:
            headers[COLUMNS[name]] = column
    missing = [name for name in ("id", "request") if name not in headers]
    if missing:
        raise ChangeListError(
            f"The change list on the {sheet} sheet has no "
            f"{' or '.join(name.capitalize() for name in missing)} column in row 2."
        )

    rows = []
    for row in range(3, _MAX_ROWS + 3):
        values = {
            name: cell(column, row) for name, column in headers.items()
        }
        if all(c.value_type == "empty" for c in values.values()):
            break
        rows.append(values)
    return ChangeList(sheet=sheet, requests=_requests(rows))


def _requests(rows: list[dict[str, Cell]]) -> list[Request]:
    requests: dict[tuple[str, str], Request] = {}
    for values in rows:

        def text(name: str, values=values) -> str:
            c = values.get(name, _EMPTY)
            return _text(c.value, c.value_type)

        key = (text("id"), text("batch"))
        request = requests.get(key)
        if request is None:
            request = Request(
                id=key[0],
                batch=key[1],
                request=text("request"),
                covers=_split_covers(text("covers")),
                status=text("status"),
                note=text("note"),
            )
            requests[key] = request
        check = text("check").casefold()
        if check:
            expected = values.get("expected", _EMPTY)
            request.checks.append(
                RequestCheck(
                    check=check,
                    cell=text("check_cell"),
                    expected=expected.value,
                    expected_type=expected.value_type,
                )
            )
    return list(requests.values())


def _split_covers(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def change_list_from_mapping(data: dict) -> ChangeList:
    """A change list given as a mapping (the YAML form in docs/CHANGE_LIST.md)."""
    if not isinstance(data, dict):
        raise ChangeListError("The change list must be a mapping with a requests list.")
    version = data.get("version", 1)
    if version != 1:
        raise ChangeListError(
            f"The change list is version {version}; this version of Attestory reads "
            "version 1."
        )
    items = data.get("requests")
    if not isinstance(items, list):
        raise ChangeListError("The change list has no requests list.")
    requests = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict) or "request" not in item:
            raise ChangeListError(f"Request {index} needs at least a request text.")
        covers = item.get("covers") or []
        if isinstance(covers, str):
            covers = _split_covers(covers)
        checks = []
        for entry in item.get("checks") or []:
            if not isinstance(entry, dict):
                raise ChangeListError(f"Request {index} has a check that isn't a mapping.")
            expected = entry.get("expected")
            checks.append(
                RequestCheck(
                    check=_text(entry.get("check")).casefold(),
                    cell=_text(entry.get("check_cell")),
                    expected=expected,
                    expected_type=_value_type(expected),
                )
            )
        requests.append(
            Request(
                id=_text(item.get("id", index)),
                batch=_text(item.get("batch")),
                request=_text(item.get("request")),
                covers=[_text(part) for part in covers],
                checks=checks,
                status=_text(item.get("status")),
                note=_text(item.get("note")),
            )
        )
    return ChangeList(sheet=None, requests=requests)


def _value_type(value: object) -> str:
    if value is None:
        return "empty"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int | float):
        return "number"
    return "text"


# ------------------------------------------------------------------ areas


@dataclass(frozen=True)
class Area:
    sheet: str  # upper case
    box: tuple[int, int, int, int]  # first column, first row, last column, last row

    def contains(self, other: Area) -> bool:
        a, b = self.box, other.box
        return (
            self.sheet == other.sheet
            and a[0] <= b[0]
            and a[1] <= b[1]
            and b[2] <= a[2]
            and b[3] <= a[3]
        )

    @property
    def size(self) -> int:
        return (self.box[2] - self.box[0] + 1) * (self.box[3] - self.box[1] + 1)


def _column_index(letters: str) -> int:
    value = 0
    for letter in letters:
        value = value * 26 + ord(letter) - 64
    return value


def _box(parsed) -> tuple[int, int, int, int] | None:
    if parsed is None:
        return None
    kind = parsed[0][0]
    if kind == "col":
        cols = [_column_index(match.group(2)) for _, match in parsed]
        return min(cols), 1, max(cols), MAX_ROW
    if kind == "row":
        rows = [int(match.group(2)) for _, match in parsed]
        return 1, min(rows), MAX_COLUMN, max(rows)
    cols = [_column_index(match.group(2)) for _, match in parsed]
    rows = [int(match.group(4)) for _, match in parsed]
    if min(rows) < 1:
        return None
    return min(cols), min(rows), max(cols), max(rows)


def parse_area(reference: str, default_sheet: str | None = None) -> Area | None:
    """'Model!C8:G8' or "'Q4 Plan'!B2" -> Area; None if it isn't one."""
    split = split_operand(reference.strip())
    if split is None:
        return None
    sheet, ref = split
    sheet = sheet or (default_sheet.upper() if default_sheet else None)
    box = _box(parse_reference(ref.strip().upper()))
    if sheet is None or box is None:
        return None
    return Area(sheet, box)


def _location_area(location: str) -> Area | None:
    location = location.removesuffix(DELETED_SUFFIX)
    sheet, _, ref = location.rpartition("!")
    position = split_cell_id(ref) if CELL_ID.match(ref) else None
    if not sheet or position is None:
        return None
    col, row = position
    return Area(sheet.upper(), (col, row, col, row))


def _sheet_names(snapshot: WorkbookSnapshot) -> dict[str, str]:
    return {name.upper(): name for name in snapshot.sheets}


def _locations(area: Area, snapshot: WorkbookSnapshot) -> list[str]:
    sheet = _sheet_names(snapshot).get(area.sheet, area.sheet)
    first_col, first_row, last_col, last_row = area.box
    return [
        f"{sheet}!{_column_letter(col)}{row}"
        for row in range(first_row, last_row + 1)
        for col in range(first_col, last_col + 1)
    ]


# ------------------------------------------------------------------ checks


def _expected_number(check: RequestCheck) -> tuple[float, float] | None:
    """(number, tolerance) when the expected value is numeric."""
    if check.expected_type == "number" and not isinstance(check.expected, bool):
        number = float(check.expected)
        return number, 1e-9 * max(1.0, abs(number))
    if check.expected_type != "text":
        return None
    text = str(check.expected).strip()
    match = _TOLERANCE.match(text)
    base, tolerance = (match.group(1), match.group(2)) if match else (text, None)
    base = base.strip().replace(",", "")
    tolerance = tolerance.strip().replace(",", "") if tolerance is not None else None
    if not _NUMBER.match(base) or (tolerance is not None and not _NUMBER.match(tolerance)):
        return None
    number = float(base)
    allowed = abs(float(tolerance)) if tolerance is not None else 1e-9 * max(1.0, abs(number))
    return number, allowed


def _show(cell: Cell) -> str:
    return show(cell.value, cell.value_type)


def _formula_areas(cell: Cell, sheet: str) -> list[Area]:
    tokens, _ = formula_tokens(cell.normalized_formula or cell.formula.lstrip("="))
    if tokens is None:
        return []
    areas = []
    for token in tokens:
        if token.type == "OPERAND" and token.subtype == "RANGE":
            area = parse_area(token.value, sheet)
            if area is not None:
                areas.append(area)
    return areas


def _shifted(text: str, origin: str, dest: str) -> str:
    """``text`` with its references moved from ``origin`` to ``dest``, as Excel
    does when it fills a formula: relative parts move, ``$`` parts stay."""
    if origin == dest:
        return text
    try:
        return Translator("=" + text, origin=origin).translate_formula(dest)[1:]
    except (TranslatorError, TokenizerError, ValueError):
        return text


def run_check(check: RequestCheck, snapshot: WorkbookSnapshot) -> dict:
    """{'check', 'cell', 'expected', 'result': passed|failed|unknown, 'detail'}."""
    expected = _text(check.expected, check.expected_type)
    outcome = {"check": check.check, "cell": check.cell, "expected": expected}

    def unknown(detail: str) -> dict:
        return {**outcome, "result": "unknown", "detail": detail}

    if check.check not in CHECKS:
        return unknown(f'"{check.check}" isn\'t a check Attestory knows.')
    area = parse_area(check.cell) if check.cell else None
    if area is None:
        return unknown(f'"{check.cell}" isn\'t a cell or range with its sheet name.')
    if area.sheet not in _sheet_names(snapshot):
        return unknown(f'There is no sheet called "{split_sheet(check.cell)[0]}".')
    if area.size > MAX_CHECK_CELLS:
        return unknown(f"{check.cell} has more than {MAX_CHECK_CELLS:,} cells to check.")
    sheet_name = _sheet_names(snapshot)[area.sheet]

    failures = []
    origin = _locations(area, snapshot)[0].rpartition("!")[2]
    for location in _locations(area, snapshot):
        cell = snapshot.cells.get(location, _EMPTY)
        ref = location.rpartition("!")[2]
        # References in the expected text are relative to the first cell.
        wanted = _shifted(expected, origin, ref) if expected else expected
        if check.check == "is formula":
            if not cell.is_formula:
                failures.append(f"{ref} holds {_show(cell)}, not a formula")
        elif check.check == "formula contains":
            if not expected:
                return unknown("The check has no expected text.")
            if not cell.is_formula:
                failures.append(f"{ref} holds {_show(cell)}, not a formula")
            elif wanted.upper().replace("$", "") not in cell.formula.upper().replace(
                "$", ""
            ):
                failures.append(f"{ref} is {cell.formula}, without {wanted}")
        elif check.check == "range covers":
            target = parse_area(wanted, sheet_name) if expected else None
            if target is None:
                return unknown(f'"{expected}" isn\'t a cell or range.')
            if not cell.is_formula:
                failures.append(f"{ref} holds {_show(cell)}, not a formula")
            elif not any(a.contains(target) for a in _formula_areas(cell, sheet_name)):
                failures.append(f"{ref} is {cell.formula}, with no range covering {wanted}")
        else:  # equals
            number = _expected_number(check)
            if number is not None:
                value, tolerance = number
                if (
                    cell.value_type != "number"
                    or isinstance(cell.value, bool)
                    or abs(float(cell.value) - value) > tolerance
                ):
                    failures.append(f"{ref} is {_show(cell)}, not {expected}")
            elif _text(cell.value, cell.value_type) != expected:
                failures.append(f"{ref} is {_show(cell)}, not {expected or 'empty'}")
    if failures:
        shown = "; ".join(failures[:3])
        more = f"; and {len(failures) - 3} more" if len(failures) > 3 else ""
        return {**outcome, "result": "failed", "detail": shown + more + "."}
    return {**outcome, "result": "passed", "detail": ""}


# ------------------------------------------------------------------ results


def evaluate(
    change_list: ChangeList,
    previous: ChangeList | None,
    candidate: WorkbookSnapshot,
    direct_edits: list[str],
) -> dict:
    """Results for each request and the edits nobody asked for.

    ``previous`` is the original's change list: requests already in it are
    from earlier edits and get no result. ``direct_edits`` excludes the change
    list's own cells.
    """
    earlier = {r.signature() for r in previous.requests} if previous else set()
    edited = [(location, _location_area(location)) for location in direct_edits]
    covered: set[str] = set()
    results = []
    for request in change_list.requests:
        current = request.signature() not in earlier
        covers = [parse_area(text) for text in request.covers]
        areas = [area for area in covers if area is not None]
        if not request.covers:
            areas = [a for a in (parse_area(c.cell) for c in request.checks) if a]
        touched = [
            location
            for location, area in edited
            if area is not None and any(a.contains(area) for a in areas)
        ]
        checks = [run_check(check, candidate) for check in request.checks]
        entry = {
            "id": request.id,
            "batch": request.batch,
            "request": request.request,
            "covers": request.covers,
            "status": request.status,
            "note": request.note,
            "current": current,
            "edited": touched,
            "checks": checks,
        }
        if current:
            covered.update(touched)
            known = [c for c in checks if c["result"] != "unknown"]
            if known and all(c["result"] == "passed" for c in known):
                entry["result"] = "done"
            elif known and touched:
                entry["result"] = "done_wrong"
            elif not touched:
                entry["result"] = "not_done"
            else:
                entry["result"] = "unverified"
        else:
            entry["result"] = "earlier"
        results.append(entry)
    has_current = any(entry["current"] for entry in results)
    unrequested = (
        [location for location in direct_edits if location not in covered]
        if has_current
        else []
    )
    return {"requests": results, "unrequested": unrequested}


_RESULT_WORDS = [
    ("done_wrong", "done wrong", "done wrong"),
    ("not_done", "not done", "not done"),
    ("unverified", "unverified", "unverified"),
]


def summary(requests: list[dict], unrequested: list[str]) -> str:
    current = [r for r in requests if r["current"]]
    if not current:
        return "No new requests in the change list."
    done = sum(r["result"] == "done" for r in current)
    total = len(current)
    parts = [f"{done} of {total} request{'s' if total != 1 else ''} done"]
    for result, singular, plural in _RESULT_WORDS:
        count = sum(r["result"] == result for r in current)
        if count:
            parts.append(f"{count} {singular if count == 1 else plural}")
    text = ", ".join(parts)
    if unrequested:
        count = len(unrequested)
        text += f"; {count} {'edit' if count == 1 else 'edits'} nobody asked for"
    return text + "."
