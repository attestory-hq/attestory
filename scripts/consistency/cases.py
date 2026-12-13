"""Small, repeatable Excel saves. Expectations are authored here, never learned from a run."""

import datetime as dt
import io
import json
from hashlib import sha256

from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904

from attestory.samples import _repeatable, forecast_workbook, sales_workbook


def book(cells, sheet="Model", hidden=False, mac=False, extra=False):
    wb = Workbook()
    if mac:
        wb.epoch = CALENDAR_MAC_1904
    ws = wb.active
    ws.title = sheet
    if hidden:
        wb.create_sheet("Summary")["A1"] = "Summary"
        ws.sheet_state = "hidden"
    if extra:
        wb.create_sheet("Archive")["A1"] = 20
    for addr, value in cells.items():
        ws[addr] = value
        if value == "#SPILL!":
            ws[addr].data_type = "e"
    out = io.BytesIO()
    wb.save(out)
    return _repeatable(out.getvalue())


def cases():
    # Each expectation names all blocking lint findings in a saved file.
    # A transition may additionally require a particular comparison finding.
    def sequence(
        slug,
        label,
        before,
        edited,
        errors=(),
        change=None,
        prior=(),
        fixed=None,
        **opts,
    ):
        return (
            slug,
            label,
            [
                (book(before, **opts), prior, None),
                (book(edited, **opts), errors, change),
                (
                    book(before if fixed is None else fixed, **opts),
                    prior if fixed is None else (),
                    None,
                ),
            ],
        )

    clean, bad = sales_workbook(fixed=True), sales_workbook()
    yield (
        "sales",
        "Sales · misaligned SUMIFS",
        [
            (clean, (), None),
            (bad, ["ERR001 Sales!E2"], "ranges_misaligned Sales!E2"),
            (clean, (), None),
        ],
    )
    total = forecast_workbook()
    yield (
        "forecast",
        "Revenue · formula typed over",
        [
            (total, (), None),
            (forecast_workbook(typed_total=True), (), "formula_replaced Revenue!B4"),
            (total, (), None),
        ],
    )
    for slug, label, code in [
        ("ref", "Deleted reference", "#REF!"),
        ("div0", "Division by zero", "#DIV/0!"),
        ("value", "Invalid value", "#VALUE!"),
        ("name", "Unknown name", "#NAME?"),
        ("num", "Numeric overflow", "#NUM!"),
        ("null", "Invalid intersection", "#NULL!"),
        ("spill", "Blocked array", "#SPILL!"),
    ]:
        rule = "ERR004" if code == "#SPILL!" else "ERR006"
        yield sequence(
            slug,
            label,
            {"C5": 42},
            {"C5": code},
            [rule + " Model!C5"],
            "new_error Model!C5",
        )
    for slug, sheet, hidden in [
        ("spaces", "North America", False),
        ("unicode", "Ventes été", False),
        ("apostrophe", "O'Brien", False),
        ("hidden", "Assumptions", True),
        ("ampersand", "R&D", False),
        ("sparse", "Limits", False),
    ]:
        addr = "AA2000" if slug == "sparse" else "B12"
        yield sequence(
            slug,
            sheet + " · " + addr,
            {addr: 2},
            {addr: "#REF!"},
            [f"ERR006 {sheet}!{addr}"],
            f"new_error {sheet}!{addr}",
            sheet=sheet,
            hidden=hidden,
        )
    one = ["ERR006 Model!A1"]
    two = one + ["ERR006 Model!B2"]
    yield sequence(
        "two",
        "Two independent errors",
        {"A1": 1, "B2": 2},
        {"A1": "#REF!", "B2": "#VALUE!"},
        two,
    )
    yield sequence(
        "existing",
        "Existing error · unrelated edit",
        {"A1": "#REF!", "D4": 1},
        {"A1": "#REF!", "D4": 2},
        one,
        prior=one,
        fixed={"A1": 1, "D4": 2},
    )
    yield sequence(
        "added",
        "Second error · first remains",
        {"A1": "#REF!"},
        {"A1": "#REF!", "B2": "#DIV/0!"},
        two,
        prior=one,
    )
    yield sequence(
        "relocated",
        "Error moves to another cell",
        {"A1": "#REF!"},
        {"B2": "#REF!"},
        ["ERR006 Model!B2"],
        prior=one,
        fixed={"B2": 42},
    )
    yield sequence("unchanged", "Identical saves", {"A1": 1}, {"A1": 1})
    yield sequence("price", "Price change", {"C2": 12.50}, {"C2": 13.25})
    yield sequence("zero", "Zero replaced by blank", {"A1": 0, "B1": 1}, {"B1": 1})
    yield sequence(
        "text",
        "Number converted to text",
        {"A1": 120},
        {"A1": "120"},
        change="number_stored_as_text Model!A1",
    )
    yield sequence("boolean", "Boolean switch", {"A1": True}, {"A1": False})
    yield sequence("negative", "Negative cash flow", {"D9": 200}, {"D9": -200})
    for mac in [False, True]:
        year = "1904" if mac else "1900"
        yield sequence(
            "date-" + year,
            "Leap day · " + year + " calendar",
            {"A1": dt.date(2024, 2, 28)},
            {"A1": dt.date(2024, 2, 29)},
            mac=mac,
        )
    yield sequence(
        "uncached",
        "Formula without a saved result",
        {"A1": 2},
        {"A1": 2, "B1": "=A1*2"},
    )
    yield sequence(
        "delete-formula",
        "Deleted formula",
        {"A1": 2, "B1": "=A1*2"},
        {"A1": 2},
        change="formula_removed Model!B1",
    )
    yield (
        "drop-sheet",
        "Deleted worksheet",
        [
            (book({"A1": 1}, extra=True), (), None),
            (book({"A1": 1}), (), "value_changed Archive!A1"),
            (book({"A1": 1}, extra=True), (), None),
        ],
    )


def generate(root):
    rows = []
    for slug, label, versions in cases():
        folder = root / slug
        folder.mkdir(parents=True, exist_ok=True)
        saves = []
        for name, (data, errors, change) in zip(
            ("original", "modified", "corrected"), versions, strict=True
        ):
            path = folder / (name + ".xlsx")
            path.write_bytes(data)
            saves.append(
                {
                    "file": path.name,
                    "sha256": sha256(data).hexdigest(),
                    "blocking": list(errors),
                    "required": change,
                }
            )
        for i in (1, 2):
            save = saves[i]
            new = set(save["blocking"]) - set(saves[i - 1]["blocking"])
            blockers = [
                "new_error " + x.split(" ", 1)[1]
                for x in new
                if x.startswith(("ERR004 ", "ERR006 "))
            ]
            if i == 1 and slug in {"forecast", "sales", "text", "delete-formula"}:
                blockers.append(save["required"])
            if i == 2 and slug == "uncached":
                blockers.append("formula_removed Model!B1")
            save["comparison"] = {
                "blocking": sorted(blockers),
                "review": ["formula_changed Sales!E2"] if slug == "sales" else [],
            }
        case = {"id": slug, "label": label, "saves": saves}
        (folder / "expected-results.json").write_text(
            json.dumps(case, indent=2, ensure_ascii=False), encoding="utf8"
        )
        rows.append(case)
    return rows
