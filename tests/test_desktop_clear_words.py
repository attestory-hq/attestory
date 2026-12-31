"""Clear words in the desktop app.

- A possible mistake on a hidden sheet says so, because "Show in Excel"
  can't select a cell there; the message then says how to unhide the sheet,
  or that Excel's Unhide doesn't list a "very hidden" one.
- Error cells of several kinds name the most common: "2343 cells show #REF!
  and other errors", not "Excel errors".
- One word for the file: spreadsheet. A sheet is a tab, never a "worksheet".

Display only: findings, severities, codes, JSON and alert rules don't
change, and the shared core is unchanged."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")


def _node(script: str, *args: str) -> str:
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True, capture_output=True)
    out = subprocess.run(["node", "--input-type=module", "-e", script, *args], cwd=DESKTOP,
                         check=False, capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    return out.stdout


@needs_node
def test_hidden_sheets_are_read_from_the_spreadsheet(tmp_path):
    from openpyxl import Workbook

    book = Workbook()
    book.active.title = "Plan"
    book.create_sheet("Summary YTD").sheet_state = "hidden"
    book.create_sheet("Bob's & Co").sheet_state = "veryHidden"
    book.create_sheet("Notes")
    path = tmp_path / "Book.xlsx"
    book.save(path)
    _node("""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {hiddenIn, hiddenSheets, onHiddenSheet} from './ui/sheets.js';
const hidden = await hiddenSheets(new Uint8Array(readFileSync(process.argv[1])));
assert.deepEqual([...hidden].sort(), ["Bob's & Co", "Summary YTD"]);
assert(onHiddenSheet("Summary YTD!Z30", hidden) && onHiddenSheet("'Bob''s & Co'!A1", hidden));
assert(!onHiddenSheet("Plan!B2", hidden) && !onHiddenSheet("Notes!A1", hidden) && !onHiddenSheet(null, hidden));
// The same through the fallback decoder of older macOS WebKit.
const {inflateRawSync} = await import('node:zlib');
let calls = 0;
const again = await hiddenSheets(readFileSync(process.argv[1]), async b => (calls++, new Uint8Array(inflateRawSync(b))));
assert.deepEqual([...again].sort(), ["Bob's & Co", "Summary YTD"]);
assert.equal(calls, 1);
// Anything else: none hidden, never an error.
assert.equal((await hiddenSheets(new Uint8Array([1, 2, 3]))).size, 0);
assert.deepEqual([...hiddenIn('<sheets><x:sheet name="A" state="hidden"/><sheet name="B"/></sheets>')], ["A"]);
""", str(path))


@needs_node
def test_a_mistake_on_a_hidden_sheet_says_so():
    _node("""
import assert from 'node:assert/strict';
import {firstFound, fileModel} from './ui/folder-report.js';
import {openModel} from './ui/open-model.js';
const hidden = new Set(["Summary YTD"]);
const twice = {kind:"subtotal_counted_twice", severity:"blocking", location:"Summary YTD!Z30"};
const r = firstFound({outcome:"FAIL", checks:[], findings:[twice]}, null, hidden);
assert.equal(r.text, "A total counts a subtotal twice · Summary YTD!Z30 on a hidden sheet");
assert.equal(firstFound({outcome:"FAIL", checks:[], findings:[{...twice, location:"Plan!Z30"}]}, null, hidden).text,
  "A total counts a subtotal twice · Plan!Z30");
const typed = {kind:"formula_replaced", severity:"blocking", location:"Summary YTD!H12",
  before:{formula:"=SUM(H2:H11)", value:9}, after:{value_type:"number", value:9}};
const screen = fileModel({findings:[typed], direct_edits:["Summary YTD!H12"]}, {cells:{}}, {cells:{}, sheets:[]}, null, true, null, hidden);
assert.equal(screen.mistakes[0].hiddenSheet, true);
const review = {compared:true, hiddenSheets:["Summary YTD"], items:[{kind:"range_narrowed", location:"Summary YTD!B10",
  severity:"blocking", section:"new", signature:"s", from:"=SUM(B2:B9)", to:"=SUM(B2:B8)", changed:true}]};
assert.equal(openModel(review).mistakes[0].hiddenSheet, true);
""")


@needs_node
def test_excel_says_very_hidden_apart_from_hidden():
    """The JXA script tells a very hidden sheet from a hidden one, and brings
    the workbook in front either way, where the person will unhide it."""
    script = (DESKTOP / "src-tauri" / "src" / "excel_macos.js").read_text(encoding="utf-8")
    out = _node("""
const ObjC = {import() {}};
const $ = {NSWorkspace:{sharedWorkspace:{frontmostApplication:{processIdentifier:7}}},
  NSRunningApplication:{runningApplicationsWithBundleIdentifier(){
    return {count:1,objectAtIndex(){return {processIdentifier:7}}};
  }}};
const states = {Old: "sheet very hidden", Inputs: "sheet hidden", Plan: "sheet visible"};
function Application() {
  return {
    workbooks: () => [{name: () => "Plan.xlsx", fullName: () => "/a/Plan.xlsx",
      worksheets:{byName(name){return {name:()=>name, visible:()=>states[name], ranges:{byName:cell=>cell}}}}}],
    goto(){}, activate(){}, activateObject(book){ fronted.push(book.name()); }
  };
}
const fronted = [];
""" + script + """
console.log(JSON.stringify([["Old", "Inputs", "Plan"].map(sheet => run(["/a/Plan.xlsx", sheet, "B2"])), fronted]));
""")
    assert json.loads(out) == [["very hidden", "hidden", "selected"], ["Plan.xlsx", "Plan.xlsx"]]
    show = (DESKTOP / "src-tauri" / "src" / "show.rs").read_text(encoding="utf-8")
    assert 'b"very hidden\\n" => Selection::VeryHidden' in show
    windows = (DESKTOP / "src-tauri" / "src" / "excel_windows.rs").read_text(encoding="utf-8")
    assert "Ok(2) => Some(crate::show::Selection::VeryHidden)" in windows
    assert 'book.invoke("Activate", DISPATCH_METHOD, None)' in windows


@needs_node
def test_several_kinds_of_error_cell_name_the_most_common():
    _node("""
import assert from 'node:assert/strict';
import {firstFound} from './ui/folder-report.js';
const shows = (value, n) => ({kind:"error_shown", severity:"blocking", location:"Plan!A1",
  locations:Array.from({length:n}, (_, i) => "Plan!A" + (i + 1)), after:{value}});
const text = findings => firstFound({outcome:"FAIL", checks:[], findings}, null).text;
assert.equal(text([shows("#DIV/0!", 3), shows("#REF!", 40), shows("#N/A", 2)]), "45 cells show #REF! and other errors");
assert.equal(text([shows("#REF!", 14)]), "14 cells show #REF!");
assert.equal(text([shows("#DIV/0!", 1), shows("#REF!", 3)]), "4 cells show #REF! or #DIV/0!");
""")


def test_one_word_for_the_file():
    """What the window and its messages say: spreadsheet, sheet, cell."""
    said = []
    for path in [*(DESKTOP / "ui").glob("*.js"), *(DESKTOP / "ui").glob("*.html")]:
        text = path.read_text(encoding="utf-8")
        said += re.findall(r'"[^"\n]*"|`[^`\n]*`', text)
    rust = DESKTOP / "src-tauri" / "src"
    for name in ("lib.rs", "stream.rs", "checker.rs", "show.rs"):
        said += re.findall(r'"[^"\n]*"', (rust / name).read_text(encoding="utf-8"))
    for old in ("Opening worksheets", "Choose an Excel workbook", "This workbook is too large",
                "Too many workbook parts", "Workbook entry is too large", "Workbook worker",
                "saved workbook", "Current workbook only", "while this workbook is open",
                "or the workbook closes", "Excel errors"):
        assert not [s for s in said if old in s], old


@needs_node
def test_rows_name_the_subfolder_and_a_new_file_is_new():
    # Two files with one name in two subfolders: each row says which, as the
    # first look's rows do. A new file is folded as new, not "changed".
    from test_desktop_status import SCREEN
    from test_desktop_status import _node as screen_node

    screen_node(SCREEN + """
const mistake = {needs:true, message:"A total counts a subtotal twice"};
let s = await screenOf({covered:3, total:3, needs:2}, [
  {name:"Storage totals.xlsx", parent:"2024", ...mistake},
  {name:"Storage totals.xlsx", parent:"2025", ...mistake},
  {name:"Q3 Forecast.xlsx", parent:"2025", new_file:true, message:"New spreadsheet"}]);
assert(s.lines.includes("Storage totals 2024 A total counts a subtotal twice ›"), JSON.stringify(s.lines));
assert(s.lines.includes("Storage totals 2025 A total counts a subtotal twice ›"), JSON.stringify(s.lines));
// One other spreadsheet: its own row, not a fold of one.
assert(!s.lines.some(l => l.startsWith("1 other")), JSON.stringify(s.lines));
assert(s.lines.some(l => l.startsWith("Q3 Forecast")), JSON.stringify(s.lines));
// At the top of the folder there is nothing to add.
s = await screenOf({covered:1, total:1, needs:1}, [{name:"Plan.xlsx", parent:"", ...mistake}]);
assert(s.lines.includes("Plan A total counts a subtotal twice ›"), JSON.stringify(s.lines));
// Folded: new only, changed only, both.
const fresh = {new_file:true, message:"New spreadsheet"}, changed = {comparable:true, message:"Changed"};
s = await screenOf({covered:2, total:2}, [fresh, fresh]);
assert(s.lines.includes("2 new spreadsheets ›"), JSON.stringify(s.lines));
s = await screenOf({covered:2, total:2}, [changed, changed]);
assert(s.lines.includes("2 changed ›"), JSON.stringify(s.lines));
s = await screenOf({covered:2, total:2}, [fresh, changed]);
assert(s.lines.includes("2 new or changed ›"), JSON.stringify(s.lines));
s = await screenOf({covered:3, total:3, needs:1}, [{...mistake}, fresh, changed]);
assert(s.lines.includes("2 others, new or changed ›"), JSON.stringify(s.lines));
// A spreadsheet open in Excel, in a subfolder of the watched folder.
s.ui.setOpen([{id:"a", title:"Storage totals", hover:"/w/2025/Storage totals.xlsx", place:"2025",
  sentence:"A total counts a subtotal twice", mistake:true, onClick:() => {}}], []);
const open = get("folder-rows").children.map(text);
assert(open.includes("Storage totals 2025 A total counts a subtotal twice ›"), JSON.stringify(open));
""")


def test_the_window_gets_the_open_files_subfolder():
    shared = (DESKTOP / "ui/freshness.js").read_text(encoding="utf-8")
    assert "place: w.subfolder" in shared
    checker = (DESKTOP / "src-tauri/src/checker.rs").read_text(encoding="utf-8")
    assert "crate::folder::subfolder(&app, Path::new(&w.path))" in checker
