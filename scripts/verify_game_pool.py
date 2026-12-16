"""Recalculate every game question, and the race sheet, in LibreOffice and Excel.

The game's answers come from game/evaluate.py. Before a question can ship,
real spreadsheet applications must calculate the same value for it. This
script puts every question on its own sheet of one workbook, has LibreOffice
(headless) and Excel (through AppleScript, on a Mac) recalculate and save
it, and writes what each returned to game/verification.json.
scripts/build_game_pool.py then refuses any question whose value any of
them disagrees with.

It needs a Mac with LibreOffice and Excel installed, so it isn't part of CI:
the results it writes are checked in, and the tests check them.

    python scripts/verify_game_pool.py
"""

import json
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from game.generate import questions, sales
from game.race import sheets as race_sheets
from game.race import values as race_values

OUT = ROOT / "game" / "verification.json"
LIBREOFFICE = Path("/Applications/LibreOffice.app")
EXCEL = Path("/Applications/Microsoft Excel.app")
# Excel on a Mac opens files in its own container without asking for access.
EXCEL_FOLDER = Path.home() / "Library/Containers/com.microsoft.Excel/Data/Documents/attestory-verify"
# Functions newer than Excel 2016 must be saved with this prefix, as Excel does.
NEW_FUNCTIONS = ("XLOOKUP(",)
RACE = ("race-clean", "race-planted")


def version(app: Path) -> str:
    with open(app / "Contents/Info.plist", "rb") as file:
        return plistlib.load(file)["CFBundleShortVersionString"]


def stored(formula: str) -> str:
    for name in NEW_FUNCTIONS:
        formula = formula.replace(name, "_xlfn." + name)
    return formula


def workbook(pool: list[dict], path: Path) -> None:
    book = openpyxl.Workbook()
    probe = book.active
    probe.title = "probe"
    # One cell per newer function: #NAME? there means the application lacks
    # it, whatever a wrapper such as IFERROR makes of it in a question.
    for row, name in enumerate(NEW_FUNCTIONS, 1):
        probe[f"A{row}"] = f'={stored(name)}"a",{{"a"}},{{1}})'
    for q in pool:
        sheet = book.create_sheet(q["id"])
        for ref, value in sales(q.get("total"), stored(q["formula"])).items():
            sheet[ref] = value
    for name, cells in zip(RACE, race_sheets(), strict=True):
        sheet = book.create_sheet(name)
        for ref, value in cells.items():
            sheet[ref] = value
    book.calculation.fullCalcOnLoad = True
    book.save(path)


def results(path: Path, pool: list[dict]) -> dict[str, object]:
    """E2 of each question, or None where it uses a function the application lacks."""
    book = openpyxl.load_workbook(path, data_only=True)
    missing = [
        name for row, name in enumerate(NEW_FUNCTIONS, 1)
        if book["probe"][f"A{row}"].value != 1
    ]
    out = {}
    for q in pool:
        if any(name in q["formula"].upper() for name in missing):
            out[q["id"]] = None
            continue
        value = book[q["id"]]["E2"].value
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        out[q["id"]] = value
    return out


def _number(value):
    return int(value) if isinstance(value, float) and value.is_integer() else value


def race_results(path: Path) -> dict[str, dict[str, object]]:
    """Every formula cell of the race sheet, clean and with its mistakes."""
    book = openpyxl.load_workbook(path, data_only=True)
    return {
        name: {ref: _number(book[name][ref].value) for ref, v in cells.items() if str(v).startswith("=")}
        for name, cells in zip(RACE, race_sheets(), strict=True)
    }


def libreoffice(source: Path, folder: Path) -> Path:
    """Convert with a fresh profile set to recalculate every file it opens."""
    profile = folder / "profile"
    (profile / "user").mkdir(parents=True)
    (profile / "user" / "registrymodifications.xcu").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
        '<item oor:path="/org.openoffice.Office.Calc/Formula/Load">'
        '<prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value></prop></item></oor:items>\n',
        encoding="utf-8",
    )
    out = folder / "libreoffice"
    subprocess.run(
        [str(LIBREOFFICE / "Contents/MacOS/soffice"), f"-env:UserInstallation={profile.as_uri()}",
         "--headless", "--convert-to", "xlsx", "--outdir", str(out), str(source)],
        check=True, capture_output=True, timeout=600,
    )
    return out / source.name


def excel(source: Path) -> Path:
    EXCEL_FOLDER.mkdir(parents=True, exist_ok=True)
    target = EXCEL_FOLDER / source.name
    shutil.copy(source, target)
    script = f'''
    tell application "Microsoft Excel"
      set book to open workbook workbook file name (POSIX file "{target}" as text)
      calculate
      save book
      close book saving no
    end tell'''
    subprocess.run(["osascript", "-e", script], check=True, capture_output=True, timeout=600)
    return target


def main() -> int:
    pool = questions()
    with tempfile.TemporaryDirectory(prefix="attestory-game-") as name:
        folder = Path(name)
        source = folder / "questions.xlsx"
        workbook(pool, source)
        saved = {"LibreOffice": libreoffice(source, folder), "Excel": excel(source)}
        found = {app: results(path, pool) for app, path in saved.items()}
        race = {app: race_results(path) for app, path in saved.items()}
    data = {
        "applications": {"LibreOffice": version(LIBREOFFICE), "Excel": version(EXCEL)},
        "results": {q["id"]: {app: found[app][q["id"]] for app in found} for q in pool},
        "race": {
            name: {ref: {app: race[app][name][ref] for app in race} for ref in race["Excel"][name]}
            for name in RACE
        },
    }
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    disagreements, skipped = 0, {}
    for q in pool:
        for app, value in data["results"][q["id"]].items():
            if value is None:
                skipped[app] = skipped.get(app, 0) + 1
            elif value != q["value"]:
                disagreements += 1
                print(f"{app} {value!r} != {q['value']!r}: {q['formula']} {q.get('total', '')}")
    for name, cells in zip(RACE, race_sheets(), strict=True):
        expected = race_values(cells)
        for ref, apps in data["race"][name].items():
            for app, value in apps.items():
                if value != expected[ref]:
                    disagreements += 1
                    print(f"{app} {value!r} != {expected[ref]!r}: {name} {ref} {cells[ref]}")
    gaps = ", ".join(f"{app} couldn't calculate {n}" for app, n in skipped.items()) or "none skipped"
    print(f"Wrote {OUT.relative_to(ROOT)}: {len(pool)} questions, {disagreements} disagreements, {gaps}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
