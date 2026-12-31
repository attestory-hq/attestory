"""A quieter, more precise window: each possible mistake shows its edit,
old → new, with "Show in Excel" as quiet text; nothing is said twice;
opening a file shows progress; one clock. Display only: findings,
severities, codes, JSON and alert rules don't change."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from test_desktop_setup import STUB

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")


def _node(script: str) -> None:
    out = subprocess.run(["node", "--input-type=module", "-e", script], cwd=DESKTOP,
                         check=False, capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr


@needs_node
def test_a_mistake_shows_its_edit_and_only_when_the_content_changed():
    _node("""
import assert from 'node:assert/strict';
import {mistakeEdit} from './ui/words.js';
import {openModel} from './ui/open-model.js';
const num = value => ({value_type:"number", value});
// A formula replaced by a number: the formula as written, then the value.
let e = mistakeEdit("=(I10+J10)/2", num(32.5), null, num(32.5));
assert.deepEqual(e.edit, ["=(I10+J10)/2", "32.5"]);
assert.equal(e.editHover, "=(I10+J10)/2 → 32.5");
// A saved result out of date: the formula didn't change, so no edit line.
assert.equal(mistakeEdit("=E10/D10", num(1.1), "=E10/D10", num(1.2)).edit, null);
// A deleted formula reads "empty"; a long formula is cut, in full on hover.
assert.deepEqual(mistakeEdit("=F55-F56", num(3), null, null).edit, ["=F55-F56", "empty"]);
const long = "=SUM(" + "A1,".repeat(30) + "A2)";
e = mistakeEdit(long, num(1), null, num(1));
assert.equal([...e.edit[0]].length, 40);
assert(e.edit[0].endsWith("…"));
assert(e.editHover.startsWith(long + " → "));
// A spreadsheet open in Excel: the same line from its review.
const review = {compared:true, items:[{signature:"s", severity:"blocking", kind:"formula_replaced", location:"P!K10",
  from:"=(I10+J10)/2", to:32.5, title:"Formula replaced"}]};
assert.deepEqual(openModel(review).mistakes[0].edit, ["=(I10+J10)/2", "32.5"]);
// Moved rows: the old and new contents may not be the same cell's.
review.items[0].layoutChanged = true;
assert.equal(openModel(review).mistakes[0].edit, null);
""")


@needs_node
def test_the_file_screen_is_quiet_and_shows_progress_while_comparing():
    _node(STUB + """
const invoke = async (cmd, args) => {
  if (cmd === "folder_bytes") return new Uint8Array(1);
  return {name:"Board",coverage:{covered:1},choices:[],rows:[
    {name:"Plan.xlsx",parent:"",job:{id:"plan",base:"old",hash:"a"},comparable:true,needs:true}]};
};
const ui = createFolder(invoke,async (n,cb)=>{events[n]=cb},()=>ui.close(),()=>{});
ui.setPlatform("macos");
await ui.start();
get("folder-rows").children[0].onclick();
await tick();
// Comparing: the line says so and the bar moves.
assert.equal(get("folder-progress").textContent, "Comparing with your saved copy…");
assert.equal(get("file-progress").hidden, false);
const edited = {...screen, mistakes:[{...screen.mistakes[0], edit:["=B4*C4", "empty"], editHover:"=B4*C4 → empty"}]};
workers[0].onmessage({data:{summary:{complete:true}, html:"", screen:edited}});
await tick();
assert.equal(get("file-progress").hidden, true);
const row = get("folder-items").children.find(r => r.className === "row mistake");
// The edit, old → new, under the sentence; full text on hover.
const edit = all(row).find(n => n.className === "edit");
assert.equal(edit.textContent, "=B4*C4 → empty");
assert.equal(edit.title, "=B4*C4 → empty");
// "Show in Excel" is plain text like the other actions: no coloured button.
const show = all(row).find(n => n.textContent === "Show in Excel");
assert.equal(show.className, "plain");
""")


@needs_node
def test_nothing_on_the_home_screen_is_said_twice():
    _node(STUB + r"""
const now = Date.now();
const view = {name:"Reports", supported:true, choices:[], count:3, bytes:1,
  coverage:{name:"Reports",covered:3,total:3,settling:true,latest_check_ms:now-60000},
  watched:[["A.xlsx",now-1000],["B.xlsx",now-2000],["C.xlsx",now-3000]],
  rows:[{name:"A.xlsx", comparable:true, job:{id:"a",hash:"n",base:"o"}, waiting_until:now+15000},
        {name:"B.xlsx", comparable:true, job:{id:"b"}, message:"3 cells changed.", checked_ms:now-2000}]};
const ui = createFolder(async()=>view, async()=>{}, ()=>{}, ()=>{});
await ui.start();
// A save waiting: one quiet line naming it, nothing to open.
const waiting = get("folder-rows").children.find(n => n.dataset.key === "waiting");
assert.equal(text(waiting), "1 waiting to be checked A");
assert(!all(waiting).some(n => n.onclick));
// A change listed above isn't repeated under Recent activity; the others are.
const recent = get("recent-files").children.map(text);
assert(!recent.some(line => /^(A|B)\b/.test(line)), recent.join(" | "));
assert(recent.some(line => /^C\b/.test(line)), recent.join(" | "));
""")


@needs_node
def test_one_clock_and_none_while_the_folder_is_out_of_reach():
    _node("""
import assert from 'node:assert/strict';
import {freshness} from './ui/screens.js';
const node = () => ({hidden:false, children:[], replaceChildren(...xs){this.children=xs}, append(...xs){this.children.push(...xs)}});
globalThis.document = {createElement: tag => ({tag, dataset:{}, children:[], append(...xs){this.children.push(...xs)}})};
const words = n => [n, ...(n.children ?? [])].flatMap(x => x === n ? [x.textContent ?? ""] : [x.textContent ?? "", ...(x.children ?? []).map(y => y.textContent ?? "")]).join("");
const now = Date.now();
// The latest of the folder's check and Excel's, under one label.
let n = node();
freshness(n, {covered:1, latest_check_ms:now - 600000}, [{checked:now - 5000}], false);
assert.equal(n.hidden, false);
assert.match(words(n), /^Last checked /);
assert.equal(Number(n.children[0].children[0].dataset.ms), now - 5000);
// Out of reach: no time at all, not even Excel's.
n = node();
freshness(n, {offline:true, latest_check_ms:now - 600000}, [{checked:now - 5000}], false);
assert.equal(n.hidden, true);
""")


def test_lime_is_only_behind_the_pictures():
    ui = DESKTOP / "ui"
    for path in ui.iterdir():
        if path.suffix in {".js", ".html"}:
            text = path.read_text(encoding="utf-8")
            assert '"go")' not in text and 'class="go"' not in text, path.name
    css = "".join((ui / name).read_text(encoding="utf-8") for name in ("style.css", "brand.css", "popover.css"))
    assert "button.go" not in css
    assert "button.jump { background" not in css


@needs_node
def test_recent_activity_names_a_place_as_the_window_does():
    _node(STUB + r"""
const now = Date.now();
const view = {name:"Reports", supported:true, choices:[], count:1, bytes:1,
  coverage:{name:"Reports",covered:1,total:1,latest_check_ms:now-1000},
  watched:[["Team/Headcount plan.xlsx",now-1000]], rows:[]};
const ui = createFolder(async()=>view, async()=>{}, ()=>{}, ()=>{});
await ui.start();
const recent = get("recent-files").children.map(text);
assert(recent.some(line => line.startsWith("Team / Headcount plan")), recent.join(" | "));
""")


def test_details_in_a_dark_window_takes_the_windows_colours():
    """The report's stylesheet is the core's, drawn for a light page. In a
    dark window a second sheet, after it in the report's shadow root, gives
    every colour the core fixes a colour from brand.css."""
    import re

    ui = DESKTOP / "ui"
    folder = (ui / "folder.js").read_text(encoding="utf-8")
    assert '<link rel="stylesheet" href="vendor/receipt.css"><link rel="stylesheet" href="receipt-dark.css">' in folder
    dark = (ui / "receipt-dark.css").read_text(encoding="utf-8")
    body = dark.split("@media (prefers-color-scheme: dark) {", 1)[1]
    core = (DESKTOP.parent / "web/attestory-core.mjs").read_text(encoding="utf-8")
    receipt = core.split("export const RECEIPT_CSS = `", 1)[1].split("`;", 1)[0]
    hex_value = re.compile(r"#[0-9a-fA-F]{3,8}\b")
    # The core's own variables: each one it sets to a colour is set again.
    for name, value in re.findall(r"(--[\w-]+):([^;}]+)", receipt):
        if hex_value.search(value):
            assert re.search(re.escape(name) + r":\s*var\(--", body), name
    # Colours written into a rule: that rule's selector and property again.
    for selectors, block in re.findall(r"([^{}]+)\{([^}]*)\}", receipt):
        for prop, value in re.findall(r"(color|background)\s*:\s*([^;]+)", block):
            if not hex_value.search(value):
                continue
            for selector in selectors.split(","):
                rule = re.search(r"[^{}]*" + re.escape(selector.strip()) + r"\b[^{}]*\{([^}]*)\}", body)
                assert rule and re.search(prop + r"\s*:\s*var\(--", rule.group(1)), (selector.strip(), prop)


@needs_node
def test_first_look_rows_leave_the_time_to_the_heading():
    _node(STUB + r"""
const now = Date.now();
const mistakes = [{name:"Forecast.xlsx", parent:"", text:"14 cells show #REF!", checked_ms:now-600000},
                  {name:"Cash.xlsx", parent:"", text:"1 cell shows #DIV/0!", checked_ms:now-590000}];
const view = {name:"Clients", supported:true, choices:[], rows:[], coverage:{name:"Clients",covered:9,total:9,latest_check_ms:now-1000},
  first:{earlier:[], mistakes, unchecked:0, waiting:0, next:null}};
const ui = createFolder(async()=>view, async()=>{}, ()=>{}, ()=>{});
await ui.start();
const lines = text(get("first-lines"));
assert.doesNotMatch(lines, /ago|Checked/, lines);
assert.match(lines, /Forecast 14 cells show #REF!/, lines);
""")


def test_a_possible_mistakes_tile_sits_by_the_name_in_every_row():
    style = (DESKTOP / "ui/style.css").read_text(encoding="utf-8")
    assert "button.row.mistake .tile { align-self: flex-start; }" in style
    assert style.index("button.row .tile { align-self: center; }") < style.index("button.row.mistake .tile")
