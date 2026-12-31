""""Some checks couldn't finish" only when a check really failed: a
comparison or first look that failed or stopped halfway, a file that can't
be read, or a saved list that can't be opened. Files only online,
password-protected or too large, and Excel not answering for a moment, are
expected. A disconnected Excel session still leaves folder progress visible. Display only: findings, severities,
codes, JSON and alert rules don't change."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_desktop_setup import STUB

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")
QUIET = "Excel isn’t answering. Attestory will try again."


def _node(script: str) -> None:
    out = subprocess.run(["node", "--input-type=module", "-e", script], cwd=DESKTOP,
                         check=False, capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr


SCREEN = STUB + """
const screenOf = async (coverage, rows = [], first = null, open = [[], []], notice = "") => {
  const view = {name:"Clients", coverage: coverage && {name:"Clients", covered:0, total:0, ...coverage}, count:1, bytes:1,
    choices:[], notice, first, rows: rows.map((r, i) => ({name:"F" + i + ".xlsx", parent:"", job:{id:"f" + i, hash:"h", base:"b"}, ...r}))};
  const ui = createFolder(async () => view, async()=>{}, ()=>{}, ()=>{});
  await ui.start();
  ui.setOpen(...open);
  return {heading: get("folder-heading").textContent, notice: get("folder-notice").textContent,
    lines: get("folder-rows").children.map(text)};
};
"""


@needs_node
def test_the_heading_in_every_case_and_combination():
    _node("""
import assert from 'node:assert/strict';
import {folderHeading as h} from './ui/coverage.js';
const c = {name:"Clients", covered:10, total:10};
const waiting = {...c, awaiting_comparison:1};
assert.equal(h(waiting), "1 spreadsheet waiting to be checked");
assert.equal(h({...c, awaiting_comparison:2}), "2 spreadsheets waiting to be checked");
assert.equal(h(waiting,{paused:true}), "Checking paused");
assert.equal(h(waiting,{mistakes:1}), "1 spreadsheet to check");
assert.equal(h({...c, changed:1, awaiting_comparison:0}), "You’re up to date");
const first = {total:500, left:3, compares:0};
// Normal, and it doesn't go away: the heading counts what is watched,
// and the line under it says why the rest isn't checked.
for (const calm of [{online:1}, {protected:1}, {large:1}, {online:30, protected:2, large:1}, {unwatched:30}])
  assert.equal(h({...c, ...calm}), "Watching 10 spreadsheets", JSON.stringify(calm));
// Real failures.
for (const failed of [{gaps:true}, {unavailable:1}, {stopped:1}, {online:3, gaps:true}])
  assert.equal(h({...c, ...failed}), "Some checks couldn’t finish", JSON.stringify(failed));
assert.equal(h(c, {partial:true}), "Some checks couldn’t finish");
assert.equal(h({offline:true, index_unavailable:true, name:"Folder unavailable"}), "Some checks couldn’t finish");
// The folder can't be reached: say that.
const away = {...c, offline:true};
assert.equal(h(away), "Can’t reach Clients");
assert.equal(h({...away, gaps:true}, {partial:true}), "Can’t reach Clients");
// A possible mistake always wins, then paused, then checking.
for (const state of [away, {...c, gaps:true}, {...c, first}, {...c, online:1}, {scanning:true, progress:[1, 500]}]) {
  assert.equal(h(state, {mistakes:2, paused:true, partial:true, busy:true}), "2 spreadsheets to check");
  assert.equal(h(state, {paused:true, partial:true, busy:true}), "Checking paused");
}
assert.equal(h({...c, first, gaps:true}, {partial:true}), "Checking 500 spreadsheets");
assert.equal(h({...c, first, online:4}), "Checking 500 spreadsheets");
assert.equal(h({scanning:true}, {partial:true}), "Checking spreadsheets…");
assert.equal(h({...c, online:1}, {busy:true}), "Checking spreadsheets…");
assert.equal(h({...c, gaps:true}, {busy:true}), "Some checks couldn’t finish");
// Without a folder: only what is open in Excel.
assert.equal(h(null), "Ready to check your next save");
assert.equal(h(null, {partial:true}), "Some checks couldn’t finish");
""")


@needs_node
def test_the_window_shows_partial_coverage_and_the_row_below():
    _node(SCREEN + """
// Files only online and password-protected have no row of their own.
const rows = [{large:true, message:"Too large to check"}];
const first = {earlier:[], mistakes:[], unchecked:3, waiting:0};
let s = await screenOf({covered:6, total:10, online:2, protected:1, large:1}, rows, first);
assert.equal(s.heading, "Watching 6 spreadsheets");
assert(s.lines.some(t => t.startsWith("4 spreadsheets weren’t checked")), JSON.stringify(s.lines));
s = await screenOf({covered:6, total:7, unavailable:1}, [{message:"Couldn’t read this spreadsheet"}]);
assert.equal(s.heading, "Some checks couldn’t finish");
s = await screenOf({covered:6, total:6, stopped:1});
assert.equal(s.heading, "Some checks couldn’t finish");
s = await screenOf({offline:true});
assert.equal(s.heading, "Can’t reach Clients");
// The heading says it can't be reached; the line under it only what to do.
assert.equal(s.notice, "If you moved or renamed it, choose it again with Change folder in Settings. We’ll keep trying.");
""")


@needs_node
def test_excel_not_answering_keeps_folder_progress_visible():
    _node(SCREEN + f"""
import {{openFailed, waitingLine}} from './ui/coverage.js';
const quiet = "{QUIET}";
const open = [{{id:"a", title:"Plan", hover:"C:/Plan.xlsx", sentence:"No changes", mistake:false, incomplete:false}}];
let s = await screenOf({{covered:6, total:6}}, [], null, [open, [quiet], true]);
assert.equal(s.heading, "Waiting for Excel");
assert.equal(s.lines.filter(t => t === quiet).length, 1, JSON.stringify(s.lines));
s = await screenOf({{covered:6, total:6, first:{{total:6, left:2, compares:0}}}}, [], null, [open, [quiet], true]);
assert.equal(s.heading, "Checking 6 spreadsheets");
// A spreadsheet open in Excel: only a check that failed or stopped halfway.
assert(openFailed({{last:{{outcome:"ERROR"}}}}) && openFailed({{last:{{outcome:"INCOMPLETE"}}}}));
for (const w of [{{unavailable:"Waiting for first save"}}, {{unavailable:"Only .xlsx and .xlsm files can be checked"}},
  {{last:{{outcome:"PASS"}}}}, {{last:{{outcome:"FAIL"}}}}, {{}}])
  assert(!openFailed(w), JSON.stringify(w));
// Not answering isn't paused.
assert.equal(waitingLine(false), "Save it to check it.");
assert.equal(waitingLine(true), "Not checked while paused.");
""")


@needs_node
def test_the_tray_and_the_window_decide_the_same_way():
    _node(SCREEN + """
import {openRows} from "./ui/freshness.js";
document.querySelector = () => ({classList:{add(){}}});
document.querySelectorAll = () => [];
document.addEventListener = () => {};
globalThis.ResizeObserver = class {observe(){}};
globalThis.setInterval = () => {};
for (const id of ["open","settings"]) get(id).addEventListener = (_,fn) => get(id).onclick = fn;
let current, count = 0;
window.__TAURI__ = {core:{invoke:async (cmd,args) => {
  if (cmd === "tray_summary") return current;
  actions.push(args);
}}, event:{listen:async()=>{}}};
const plan = {path:"/East/Plan.xlsx", name:"Plan.xlsx", subfolder:"East",
  last:{outcome:"PASS", headline:"No mistakes found", checked_ms:Date.now()-8000, report:true}};
const job = {id:"p", hash:"h", base:"b"};
const finding = {path:plan.path, message:"A formula was deleted", job, first:false};
const tray = async (workbooks, findings=[], extra={}) => {
  const folder = findings.length ? {name:"Clients", covered:4, total:4, needs:findings.length} : null;
  current = {workbooks, findings, folder, ...extra};
  await import("./ui/popover.js?case=" + count++);
  await tick();
  const app = await screenOf(current.folder, findings.map(f => ({...f, needs:true, comparable:true, name:"Plan.xlsx"})), null,
    [openRows(current), [], !!extra.excel_message, !!extra.paused, extra.discovering], extra.paused ? "Checking paused" : "");
  assert.equal(get("tray-title").textContent,app.heading);
  return text(get("books"));
};
assert.match(await tray([], [finding]), /Plan A formula was deleted/);
assert.doesNotMatch(await tray([plan], [finding]), /No mistakes/);
assert.equal(get("books").children.length,1);
await all(get("books")).find(n => n.tag === "button").onclick();
assert.equal(actions.at(-1).action, "review-folder");
assert.deepEqual(JSON.parse(actions.at(-1).path),{job,first:false});
// A row with a result opens it: no "Check now", as in the window.
const shown = await tray([plan]);
assert.match(shown,/Checked [89]s ago/);
assert.doesNotMatch(shown,/Check now/);
// Without one, "Check now" starts a check.
await tray([{...plan,last:{...plan.last,report:false}}]);
await find("books","Check now").onclick();
assert.deepEqual(actions.at(-1),{action:"check",path:plan.path});
await tray([plan]);
await all(get("books")).find(n=>n.dataset.key?.startsWith("report")).onclick();
assert.deepEqual(actions.at(-1),{action:"report",path:plan.path});
assert.match(await tray([plan,{...plan,subfolder:"",path:"/West/Plan.xlsx"}]),/East.*West/);
const many = Array.from({length:7},(_,i)=>({...plan,name:i+".xlsx",path:i+".xlsx"}));
await tray(many,[finding]);
assert.equal(get("books").children.length,4);
assert.match(text(get("books").children[0]), /deleted/);
assert.equal(get("open").textContent,"View all (8)");
await get("open").onclick();
assert.equal(actions.at(-1).action,"folder");
await tray([],[],{paused:true});
assert.equal(get("tray-title").textContent,"Checking paused");
assert.equal(get("tray-lead").textContent,"");
await tray([],[],{excel_message:"Excel isn’t answering"});
assert.equal(get("tray-title").textContent,"Waiting for Excel");
assert.equal(get("tray-lead").textContent,"");
await tray([{...plan,last:null,unavailable:"Waiting for first save"}]);
assert.equal(get("tray-title").textContent,"Waiting for a save");
await tray([{...plan,last:null}]);
assert.equal(get("tray-title").textContent,"Waiting for a save");
assert.doesNotMatch(await tray([{...plan,checking:true}]),/Checked|Check now|No mistakes/);
assert.doesNotMatch(await tray([plan],[],{paused:true}), /Check now/);
assert.equal(get("resume").hidden,false);
assert.equal(get("pill").textContent,"");
await tray([],[],{discovering:true});
assert.equal(get("tray-title").textContent,"Looking for open spreadsheets…");
assert.equal(get("tray-lead").textContent,"");
assert.equal(get("resume").hidden,true);
const closed = {name:"Plan.xlsx", message:"Final save could not be fully checked", outcome:"INCOMPLETE", reveal:"ref"};
assert.match(await tray([],[],{notices:[closed]}),/Plan .*closed.*Final save/);
assert.equal(get("tray-title").textContent,"Some checks couldn’t finish");
assert.equal(get("tray-lead").textContent,"");
await find("books","Show in folder").onclick();
assert.deepEqual(actions.at(-1),{action:"reveal-closed",path:"ref"});
await tray([],[],{notices:[{...closed,outcome:"FAIL",message:"A formula was deleted"}]});
assert.equal(get("tray-title").textContent,"1 spreadsheet to check");
assert.doesNotMatch(await tray([],[],{notices:[{...closed,reveal:null}]}),/Show in folder/);
for (const unavailable of ["No local copy","Only .xlsx and .xlsm files can be checked"]) {
  await tray([{...plan,unavailable}]);
  assert.equal(get("tray-title").textContent,"Some spreadsheets couldn’t be checked");
  assert.doesNotMatch(text(get("books")), /Checked|No mistakes/);
}
await tray([],[],{folder:{name:"Clients",covered:0,total:5,online:5}});
assert.equal(get("tray-title").textContent,"No spreadsheets checked in this folder");
assert.match(get("tray-lead").textContent,/5 spreadsheets are only online/);
const copies = ["North","South"].map(side=>({...plan,path:"/"+side+"/Reports/Plan.xlsx",subfolder:"Reports"}));
assert.match(await tray(copies),/North\\/Reports.*South\\/Reports/);
assert.match(text(get("folder-rows")),/North\\/Reports.*South\\/Reports/);
await tray([],copies.map((r,i)=>({...finding,path:r.path,job:{...job,id:String(i)}})));
assert.match(text(get("books")),/North\\/Reports.*South\\/Reports/);
// Windows paths: the folders, never the whole path.
const windows = ["2024","2025"].map(year=>({...plan,path:"C:\\\\Clients\\\\"+year+"\\\\Plan.xlsx",subfolder:""}));
const places = await tray(windows);
assert.match(places,/2024.*2025/);
assert.doesNotMatch(places,/Clients/);
""")


def test_nothing_shows_until_the_app_knows_its_screen():
    ui = DESKTOP / "ui"
    page = (ui / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<div id="workspace" hidden>', page)
    assert re.search(r'<h1 id="folder-heading" tabindex="-1"></h1>', page)
    assert re.search(r'<button id="settings" class="plain"[^>]* hidden>', page)
    tray = (ui / "popover.html").read_text(encoding="utf-8")
    assert '<p id="tray-title" class="title"></p>' in tray
    app = (ui / "app.js").read_text(encoding="utf-8")
    # The workspace appears after the folder's first view, unless setup runs.
    body = app[app.index("async function displayPlatform"):]
    body = body[:body.index("\n}\n")]
    assert body.index("await folders.start()") < body.index("reveal()")
    assert "if (welcomed === false) setup.start(platform);" in body
