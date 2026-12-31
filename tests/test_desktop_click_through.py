"""What a click-through of the app found, each kept fixed: every button does
what it says, and the screen around it agrees with it."""
import shutil
import subprocess
from pathlib import Path

import pytest

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
UI = DESKTOP / "ui"

STUB = """
import assert from 'node:assert/strict';
import {createFolder} from './ui/folder.js';
const nodes = new Map(), events = {}, workers = [], actions = [], copies = [];
const receipt = {replaceChildren(){this.innerHTML = ""}};
function node(tag) {
  return {tag, dataset:{}, attachShadow(){return receipt}, removeAttribute(){}, setAttribute(){}, classList:{toggle(){}}, focus(){},
    append(...xs){(this.children ??= []).push(...xs)}, replaceChildren(...xs){this.children=xs},
    add(o){(this.options ??= []).push(o)}, replaceWith(x){this.replaced = x}};
}
function get(id) {
  if (!nodes.has(id)) nodes.set(id, node());
  return nodes.get(id);
}
const all = n => [n, ...(n.children ?? []).flatMap(all)];
const text = n => all(n).map(x => x.textContent ?? "").join(" ").replace(/ +/g, " ").trim();
const find = (root, label) => all(get(root)).find(n => n.textContent === label);
globalThis.document = {getElementById:get, createElement:node};
globalThis.window = {scrollTo(){}};
globalThis.Option = class { constructor(label, value){ this.label = label; this.value = value; } };
globalThis.Worker = class {
  constructor(){workers.push(this)}
  postMessage(data){this.sent = data}
  terminate(){this.stopped = true}
};
const tick = () => new Promise(resolve => setImmediate(resolve));
"""


def _node(script: str) -> None:
    subprocess.run(["node", "--input-type=module", "-e", STUB + script], cwd=DESKTOP, check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_watching_the_same_folder_again_checks_it_again():
    """Stop watching, then choose the same folder in the same session: its
    first look runs again, instead of waiting at "0 of 5 checked"."""
    _node("""
let first = {earlier:[], mistakes:[], unchecked:0, waiting:1, next:{token:"p.h", older:null}};
let watching = true;
const invoke = async (cmd, args) => {
  if (cmd === "folder_copy") { copies.push(args.token); return new Uint8Array(1); }
  actions.push(args);
  if (args.action === "stop") watching = false;
  if (args.action === "choose") watching = true;
  // After "Stop watching" there is no folder.
  if (!watching) return {name:null, coverage:null, choices:[], rows:[], first:null};
  return {name:"Clients", coverage:{covered:1, total:1}, choices:[], rows:[], first};
};
const ui = createFolder(invoke, async (n, cb) => { events[n] = cb; }, () => ui.close(), () => {});
await ui.start();
await tick(); await tick();
assert.deepEqual(copies, ["p.h"]);
workers.at(-1).onmessage({data:{ready:true}});
workers.at(-1).onmessage({data:{found:{complete:true, blocking:0, text:""}}});
await tick(); await tick();
first = {...first, waiting:0, next:null};
await ui.refresh();
// The same files, the same copies, in another watch of the same folder.
await ui.refresh("stop");
first = {...first, waiting:1, next:{token:"p.h", older:null}};
await ui.refresh("choose");
await tick(); await tick();
assert.deepEqual(copies, ["p.h", "p.h"]);
workers.at(-1).onmessage({data:{ready:true}});
first = {...first, waiting:0, next:null};
workers.at(-1).onmessage({data:{found:{complete:true, blocking:0, text:""}}});
await tick(); await tick();
""")


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_the_line_under_the_heading_counts_as_the_heading():
    """With the first look's possible mistakes and a file not checked, the
    line under the heading stays the same on every redraw: it never switches
    to the reasons and back."""
    _node("""
const mistakes = [{id:"a", name:"Plan.xlsx", parent:"", text:"1 cell shows #REF!", key:"/w/plan.xlsx"}];
const cover = {name:"Rich", covered:11, total:13, large:1, unavailable:1};
const invoke = async (cmd, args) => {
  actions.push(args);
  return {name:"Rich", coverage:cover, choices:[], first:{earlier:[], mistakes, unchecked:0, waiting:0, next:null},
    rows:[{name:"Huge.xlsx", job:{id:"h", hash:"", base:""}, large:true}]};
};
const ui = createFolder(invoke, async (n, cb) => { events[n] = cb; }, () => ui.close(), () => {});
await ui.start();
const said = get("folder-notice").textContent;
assert.equal(said, "Watching 11 spreadsheets in Rich.");
await events["folder-progress"]({payload: cover});
assert.equal(get("folder-notice").textContent, said);
""")


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_paused_is_said_on_the_home_screen_with_resume():
    """Paused with possible mistakes listed: the heading keeps the count, the
    line under it says checking is paused, and Resume is right there."""
    _node("""
const invoke = async (cmd, args) => {
  actions.push(args);
  return {name:"Board", coverage:{covered:2, total:2, needs:1}, choices:[], notice:"Checking paused",
    rows:[{name:"Plan.xlsx", job:{id:"plan", base:"old", hash:"a"}, comparable:true, needs:true, message:"A formula was deleted"}]};
};
const ui = createFolder(invoke, async () => {}, () => ui.close(), () => {});
await ui.start();
ui.setOpen([], [], false, true);
assert.equal(get("folder-heading").textContent, "1 spreadsheet to check");
assert.equal(get("folder-notice").textContent, "Checking paused. Nothing is checked until you resume.");
assert.equal(get("home-resume").hidden, false);
ui.setOpen([], [], false, false);
assert.equal(get("home-resume").hidden, true);
""")
    page = (UI / "index.html").read_text(encoding="utf-8")
    app = (UI / "app.js").read_text(encoding="utf-8")
    assert '<button id="home-resume" class="plain" hidden>Resume checking</button>' in page
    assert '$("home-resume").onclick = () => setPaused($("home-resume"), false);' in app


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_a_wrong_earlier_file_is_undone_from_its_screen():
    """Compared with an earlier file the person chose, the file's screen
    offers "Not the same file"; a file compared with its own copy doesn't."""
    _node("""
let paired = true;
const invoke = async (cmd, args) => {
  if (cmd === "folder_bytes") return new Uint8Array(1);
  actions.push(args);
  return {name:"Board", coverage:{covered:1, total:1}, choices:[],
    rows:[{name:"Trading v2.xlsx", job:{id:"t", base:"old", hash:"a"}, comparable:true, needs:true, paired}]};
};
const ui = createFolder(invoke, async () => {}, () => ui.close(), () => {});
await ui.start();
const screen = {complete:true, changes:[], mistakes:[{location:"Plan!F4", name:"Fee", sentence:"A formula was deleted"}]};
const show = async () => {
  get("folder-rows").children[0].onclick();
  await tick();
  workers.at(-1).onmessage({data:{summary:{complete:true, review:true, blocking:true}, html:"report", screen}});
  await tick();
};
await show();
const undo = find("folder-items", "Not the same file");
assert(undo);
await undo.onclick();
await tick();
assert.equal(actions.find(a => a.action === "unpair").job.id, "t");
// Back to the list, where the file is new again.
assert.equal(get("folder-details").hidden, true);
paired = false;
await ui.refresh();
await show();
assert(!find("folder-items", "Not the same file"));
""")


def test_settings_say_what_setup_says_about_signing_in():
    """Outside Applications, Settings has no switch that can't work: the same
    sentence as setup, instead of an error after the click. A message is
    cleared when its screen goes, and Settings opens at its top."""
    app = (UI / "app.js").read_text(encoding="utf-8")
    page = (UI / "index.html").read_text(encoding="utf-8")
    setup = (UI / "setup.js").read_text(encoding="utf-8")
    hint = "To start Attestory when you sign in, move it to Applications first."
    assert hint in app and hint in setup
    assert '<p id="login-hint" class="lead" hidden></p>' in page
    assert 'await invoke("can_launch_at_login")' in app
    opened = app[app.index("async function openSettings"):app.index('$("settings").onclick')]
    closed = app[app.index("function closeSettings"):app.index("async function openSettings")]
    assert 'window.scrollTo(0, 0)' in opened
    for screen in (opened, closed):
        assert '$("active-status").textContent = "";' in screen


def test_details_use_the_screens_words():
    """The full report says what the file's screen says: "Show in Excel" and
    "It's intentional", not a second name for each."""
    view = (UI / "review-view.js").read_text(encoding="utf-8")
    assert "Go to cell" not in view and "Mark as intentional" not in view
    assert ">Show in Excel</button>" in view and '"It’s intentional"' in view
    # One change: "Click it to see it in Excel.", not "Click one".
    folder = (UI / "folder.js").read_text(encoding="utf-8")
    assert '(changes.length === 1 ? ". Click it" : ". Click one") + " to see it in "' in folder


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_escape_cancels_a_question_before_leaving_its_screen():
    """Escape closes the innermost thing: "Stop watching?" and "Mark as
    reviewed?" are cancelled first, the screen closes on the next Escape."""
    app = (UI / "app.js").read_text(encoding="utf-8")
    start = app.index('document.addEventListener("keydown", event => {')
    handler = app[start:app.index("\n});", start) + 4]
    script = """
import assert from 'node:assert/strict';
const shown = {}, log = [];
const $ = id => ({get hidden() { return !shown[id]; }, click() { log.push("cancel " + id); shown[id.replace("-keep", "-confirm")] = false; }});
const closeSettings = () => { log.push("close settings"); shown.preferences = false; };
const closeReport = () => { log.push("close file"); shown["folder-details"] = false; };
let listener;
const document = {addEventListener(kind, f) { listener = f; }};
HANDLER
const escape = () => listener({key: "Escape"});
Object.assign(shown, {preferences: true, "stop-confirm": true});
escape(); escape();
Object.assign(shown, {"folder-details": true, "folder-confirm": true});
escape(); escape();
listener({key: "Enter"});
assert.deepEqual(log, ["cancel stop-keep", "close settings", "cancel folder-keep", "close file"]);
""".replace("HANDLER", handler)
    out = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60, check=False)
    assert out.returncode == 0, out.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_a_save_waiting_for_the_folder_is_excels_row_while_open():
    """Saved in Excel and checked there: no second row for the same file in
    the folder's list, waiting or checked, and "Mark as reviewed" counts
    only the rows shown: here the one other, named on its own row. A file not open keeps its row."""
    _node("""
const waiting = (name, id) => ({name, path:"/w/" + name, job:{id, base:"b", hash:"h"}, comparable:true, changed:1,
  message:"Saved. Waiting to be checked."});
let rows = [waiting("Q3 Forecast.xlsx", "q"), waiting("Plan.xlsx", "p")];
const invoke = async (cmd, args) => {
  actions.push(args);
  return {name:"Board", coverage:{covered:2, total:2}, choices:[], rows};
};
const ui = createFolder(invoke, async () => {}, () => ui.close(), () => {});
await ui.start();
assert(find("folder-rows", "2 changed"));
ui.setOpen([{id:1, path:"/W/Q3 Forecast.xlsx", title:"Q3 Forecast", name:"Q3 Forecast.xlsx", mistake:true, result:true,
  message:"A formula was replaced by a number", checked:true}]);
assert(find("folder-rows", "Plan"));
assert(!find("folder-rows", "1 other changed"));
// Checked by the folder since, with nothing to confirm: still Excel's row.
const checked = r => ({...r, checked_ms:5, bulk:true, message:"1 cell changed."});
rows = [checked(waiting("Q3 Forecast.xlsx", "q")), checked(waiting("Plan.xlsx", "p"))];
await ui.refresh();
assert(find("folder-rows", "Plan"));
assert(!find("folder-rows", "1 other changed"));
assert.equal(get("folder-all").textContent, "Mark as reviewed");
""")


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_its_intentional_in_excel_reaches_the_folder():
    """"It’s intentional" on Excel's row: the window sends what is set aside,
    by rule and cell, and the folder's comparison names its possible
    mistakes the same way, so the same file stops counting as to check."""
    app = (UI / "app.js").read_text(encoding="utf-8")
    start = app.index("const flaggedKeys = ")
    helper = app[start:app.index(";\n", app.index("const asideKeys = ")) + 2]
    assert "aside: asideKeys(review, ignored), flagged: flaggedKeys(review)});" in app
    assert "aside: review ? asideKeys(review, ignored) : null, flagged: review ? flaggedKeys(review) : null," in app
    subprocess.run(["node", "--input-type=module", "-e", """
import assert from 'node:assert/strict';
import {alertKey} from './ui/review.js';
import {folderSummary} from './ui/folder-report.js';
HELPER
const finding = {severity:"blocking", code:"formula_replaced", kind:"formula_replaced", location:"Sheet1!E11",
  title:"A formula was replaced by a number"};
const review = {items:[{...finding, signature:"s1"}, {...finding, location:"Sheet1!F11", signature:"s2"},
  {...finding, severity:"review", location:"Sheet1!G11", signature:"s3"}]};
assert.deepEqual(asideKeys(review, new Set(["s1", "s3"])), ['["formula_replaced","Sheet1!E11"]']);
assert.deepEqual(asideKeys(review, new Set()), []);
// What it lists, set aside or not: only possible mistakes.
assert.deepEqual(flaggedKeys(review), ['["formula_replaced","Sheet1!E11"]', '["formula_replaced","Sheet1!F11"]']);
const summary = folderSummary({outcome:"FAIL", checks:[], findings:[finding], direct_edits:[]});
assert.deepEqual(summary.mistakes, asideKeys(review, new Set(["s1"])));
""".replace("HELPER", helper)], cwd=DESKTOP, check=True)
