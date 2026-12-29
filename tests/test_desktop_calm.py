""""Some checks couldn't finish" only when a check really failed: a
comparison or first look that failed or stopped halfway, a file that can't
be read, or a saved list that can't be opened. Files only online,
password-protected or too large, and Excel not answering for a moment, are
normal and leave the heading as it is. Display only: findings, severities,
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
const first = {total:500, left:3, compares:0};
// Normal, and it doesn't go away: "Nothing to check".
for (const calm of [{online:1}, {protected:1}, {large:1}, {online:30, protected:2, large:1}, {unwatched:30}])
  assert.equal(h({...c, ...calm}), "Nothing to check", JSON.stringify(calm));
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
assert.equal(h(null), "Nothing to check");
assert.equal(h(null, {partial:true}), "Some checks couldn’t finish");
""")


@needs_node
def test_the_window_keeps_nothing_to_check_and_the_row_below():
    _node(SCREEN + """
// Files only online and password-protected have no row of their own.
const rows = [{large:true, message:"Too large to check"}];
const first = {earlier:[], mistakes:[], unchecked:3, waiting:0};
let s = await screenOf({covered:6, total:10, online:2, protected:1, large:1}, rows, first);
assert.equal(s.heading, "Nothing to check");
assert(s.lines.some(t => t.startsWith("4 spreadsheets weren’t checked")), JSON.stringify(s.lines));
s = await screenOf({covered:6, total:7, unavailable:1}, [{message:"Couldn’t read this spreadsheet"}]);
assert.equal(s.heading, "Some checks couldn’t finish");
s = await screenOf({covered:6, total:6, stopped:1});
assert.equal(s.heading, "Some checks couldn’t finish");
s = await screenOf({offline:true});
assert.equal(s.heading, "Can’t reach Clients");
assert.equal(s.notice, "We can’t reach Clients. If you moved or renamed it, choose it again with Change in Settings. We’ll keep trying.");
""")


@needs_node
def test_excel_not_answering_leaves_the_folder_heading_alone():
    _node(SCREEN + f"""
import {{openFailed, waitingLine}} from './ui/coverage.js';
const quiet = "{QUIET}";
const open = [{{id:"a", title:"Plan", hover:"C:/Plan.xlsx", sentence:"No changes", mistake:false, incomplete:false}}];
let s = await screenOf({{covered:6, total:6}}, [], null, [open, [quiet]]);
assert.equal(s.heading, "Nothing to check");
assert.equal(s.lines.filter(t => t === quiet).length, 1, JSON.stringify(s.lines));
s = await screenOf({{covered:6, total:6, first:{{total:6, left:2, compares:0}}}}, [], null, [open, [quiet]]);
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


def test_the_tray_and_the_window_decide_the_same_way():
    ui = DESKTOP / "ui"
    popover = (ui / "popover.js").read_text(encoding="utf-8")
    app = (ui / "app.js").read_text(encoding="utf-8")
    for source in (popover, app):
        assert source.count("openFailed") >= 2 and "waitingLine(" in source
        assert "Not checked while paused" not in source
    # The tray's heading takes only open spreadsheets' failures: the folder's
    # come from its counts, in folderHeading, as for the window.
    call = re.search(r"folderHeading\(c, \{(.*?)\}\)", popover, re.DOTALL)
    assert call, popover
    assert "excel_message" not in call.group(1)
    assert not re.search(r"c\?\.(online|protected|large|offline|gaps|unavailable)", popover)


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
