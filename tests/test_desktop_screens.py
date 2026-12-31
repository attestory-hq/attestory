"""The desktop screens before release: the order of changes, column
headings, long names, Settings, setup and the first scan's rows. Display
only: findings, severities, codes and JSON don't change."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_desktop_setup import STUB

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
UI = DESKTOP / "ui"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")


def _node(script: str, *args: str) -> str:
    out = subprocess.run(["node", "--input-type=module", "-e", script, *args], cwd=DESKTOP,
                         check=False, capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    return out.stdout


def _model(after: bool) -> dict:
    """A small plan: years in row 1, an empty row, inputs, new formulas,
    a sign flip, a number that only moves after the fifth decimal and text."""
    sheet = {"A1": "Item", **{f"{c}1": 2025 + i for i, c in enumerate("BCDEF")}}
    sheet.update({"A3": "Price", **{f"{c}3": 49 for c in "BCDEF"}})
    sheet.update({"A4": "Volume", **{f"{c}4": 100 for c in "BCDEF"}})
    sheet["A5"] = "Total revenue ($M)"
    sheet.update({"A6": "Rounding", "B6": -72.00001})
    sheet.update({"A7": "Cost", **{f"{c}7": f"=-{c}3*0.4" for c in "BCDEF"}})
    sheet.update({"A8": "Profit", **{f"{c}8": f"={c}3*{c}4+{c}7" for c in "BCDEF"}})
    sheet.update({"A9": "Comment", "B9": "The deal closes in the first quarter of the year, ahead"})
    sheet["A10"] = "Margin"
    sheet["A31"] = "Old heading"
    if after:
        sheet["C3"] = 52
        sheet.update({f"{c}5": f"={c}3*{c}4/1000" for c in "BCDEF"})
        sheet["B6"] = -72.00002
        sheet["D8"] = "=D3*D4-D7"
        sheet["B9"] = "The deal closes in the first quarter of the year, behind"
        # The same label and edit, but not the same formula: two rows.
        sheet["C10"] = "=C8/C3"
        sheet["D10"] = "=D8/D3*100"
        sheet["A30"] = "INTERNATIONAL REVENUE"
        sheet["A31"] = "New heading"
    return {"Model": sheet}


SHOW = """
const show = c => c.rows ? [c.name, c.rows.map(show)] : (c.name ?? c.location) + ": " + (c.phrase ?? c.before + " → " + c.after);
"""


@needs_node
def test_the_first_changes_are_the_most_useful(tmp_path):
    from test_core_layout import _book

    for name, after in (("before", False), ("after", True)):
        (tmp_path / f"m.{name}.xlsx").write_bytes(_book(_model(after)))
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True, capture_output=True)
    out = _node("""
import {readFileSync} from 'node:fs';
import {compareFolder} from './ui/folder-report.js';
import {changeCount} from './ui/changes.js';
""" + SHOW + """
const read = name => new Uint8Array(readFileSync(process.argv[1] + "/m." + name + ".xlsx"));
const {screen} = await compareFolder(read("before"), read("after"), true);
process.stdout.write(JSON.stringify({changes: screen.changes.map(show), count: changeCount(screen.changes)}));
""", str(tmp_path))
    result = json.loads(out)
    assert result["changes"] == [
        # 1. Changes worth a look.
        "Profit, 2027: sign flipped",
        # 2. Changed numeric inputs. Small differences retain their precision.
        "Price, 2026: 49 → 52",
        "Rounding, 2025: -72.00001 → -72.00002",
        # 3. New or changed formulas: the same label, edit and relative
        # formula in neighbouring cells are one row.
        "Total revenue ($M), 5 years: new formula",
        "Margin, 2026: new formula",
        "Margin, 2027: new formula",
        # 4. Text and labels, in one row. A text that differs only after the
        # cut says so.
        ["3 text changes", ["Comment, 2025: text changed", "Model!A30: empty → INTERNATIONAL REVENUE",
                            "Model!A31: Old heading → New heading"]],
    ]
    # "13 changes" is what the screen shows, everything unfolded.
    assert result["count"] == 1 + 2 + 5 + 1 + 1 + 3


@needs_node
def test_the_same_name_on_other_sheets_says_which_sheet():
    out = json.loads(_node(SHOW + """
import {arrange} from './ui/changes.js';
const row = (location, name, before) => ({location, name, label: "Date", before, after: "2002-04-02", kind: "input"});
const rows = arrange([row("North!B3", "Date, EPMI", "2002-03-19"), row("South!B3", "Date, EPMI", "2002-03-19"),
  row("South!B9", "Fee", "1"), row("South!B10", "Fee", "2")], ["North", "South"]);
process.stdout.write(JSON.stringify(rows.map(show)));
"""))
    # Five sheets with the same layout: the sheet tells the rows apart. Two
    # cells of one sheet keep their name; the address remains visible.
    assert out == ["Date, EPMI (North): 2002-03-19 → 2002-04-02", "Date, EPMI (South): 2002-03-19 → 2002-04-02",
                   "Fee: 1 → 2002-04-02", "Fee: 2 → 2002-04-02"]


NAMES = """
import {cellName} from './ui/names.js';
const t = value => ({value_type: "text", value});
const n = value => ({value_type: "number", value});
const name = (cells, at) => cellName(cells, at).name;
const out = {};
"""


@needs_node
def test_column_headings_look_like_headings():
    out = json.loads(_node(NAMES + """
// The heading row is further up, above rows with text and numbers.
const lbo = {"LBO!C3": t("2027E"), "LBO!D3": t("2028E"), "LBO!E3": t("2029E"),
  "LBO!A4": t("Senior debt"), "LBO!A5": t("Opening balance"), "LBO!C5": n(500), "LBO!D5": n(400), "LBO!E5": n(300),
  "LBO!A6": t("Interest"), "LBO!C6": n(40), "LBO!D6": n(32), "LBO!E6": n(24), "LBO!B6": t("USD m"),
  "LBO!A8": t("Early repayment of senior debt (cash sweep)"), "LBO!C8": n(10), "LBO!D8": n(20), "LBO!E8": n(30)};
out.lbo = cellName(lbo, "LBO!E8");
// A sentence is no heading; neither are five words.
out.sentence = name({"S!B1": t("The deal is dilutive in Year 1 (-8.6%, …"), "S!A2": t("Why"), "S!B2": n(1)}, "S!B2");
out.words = name({"S!B1": t("What it is and why"), "S!A2": t("Why"), "S!B2": t("x")}, "S!B2");
// Short text over only one of three filled columns: unclear, left out.
out.unclear = name({"S!C1": n(1), "S!D1": n(2), "S!E1": t("Notes"),
  "S!A2": t("Fee"), "S!C2": n(3), "S!D2": n(4), "S!E2": n(5)}, "S!E2");
// Numbers that only look like years, out of order: not headings.
out.numbers = name({"S!C1": n(2010), "S!D1": n(1990), "S!E1": n(2050),
  "S!A2": t("Units"), "S!C2": n(3), "S!D2": n(4), "S!E2": n(5)}, "S!D2");
// Years and dates over the row, as before.
out.years = name({"S!B1": n(2026), "S!C1": n(2027), "S!A3": t("Growth"), "S!B3": n(1), "S!C3": n(2)}, "S!C3");
// A label is cut at a word, and never inside a parenthesis.
// "Date:" is a label without its colon.
out.colon = name({"S!A2": t("DATE:"), "S!B1": n(2026), "S!B2": n(1)}, "S!B2");
out.cut = name({"S!A2": t("Revenue growth for the consolidated group excluding acquisitions"), "S!B2": n(1)}, "S!B2");
process.stdout.write(JSON.stringify(out));
"""))
    assert out["lbo"]["name"] == "Early repayment of senior debt…, 2029E"
    # The full text stays available, for hover.
    assert out["lbo"]["full"] == "Early repayment of senior debt (cash sweep), 2029E"
    assert out["sentence"] == "Why"
    assert out["words"] == "Why"
    assert out["unclear"] == "Fee"
    assert out["numbers"] == "Units"
    assert out["years"] == "Growth, 2027"
    assert out["cut"] == "Revenue growth for the consolidated…"
    assert out["colon"] == "DATE, 2026"


@needs_node
def test_settings_ask_before_deleting_the_saved_copies():
    out = _node(STUB + """
import {coverage} from './ui/coverage.js';
const view = {name:"Clients", coverage:{covered:8, total:47, online:38, protected:1, unavailable:0}, rows:[], choices:[], supported:true};
const invoke = async (cmd, args) => { actions.push(args); return view; };
const ui = createFolder(invoke, async()=>{}, ()=>{}, ()=>{});
await ui.start();
// The folder row: its name and "Change".
assert.equal(get("folder-row-name").textContent, "Clients folder");
// Settings say what the list says.
const health = coverage(view.coverage).text;
assert.match(health, /38 spreadsheets are only online/);
assert.doesNotMatch(health, /unavailable/);
// "Stop watching" deletes the saved copies: ask first, in place.
const before = actions.length;
get("stop-folder").onclick();
assert.equal(actions.length, before);
assert.equal(get("stop-confirm").hidden, false);
assert.match(get("stop-confirm-text").textContent, /Stop watching Clients\\? This deletes the saved copies/);
get("stop-keep").onclick();
assert.equal(get("stop-confirm").hidden, true);
assert.equal(actions.length, before);
get("stop-folder").onclick();
await get("stop-yes").onclick();
assert.equal(actions.at(-1).action, "stop");
process.stdout.write("ok");
""")
    assert out == "ok"


def test_settings_are_as_minimal_as_the_other_screens():
    page = (UI / "index.html").read_text(encoding="utf-8")
    settings = page[page.index('<section id="preferences"'):page.index('<section id="welcome"')]
    about = settings[settings.index('id="about-data"'):]
    shown = settings[:settings.index('id="about-data"')]
    # One row for the folder, three switches, then quiet links.
    assert 'id="folder-settings" class="row"' in shown and ">Change folder…<" in shown
    assert shown.count('role="switch"') == 3
    links = re.findall(r'<button[^>]*class="link"[^>]*>([^<]+)</button>', shown)
    # The tray's words: "Resume checking" there, "Pause checking" here.
    assert links[:3] == ["Pause checking", "Feedback", "Check for updates"], links
    assert re.findall(r"<h2>(.*?)</h2>", shown) == ["Monitoring", "Preferences", "About Attestory"]
    assert settings.index('id="stop-folder"') > settings.index('id="about-data"')
    assert "About your data" in links
    # The long texts wait behind "About your data".
    for text in ("Unsaved edits aren’t checked", "Up to 500 spreadsheets", 'id="folder-storage"',
                 "deletes the saved copies and change list"):
        assert text in about and text not in shown, text
    # Black only for the one safe next step: "Mark 2 as reviewed" is plain.
    assert re.search(r'<button id="folder-all" class="plain"', page)


def test_setup_is_one_sentence():
    page = (UI / "index.html").read_text(encoding="utf-8")
    step = page[page.index('<div id="setup-folder"'):page.index('<div id="setup-result"')]
    sentences = re.findall(r'<p[^>]*>([^<]*)</p>', step)
    assert sentences == ["Choose a folder of finished spreadsheets to see what changes when a new version arrives."]
    assert "on this computer. Nothing is uploaded." in step
    assert re.findall(r'<button[^>]*>([^<]+)</button>', step) == ["Choose a folder…", "Skip for now"]


@needs_node
def test_a_possible_mistake_of_the_first_scan_shows_its_cell():
    out = _node(STUB + """
const shown = [];
const view = {name:"Clients", coverage:{covered:2, total:2}, rows:[], choices:[], supported:true,
  first:{earlier:[], unchecked:0, waiting:0, mistakes:[
    {name:"Plan.xlsx", parent:"", text:"14 cells show #REF!", id:"p1", hash:"h1", location:"Cash flow!B2"},
    {name:"Old.xlsx", parent:"", text:"A sum adds some cells twice", id:"p2", hash:"h2", location:null}]}};
const invoke = async (cmd, args) => {
  if (cmd === "show_cell") { shown.push(args); return "Opened in Excel. Go to 'Cash flow'!B2."; }
  actions.push(args); return view;
};
const ui = createFolder(invoke, async()=>{}, ()=>{}, ()=>{});
await ui.start();
const list = get("first-lines").children[0].children.find(c => c.className === "rows");
const [plan, old] = list.children;
assert.equal(plan.tag, "button");
await plan.onclick();
assert.deepEqual(shown, [{source:"folder", id:"p1", hash:"h1", sheet:"Cash flow", cell:"B2"}]);
assert.equal(get("first-shown").textContent, "Opened in Excel. Go to 'Cash flow'!B2.");
// Without a cell, there is nothing to show.
assert.notEqual(old.tag, "button");
process.stdout.write("ok");
""")
    assert out == "ok"


@needs_node
def test_the_first_scan_keeps_the_first_cell_with_a_possible_mistake(tmp_path):
    from test_core_layout import _book

    path = tmp_path / "ref.xlsx"
    path.write_bytes(_book({"Plan": {"A1": "Fee", "B1": "=#REF!*2", "A2": "Tax", "B2": "=#REF!+1"}},
                           cached={"Plan": {"B1": ("e", "#REF!"), "B2": ("e", "#REF!")}}))
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True, capture_output=True)
    found = json.loads(_node("""
import {readFileSync} from 'node:fs';
import {lintFolder} from './ui/folder-report.js';
process.stdout.write(JSON.stringify(await lintFolder(new Uint8Array(readFileSync(process.argv[1])))));
""", str(path)))
    assert found["blocking"] > 0
    assert found["location"] == "Plan!B1"


def _browser():
    for path in (os.environ.get("BROWSER_EXE"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                 os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Microsoft/Edge/Application/msedge.exe")):
        if path and Path(path).is_file():
            return path
    return None


@needs_node
@pytest.mark.skipif(not _browser(), reason="needs Chrome or Edge")
def test_long_names_keep_their_room_in_a_browser():
    """desktop/scripts/test-screens.mjs opens a file screen with the longest
    texts at 360 px and at full width. It fails if a name is narrower than
    120 px or a row is higher than 120 px. CI runs it in Edge on Windows."""
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True, capture_output=True)
    out = subprocess.run(["node", "scripts/test-screens.mjs"], cwd=DESKTOP, check=False, capture_output=True,
                         text=True, encoding="utf-8", env={**os.environ, "BROWSER_EXE": _browser()}, timeout=300)
    assert out.returncode == 0, out.stdout + out.stderr


@needs_node
def test_many_possible_mistakes_of_one_kind_on_one_sheet_are_one_row():
    _node(STUB + """
const invoke = async (cmd, args) => {
  if (cmd === "folder_bytes") return new Uint8Array(1);
  actions.push({cmd, ...args});
  if (cmd === "show_cell") return "";
  return {name:"Board",coverage:{covered:1},choices:[],rows:[
    {name:"Gas.xlsx",job:{id:"gas",base:"old",hash:"a"},comparable:true,needs:true}
  ]};
};
const ui = createFolder(invoke,async()=>{},()=>ui.close(),()=>{});
await ui.start();
const deleted = "A formula was deleted";
const m = (location, sentence = deleted, name = null) => ({location, name, sentence, oldFormula: "=1+1"});
const many = {complete:true, changes:[], mistakes:[
  m("DEFS!F4"), m("DEFS!F5"), m("Mojave!D4", "A formula may still point to the old cells"), m("DEFS!F6"),
  m("DEFS!B2", "A formula was replaced by a number", "Fee"), m("DEFS!F7"), m("Mojave!D5", "A formula may still point to the old cells")]};
const show = async screen => {
  get("folder-rows").children[0].onclick();
  await tick();
  workers.at(-1).onmessage({data:{summary:{complete:true, review:true, blocking:true},html:"report",screen}});
  await tick();
};
await show(many);
const rows = () => get("folder-items").children.filter(r => r.className.includes("mistake"))
  // The stub inserts a space between inline sheet and coordinate spans.
  .map(r => text(r).replaceAll("! ", "!"));
// Seven possible mistakes, three rows. Each kind keeps the place of its
// first cell; a cell alone keeps its own row.
assert.deepEqual(rows(), [
  "DEFS · F4:F7 A formula was deleted · 4 cells Show in Excel Show all 4",
  "Mojave · D4:D5 A formula may still point to the old cells · 2 cells Show in Excel Show all 2",
  "Fee DEFS!B2 A formula was replaced by a number Show in Excel Copy old formula"]);
assert.equal(get("folder-progress").textContent, "7 possible mistakes.");
// Show in Excel selects the first of them.
find("folder-items", "Show in Excel").onclick();
await tick();
assert.deepEqual([actions.at(-1).cmd, actions.at(-1).sheet, actions.at(-1).cell], ["show_cell", "DEFS", "F4"]);
// Unfolded, each cell has its own row and buttons again.
find("folder-items", "Show all 4").onclick();
assert.deepEqual(rows().slice(0, 5), [
  "DEFS · F4:F7 A formula was deleted · 4 cells Show in Excel Hide",
  "DEFS!F4 A formula was deleted Show in Excel Copy old formula",
  "DEFS!F5 A formula was deleted Show in Excel Copy old formula",
  "DEFS!F6 A formula was deleted Show in Excel Copy old formula",
  "DEFS!F7 A formula was deleted Show in Excel Copy old formula"]);
// The whole version is reviewed with one button under the list.
assert(!find("folder-items", "It’s intentional"));
assert(!get("folder-seen").hidden);
// Five or fewer: one row each, as before.
await show({...many, mistakes: many.mistakes.slice(0, 5)});
assert.equal(rows().length, 5);
""")


def test_one_way_to_say_each_thing_across_the_screens():
    """Headings have no full stop; a folder is chosen with "Choose a
    folder…" and changed with "Change folder…"; times say "Last checked"."""
    ui = {p.name: p.read_text(encoding="utf-8") for p in UI.glob("*.*") if p.suffix in {".html", ".js"}}
    headings = re.findall(r"<h1[^>]*>([^<]+)</h1>", ui["index.html"])
    setup = ui["setup.js"]
    title = setup[setup.index('$("setup-title").textContent ='):]
    headings += re.findall(r'"([^"]+)"', title[:title.index(";")])
    coverage = ui["coverage.js"]
    heading = coverage[coverage.index("export function folderHeading"):]
    headings += re.findall(r'return "([^"]+)"', heading[:heading.index("\n}\n")])
    assert len(headings) > 20 and "Trust the numbers you work with" in headings
    for text in headings:
        assert not text.rstrip().endswith("."), text
    labels = re.findall(r"<button[^>]*>([^<]+)</button>", ui["index.html"])
    for words in ("Choose folder…", "Choose another folder…", "Change"):
        assert words not in labels, words
    assert {"Choose a folder…", "Change folder…"} <= set(labels)
    assert "Latest completed check" not in "".join(ui.values())
