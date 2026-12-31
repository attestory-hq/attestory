"""One spreadsheet, one row and one count. A spreadsheet open in Excel that
the watched folder also flags shows once in the window: as Excel's row when
Excel's own check found a possible mistake, otherwise as the folder's row.
The tray counts it once too. Display only: findings, severities, codes, JSON
and alert rules don't change."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from test_desktop_calm import SCREEN

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")


def _node(script: str) -> None:
    out = subprocess.run(["node", "--input-type=module", "-e", script], cwd=DESKTOP,
                         check=False, capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr


@needs_node
def test_a_spreadsheet_flagged_by_the_folder_and_open_in_excel_shows_once():
    _node(SCREEN + r"""
const folder = [
  {name:"Plan.xlsx", path:"C:\\Clients\\Plan.xlsx", needs:true, comparable:true, message:"A formula was replaced by a number"},
  {name:"Other.xlsx", path:"C:\\Clients\\Other.xlsx", needs:true, comparable:true, message:"A formula was deleted"},
];
const open = (sentence, mistake, path = "\\\\?\\c:\\clients\\PLAN.xlsx") =>
  [{id:"o", title:"Plan", hover:path, path, sentence, mistake, incomplete:false, onClick(){}}];
const lines = s => s.lines.filter(t => t.startsWith("Plan"));
// Opened, not saved yet: the folder's row stays, Excel's goes.
let s = await screenOf({covered:2, total:2, needs:2}, folder, null, [open("Checked. Save to see what changed", false), []]);
assert.deepEqual(lines(s), ["Plan A formula was replaced by a number ›"], JSON.stringify(s.lines));
assert.equal(s.heading, "2 spreadsheets to check");
// Saved in Excel with a possible mistake: Excel's row, once.
s = await screenOf({covered:2, total:2, needs:2}, folder, null, [open("A formula was replaced by text", true), []]);
assert.deepEqual(lines(s), ["Plan A formula was replaced by text ›"], JSON.stringify(s.lines));
assert.equal(s.heading, "2 spreadsheets to check");
// Another spreadsheet open in Excel: both rows, both counted.
s = await screenOf({covered:2, total:2, needs:2}, folder, null, [open("A formula was replaced by text", true, "/Users/me/Budget.xlsx"), []]);
assert.equal(s.lines.filter(t => t.startsWith("Plan") || t.startsWith("Budget")).length, 2, JSON.stringify(s.lines));
assert.equal(s.heading, "3 spreadsheets to check");
""")


@needs_node
def test_the_tray_counts_a_spreadsheet_flagged_twice_once():
    _node(SCREEN + r"""
import {reviewRows} from "./ui/coverage.js";
const folder = [{path:"C:/West/Plan.xlsx", needs:true, source:"folder"}];
const open = [{path:"c:/west/PLAN.xlsx", mistake:true, source:"open"}];
assert.deepEqual(reviewRows(open, folder).rows, open);
open[0].mistake = false;
assert.deepEqual(reviewRows(open, folder).rows, folder);
""")


@needs_node
def test_the_heading_follows_the_folders_progress():
    """The heading and the line under it come from the same coverage: a
    progress update redraws both, so they never disagree."""
    _node(SCREEN.replace("createFolder(async () => view, async()=>{}", "createFolder(async () => view, listener") + r"""
const handlers = {};
async function listener(name, f) { handlers[name] = f; }
let s = await screenOf({offline:true});
assert.equal(s.heading, "Can’t reach Clients");
// The folder is back and its scan reports progress.
handlers["folder-progress"]({payload: {name:"Clients", covered:0, total:0, scanning:true, progress:[27, 136]}});
assert.notEqual(get("folder-heading").textContent, "Can’t reach Clients");
assert.match(get("folder-notice").textContent, /27 of 136/);
// The first look's progress: the heading says what the line below counts.
s = await screenOf({covered:0, total:136, scanning:true, progress:[1, 136]});
handlers["folder-progress"]({payload: {name:"Clients", covered:98, total:136, first:{total:136, left:38, compares:0}}});
assert.equal(get("folder-heading").textContent, "Checking 136 spreadsheets");
""")


@needs_node
def test_not_watched_and_not_read_are_separate_lines():
    """Over the 500-file limit and couldn't be read need different things
    from the user: each has its own line, never one "32 weren't checked"."""
    _node(SCREEN + r"""
const rows = [{message:"Couldn’t read this spreadsheet"}, {message:"Couldn’t read this spreadsheet"}];
const s = await screenOf({covered:498, total:530, unwatched:30, unavailable:2}, rows);
assert(!s.lines.some(t => /weren’t checked/.test(t)), JSON.stringify(s.lines));
const over = get("folder-rows").children.find(r => text(r) === "30 spreadsheets aren’t watched ›");
const unread = get("folder-rows").children.find(r => text(r) === "2 spreadsheets couldn’t be read ›");
assert(over && unread, JSON.stringify(s.lines));
over.onclick();
let lines = get("folder-rows").children.map(text);
assert(lines.some(t => t.startsWith("30 spreadsheets aren’t watched. Attestory watches up to 500")), JSON.stringify(lines));
assert(!lines.some(t => t.startsWith("F0")), JSON.stringify(lines));
get("folder-rows").children.find(r => text(r) === "2 spreadsheets couldn’t be read ›").onclick();
lines = get("folder-rows").children.map(text);
assert(lines.some(t => t.startsWith("F0 Couldn’t read")) && lines.some(t => t.startsWith("F1 Couldn’t read")), JSON.stringify(lines));
""")


@needs_node
def test_a_spreadsheet_the_first_look_lists_and_open_in_excel_counts_once():
    """"Show in Excel" opens the file, and Excel's own check flags it too:
    still one count."""
    _node(SCREEN + r"""
const first = {earlier:[], mistakes:[{name:"Plan.xlsx", parent:"", text:"A sum adds some cells twice", id:"p", hash:"h"},
  {name:"Budget.xlsx", parent:"", text:"3 cells show #REF!", id:"b", hash:"h"}], unchecked:0, waiting:0};
const open = (firstNeeds, title = "Plan") => [[{id:"o", title, hover:"/x/" + title + ".xlsx", path:"/x/" + title + ".xlsx",
  sentence:"A sum adds some cells twice", mistake:true, incomplete:false, firstNeeds, onClick(){}}], []];
let s = await screenOf({covered:2, total:2}, [], first, open(true));
assert.equal(s.heading, "2 spreadsheets to check");
s = await screenOf({covered:2, total:2}, [], first, open(false, "Other"));
assert.equal(s.heading, "3 spreadsheets to check");
""")


@needs_node
def test_a_spreadsheet_the_first_look_lists_and_saved_with_a_new_mistake_counts_once():
    """Saved after the first look with another possible mistake: the folder's
    row and the first look's row are both shown, and counted once."""
    _node(SCREEN + r"""
const first = {earlier:[], mistakes:[{name:"Plan.xlsx", parent:"", text:"A total counts a subtotal twice", id:"p", hash:"h"},
  {name:"Budget.xlsx", parent:"", text:"3 cells show #REF!", id:"b", hash:"h"}], unchecked:0, waiting:0};
const saved = (id, name) => ({name, parent:"", path:"/x/" + name, job:{id, hash:"h2", base:"h"},
  needs:true, comparable:true, message:"A formula was replaced by a number"});
let s = await screenOf({covered:3, total:3, needs:1}, [saved("p", "Plan.xlsx")], first);
assert.equal(s.heading, "2 spreadsheets to check");
assert(s.lines.some(t => t.startsWith("Plan A formula was replaced by a number")), JSON.stringify(s.lines));
// Another spreadsheet: counted on its own.
s = await screenOf({covered:3, total:3, needs:1}, [saved("o", "Other.xlsx")], first);
assert.equal(s.heading, "3 spreadsheets to check");
""")


@needs_node
def test_tray_routes_to_the_correct_version_and_initial_finding():
    _node(SCREEN + """
const job = {id:"p", hash:"h", base:"b"};
const first = {earlier:[], mistakes:Array.from({length:7}, (_,i) => ({
  id:String(i), hash:"b", name:"Plan"+i+".xlsx", text:"A total counts a subtotal twice"
}))};
const view = {name:"Board", coverage:{covered:9}, choices:[], first, rows:[
  {name:"Other.xlsx",job:{...job,id:"other"},comparable:true,needs:true},
  {name:"Plan.xlsx",job,comparable:true,needs:true}
]};
const ui = createFolder(async (cmd,args) => {
  if (cmd === "folder_bytes") { actions.push(args); return new Uint8Array(1); }
  return view;
}, async()=>{}, ()=>ui.close(), ()=>{});
await ui.start();
ui.reviewTarget({job:{...job,hash:"older"}});
ui.reviewTarget({job:{...job,base:"older"}});
assert.match(text(get("folder-notice")), /review has changed/);
assert.equal(actions.length,0);
const original = document.createElement;
let focused;
document.createElement = tag => ({...original(tag),scrollIntoView(){focused=text(this)}});
ui.reviewTarget({job:{...job,id:"6"},first:true});
assert.match(focused,/Plan6/);
ui.reviewTarget({job,first:false});
await tick();
// Named as everywhere else, without ".xlsx".
assert.equal(get("folder-name").textContent,"Plan");
assert.equal(actions.length,2);
for (const request of actions) assert.deepEqual(request.job, job);
ui.close();
""")
