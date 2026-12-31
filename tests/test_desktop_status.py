"""What the desktop window and tray say about a watched folder must be true:
never "You’re up to date" while the first look still runs, a large file only
"changed" once it did, files over the 500 limit can be read, and a damaged
saved list doesn't blame the folder. Display and scheduling only: findings,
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


# The window with one view, and what it says.
SCREEN = STUB + """
const screenOf = async (coverage, rows = [], first = null, notice = "") => {
  const view = {name:"Clients", coverage:{name:"Clients", covered:0, total:0, ...coverage}, count:1, bytes:1,
    choices:[], notice, first, rows: rows.map((r, i) => ({name:"F" + i + ".xlsx", parent:"", job:{id:"f" + i, hash:"h", base:"b"}, ...r}))};
  const ui = createFolder(async () => view, async()=>{}, ()=>{}, ()=>{});
  await ui.start();
  return {heading: get("folder-heading").textContent, notice: get("folder-notice").textContent,
    lines: get("folder-rows").children.map(text), ui};
};
"""


@needs_node
def test_never_nothing_to_check_before_the_first_look_is_done():
    _node(SCREEN + """
import {folderHeading, folderLead} from './ui/coverage.js';
// Reading the folder, after choosing it or after a restart: how many, once known.
let s = await screenOf({scanning:true});
assert.equal(s.heading, "Checking spreadsheets…");
assert.equal(s.notice, "Finding spreadsheets…");
s = await screenOf({scanning:true, progress:[12, 500]});
assert.equal(s.heading, "Checking 500 spreadsheets");
assert.equal(s.notice, "Reading the folder · 12 of 500");
// The first look: how many are checked, until it is done.
const first = {total:500, left:320, compares:4};
s = await screenOf({covered:500, total:500, first});
assert.equal(s.heading, "Checking 500 spreadsheets");
assert.equal(s.notice, "180 of 500 checked");
s = await screenOf({covered:500, total:500, first:{total:500, left:0, compares:4}});
assert.equal(s.heading, "Checking 500 spreadsheets");
assert.equal(s.notice, "Comparing earlier versions");
s = await screenOf({covered:1, total:1, first:{total:1, left:1, compares:0}});
assert.equal(s.heading, "Checking 1 spreadsheet");
// A possible mistake found meanwhile comes first; the line stays the same.
s = await screenOf({covered:500, total:500, needs:1, first},
  [{comparable:true, needs:true, message:"A formula was deleted"}]);
assert.equal(s.heading, "1 spreadsheet to check");
assert.equal(s.notice, "180 of 500 checked");
// Paused: still not done, and not "You’re up to date".
s = await screenOf({covered:500, total:500, first}, [], null, "Checking paused");
assert.equal(s.heading, "Checking paused");
// The heading says it is paused; the line under it, what that means, with
// "Resume checking" right there.
assert.equal(s.notice, "Nothing is checked until you resume.");
// Done.
s = await screenOf({covered:500, total:500});
assert.equal(s.heading, "You’re up to date");
assert.equal(s.notice, "Watching 500 spreadsheets in Clients.");
// The tray says the same.
assert.equal(folderHeading({scanning:true, progress:[3, 500]}), "Checking 500 spreadsheets");
assert.equal(folderHeading({covered:500, first}), "Checking 500 spreadsheets");
assert.equal(folderHeading({covered:500, first}, {mistakes:2}), "2 spreadsheets to check");
assert.equal(folderHeading({covered:500, first}, {paused:true}), "Checking paused");
// A check that couldn't finish: said once the first look is done.
assert.equal(folderHeading({covered:500, first}, {partial:true}), "Checking 500 spreadsheets");
assert.equal(folderHeading({covered:500}, {partial:true}), "Some checks couldn’t finish");
assert.equal(folderHeading({covered:500}, {busy:true}), "Checking spreadsheets…");
assert.equal(folderHeading({covered:500}), "You’re up to date");
assert.equal(folderLead({name:"Clients", covered:500, first}, false), "180 of 500 checked");
// Never two lines that alternate: the same with or without a possible mistake.
assert.equal(folderLead({name:"Clients", covered:500, first}, false, 3), "180 of 500 checked");
// About how long is left, rounded, once Rust can tell the pace.
const lead = eta_ms => folderLead({name:"Clients", covered:500, first:{...first, eta_ms}}, false);
assert.equal(lead(null), "180 of 500 checked");
assert.equal(lead(45000), "180 of 500 checked · less than a minute left");
assert.equal(lead(125000), "180 of 500 checked · about 2 min left");
assert.equal(lead(3 * 3600000), "180 of 500 checked · about 3 h left");
assert.equal(folderLead({name:"Clients", covered:500}, false), "Watching 500 spreadsheets in Clients.");
""")


@needs_node
def test_the_popover_uses_the_same_heading():
    source = (DESKTOP / "ui" / "popover.js").read_text(encoding="utf-8")
    assert "folderHeading(" in source and "folderLead(" in source
    assert '"You’re up to date"' not in source


@needs_node
def test_the_first_look_rests_between_checks_but_a_change_does_not_wait():
    _node(STUB + """
const asked = [];
let next = {token:"a.h", older:null}, job = null;
const invoke = async (cmd, args) => {
  if (cmd === "folder_copy") { asked.push("lint " + args.token); return new Uint8Array(1); }
  if (cmd === "folder_bytes") { if (args.prior) asked.push("compare " + args.job.id); return new Uint8Array(1); }
  actions.push(args);
  return {name:"Clients", coverage:{name:"Clients", covered:2, first:{total:2, left:2, compares:0}},
    choices:[], rows:[], next: job, first:{earlier:[], mistakes:[], unchecked:0, waiting:2, next}};
};
const ui = createFolder(invoke, async()=>{}, ()=>{}, ()=>{});
await ui.start();
await tick(); await tick();
assert.deepEqual(asked, ["lint a.h"]);
// The check takes 100 ms.
await new Promise(r => setTimeout(r, 100));
next = {token:"b.h", older:null};
workers.at(-1).onmessage({data:{found:{complete:true, blocking:0, text:""}}});
for (let i = 0; i < 5; i++) await tick();
// It rests before the next one: about twice as long as the check took.
assert.deepEqual(asked, ["lint a.h"]);
await new Promise(r => setTimeout(r, 120));
await ui.refresh(); await tick(); await tick();
assert.deepEqual(asked, ["lint a.h"]);
// A changed file doesn't wait for the rest.
job = {id:"c", hash:"h", base:"b"};
await ui.refresh(); await tick(); await tick();
assert.deepEqual(asked, ["lint a.h", "compare c"]);
workers.at(-1).onmessage({data:{summary:{complete:true, blocking:false, text:"x", alerts:[]}}});
job = null;
for (let i = 0; i < 5; i++) await tick();
// After the rest, the first look goes on by itself.
await new Promise(r => setTimeout(r, 400));
for (let i = 0; i < 5; i++) await tick();
assert.deepEqual(asked, ["lint a.h", "compare c", "lint b.h"]);
ui.interrupt();
""")


@needs_node
def test_a_large_file_isnt_checked_and_isnt_unreadable():
    _node(SCREEN + """
import {coverage} from './ui/coverage.js';
const rows = [{large:true, message:"Too large to check"}, {large:true, message:"Changed, but too large to compare"},
  {message:"Couldn’t read this spreadsheet"}];
// Not checked, so not "You’re up to date".
const s = await screenOf({covered:4, total:7, large:2, unavailable:1}, rows);
assert.equal(s.heading, "Some checks couldn’t finish");
// Every reason once, under the heading, the unreadable one included.
assert.equal(s.notice, "3 spreadsheets weren’t checked: too large, couldn’t be read.");
const fold = get("folder-rows").children.find(r => text(r).startsWith("3 spreadsheets weren’t checked"));
fold.onclick();
const lines = get("folder-rows").children.map(text);
// Opened: the files, each with its reason, not the reasons again.
assert(!lines.some(t => /too large to check\\.|couldn’t be read\\./.test(t)), JSON.stringify(lines));
assert(lines.some(t => t.startsWith("F0 Too large to check")));
assert(lines.some(t => t.startsWith("F1 Changed, but too large to compare")));
assert.equal(coverage({covered:4, large:1}).text, "Watching 4 spreadsheets · 1 spreadsheet is too large to check");
assert(!coverage({covered:4, large:1}).limited);
const one = await screenOf({covered:4, total:5, large:1}, rows.slice(0, 1));
assert(one.lines.some(t => t.startsWith("1 spreadsheet is too large to check")), JSON.stringify(one.lines));
""")


@needs_node
def test_files_over_the_limit_are_said_once_with_a_smaller_folder():
    _node(SCREEN + """
import {coverage} from './ui/coverage.js';
const s = await screenOf({covered:500, total:530, unwatched:30});
// The heading states the actual scope without implying a failed check.
assert.equal(s.heading, "Watching 500 spreadsheets");
const fold = get("folder-rows").children.find(r => text(r).startsWith("30 spreadsheets aren’t watched"));
assert(fold, JSON.stringify(s.lines));
fold.onclick();
const lines = get("folder-rows").children.map(text);
const said = lines.filter(t => t.includes("Attestory watches up to 500"));
// Opened, the line says why and what to do, without saying its title again.
assert.deepEqual(said, ["Attestory watches up to 500, the most recently changed. " +
  "To watch the others, choose a smaller folder in Settings."]);
assert(!lines.some(t => /couldn’t be read|storage limit/.test(t)));
assert.equal(coverage({covered:500, unwatched:30}).text, "Watching 500 spreadsheets · 30 spreadsheets aren’t watched");
assert(!coverage({covered:500, unwatched:30}).limited);
// The saved copies' size limit is said the same way, with its own reason.
await screenOf({covered:200, total:230, full:30});
get("folder-rows").children.find(r => text(r).startsWith("30 spreadsheets aren’t watched")).onclick();
assert(get("folder-rows").children.map(text).some(t => t ===
  "Attestory keeps up to 2 GB of copies. To watch the others, choose a smaller folder in Settings."));
""")


@needs_node
def test_a_damaged_saved_list_doesnt_blame_the_folder():
    _node(SCREEN + """
const s = await screenOf({index_unavailable:true, offline:true, name:"Folder unavailable"}, [], null,
  "Local index unavailable. Stop watching to remove its copies.");
assert.doesNotMatch(s.notice + " " + s.lines.join(" "), /can’t reach/);
assert.equal(s.notice, "We can’t open the saved list. In Settings, stop watching to delete the saved copies, then choose the folder again.");
// A folder that really is gone still says so, once: in the heading.
const gone = await screenOf({offline:true});
assert.equal(gone.heading, "Can’t reach Clients");
assert.equal(gone.notice, "If you moved or renamed it, choose it again with Change folder in Settings. We’ll keep trying.");
""")


@needs_node
def test_home_separates_scans_from_checks_and_clears_old_files():
    _node(STUB + r"""
let view = {name:"Reports", supported:true, choices:[], rows:[], count:4, bytes:1,
  coverage:{name:"Reports",covered:4,total:4,checked:Date.now()},
  watched:[["A.xlsx",0],["East/B.xlsx",0],["West/B.xlsx",0],["D.xlsx",0]]};
const ui = createFolder(async()=>view, async()=>{}, ()=>{}, ()=>{});
await ui.start();
assert.match(text(get("home-time")), /Folder scanned/);
assert(get("recent").hidden);
get("watched").open=true;
get("watched").ontoggle();
assert.equal(get("watched-files").children.length,4);
assert.match(text(get("watched-files")), /East\/B.xlsx.*West\/B.xlsx/);
view.watched.forEach((entry,i)=>entry[1]=Date.now()-5000+i);
view.coverage.latest_check_ms=view.watched[3][1];
await ui.refresh();
assert.match(text(get("home-time")), /^Last checked /);
view.watched[3][2] = true;
await ui.refresh();
assert(!get("recent-files").children.some(line=>text(line).startsWith("D ")));
view.watched[3][2] = false;
await ui.refresh();
assert.equal(get("recent-files").children.length,3);
// Named as open spreadsheets are, without ".xlsx".
assert.match(text(get("recent-files").children[0]), /^D \d+s ago$/);
// Newest first.
assert.match(text(get("recent-files")), /West \/ B.*East \/ B/);
assert.doesNotMatch(text(get("recent-files")), /\.xlsx/);
// Open in Excel and in the folder: listed once, with the open check's words.
// One clock: the latest check, here Excel's, not a second "folder" time.
ui.setOpen([{id:"d", title:"D", place:"", checked:Date.now(), sentence:"No problems found"}]);
assert.match(text(get("home-time")), /^Last checked just now$/);
const listed = get("recent-files").children.map(text);
assert.equal(listed.filter(line => /^D\b/.test(line)).length, 0, listed.join(" | "));
assert.match(text(get("folder-rows")), /D No problems found/);
ui.setOpen([]);
// What needs a look is listed above with its own words, never here as if
// it had simply been checked: a changed file and a first-look mistake.
view.rows=[{name:"D.xlsx", parent:"", needs:true, comparable:true, message:"A formula was deleted",
  checked_ms:Date.now(), job:{id:"d", hash:"h", base:"b"}}];
view.first={earlier:[], mistakes:[{name:"B.xlsx", parent:"East", text:"2 cells show #REF!", id:"b", hash:"h",
  checked_ms:Date.now()}], unchecked:0, waiting:0, next:null};
await ui.refresh();
assert(get("home-time").hidden);
const recent = get("recent-files").children.map(text);
assert(!recent.some(line => /^D\b/.test(line) || /^East \/ B/.test(line)), recent.join(" | "));
assert(recent.some(line => /^West \/ B/.test(line)) && recent.some(line => /^A\b/.test(line)), recent.join(" | "));
// Open in Excel with a possible mistake: not here either.
view.rows=[]; delete view.first;
await ui.refresh();
ui.setOpen([{id:"a", title:"A", place:"", checked:Date.now(), sentence:"A formula was deleted", mistake:true}]);
assert(!get("recent-files").children.map(text).some(line => /^A\b/.test(line)));
ui.setOpen([]);
view={supported:true,switched:true,rows:[],choices:[],watched:[],count:0,bytes:0};
await ui.refresh();
assert(get("watched").hidden && get("recent").hidden && get("home-time").hidden);
assert.equal(get("watched-files").children.length,0);
assert.equal(get("recent-files").children.length,0);
assert(!get("home-choose").hidden);
await ui.refresh();
assert.match(text(get("folder-notice")), /Save a spreadsheet in Excel/);
assert(get("home-art").hidden);
""")


@needs_node
def test_one_bar_from_the_first_file_read_to_the_last_check():
    _node(r"""
import assert from 'node:assert/strict';
import {progress} from './ui/coverage.js';
const bar = {hidden: true, removeAttribute(name) { delete this[name]; }};
const first = {total:500, left:320, compares:4};
// Reading the folder: it moves, without a value.
progress(bar, {scanning:true, progress:[3, 500]});
assert(!bar.hidden);
assert.equal(bar.value, undefined);
// Checking: it fills, and doesn't start over at the count of the folder.
progress(bar, {covered:500, first});
assert.deepEqual([bar.value, bar.max], [180, 500]);
// Comparing earlier versions after the last check: it moves again.
progress(bar, {covered:500, first:{...first, left:0}});
assert.equal(bar.value, undefined);
// Paused, out of reach or done: no bar.
for (const [c, paused] of [[{covered:500, first}, true], [{covered:500, first, offline:true}, false], [{covered:500}, false], [null, false]]) {
  progress(bar, c, paused);
  assert(bar.hidden, JSON.stringify(c));
}
""")


@needs_node
def test_saves_wait_for_comparison_without_showing_as_changes():
    """A save waiting its 15 s is listed apart from changes, in the heading's
    words, with a countdown and Check now."""
    _node(STUB + """
const deadline = Date.now()+15000;
const pending = {id:"a",hash:"new",base:"old"};
const view = {name:"Reports", supported:true, choices:[], count:2, bytes:1,
  coverage:{name:"Reports",covered:2,total:2,settling:true,settling_count:1,next_check_ms:deadline,latest_check_ms:Date.now()-60000},
  rows:[{name:"A.xlsx", comparable:true, job:pending, waiting_until:deadline},
        {name:"B.xlsx", comparable:true, job:{id:"b"}, message:"1 cell changed."}]};
let batch;
const ui = createFolder(async(cmd,args)=>{
  if(args.action==="check-now") batch=args.batch;
  return view;
},async()=>{},()=>{},()=>{});
await ui.start();
assert.equal(get("folder-heading").textContent, "1 spreadsheet saved");
assert.match(text(get("home-time")), /^Checking automatically in /);
assert(all(get("home-time")).some(n => n.dataset?.due === String(deadline)));
const {nextCheck} = await import("./ui/freshness.js");
assert.equal(nextCheck(deadline, deadline-12000), "Checking automatically in 12 seconds");
assert.equal(nextCheck(deadline, deadline-1), "Checking automatically in 1 second");
assert.equal(nextCheck(deadline, deadline+1), "Waiting for the next check…");
assert.match(text(get("folder-rows")), /A/);
// One checked change: named on its own row, not folded into "1 changed".
assert.match(text(get("folder-rows")), /B 1 cell changed[.]/);
assert.doesNotMatch(text(get("folder-rows")), /1 changed/);
assert(!get("folder-now").hidden);
await get("folder-now").onclick();
assert.deepEqual(batch,[pending]);
view.notice="Checking paused";
await ui.refresh();
assert(get("folder-now").hidden);
assert(get("home-time").hidden);
""")


@needs_node
def test_range_explanations_are_specific_only_when_proven():
    _node("""
import assert from 'node:assert/strict';
import {mistakeSentence} from './ui/words.js';
import {itemSentence} from './ui/open-model.js';
const kind = "range_narrowed";
const from = "=SUM($A9:$E9)", to = "=SUM($A9:$D9)";
const sentence = itemSentence({kind,from,to});
assert.equal(sentence, "The total now excludes column E");
assert.equal(mistakeSentence({kind,before:{formula:from},after:{formula:to}}),sentence);
assert.match(itemSentence({kind,from:"=SUM(Z1:AA1)",to:"=SUM(Z1:Z1)"}), /column AA/);
assert.match(itemSentence({kind,from:"=SUM(C4:C12)",to:"=SUM(C5:C12)"}), /row 4/);
for (const other of ["=SUM(A9:D9)+E9","=SUM(B9:D9)","=SUM(B9:F9)","=MAX(A9:D9)",null])
  assert.equal(itemSentence({kind,from,to:other}), "A formula’s range got shorter");
""")


@needs_node
def test_disconnected_folder_only_shows_last_known_findings():
    _node(SCREEN + """
const s = await screenOf({offline:true}, [
  {name:"Budget.xlsx",needs:true,parent:"West",message:"Narrowed",checked_ms:Date.now()}
]);
assert.equal(s.heading,"Can’t reach Clients");
const history = get("folder-rows").children[0];
assert.match(text(history), /Last known findings/);
assert.doesNotMatch(text(get("folder-rows")), /Budget/);
history.onclick();
assert.match(text(get("folder-rows")), /Last known findings.*West.*Budget.*Narrowed/);
assert(!get("folder-rows").children[1].onclick);
""")


@needs_node
def test_show_more_counts_what_is_left_only_when_it_differs():
    _node(SCREEN + """
const rows = n => Array.from({length:n}, (_, i) => ({name:"Model "+i+".xlsx", needs:true,
  path:"/m/"+i, checked_ms:600000, message:"A formula was replaced by a number"}));
const list = () => get("folder-rows").children;
await screenOf({covered:7, total:7, needs:7}, rows(7));
assert.equal(text(list()[5]).trim(), "Show 2 more");
await screenOf({covered:30, total:30, needs:30}, rows(30));
assert.equal(text(list()[5]).trim(), "Show 10 more (25 left)");
""")


@needs_node
def test_a_group_of_possible_mistakes_is_marked_like_its_rows():
    _node(SCREEN + """
const rows = Array.from({length:6}, (_, i) => ({name:"Branch "+i+".xlsx", needs:true, pattern:"same",
  path:"/b/"+i, checked_ms:600000, message:"Budget · B12 — The total now excludes row 11"}));
const list = () => get("folder-rows").children;
let s = await screenOf({covered:6, total:6, needs:6}, rows);
assert.match(text(list()[0]), /6 spreadsheets with the same formula change/);
assert(all(list()[0]).some(n => n.className === "review-indicator"));
const clean = Array.from({length:8}, (_,i)=>({id:"x"+i,title:"Open "+i,healthy:true,report:true}));
s = await screenOf({covered:6,total:6});
s.ui.setOpen(clean);
assert.match(text(list()[0]), /8 open spreadsheets with no issues/);
assert(!all(list()[0]).some(n => n.className === "review-indicator"));
""")


@needs_node
def test_large_portfolios_keep_review_actions_reachable():
    _node(SCREEN + """
const rows = Array.from({length:100}, (_, i) => ({name:"Model "+i+".xlsx", needs:true,
  parent:"East",path:"/east/"+i, checked_ms:600000, message:"Forecast · F9 — The total changed"}));
const list = () => get("folder-rows").children;
let s = await screenOf({covered:100, total:100, needs:100},rows);
assert.equal(list().length,6);
assert.match(text(list()[5]),/Show 10 more/);
list()[5].onclick();
assert.equal(list().length,16);
const search = get("workbook-search");
assert(!search.hidden);
search.value="model 99"; search.oninput();
assert.equal(list().length,1);
assert.match(text(list()[0]),/Model 99/);
search.value=""; search.oninput();
assert.equal(list().length,6);
s = await screenOf({covered:100, total:100, needs:100},rows.map(r=>({...r, pattern:"same"})));
assert.equal(list().length,1);
list()[0].onclick();
assert.equal(list().length,7);
assert.match(text(list()[1]),/Model 0/);
assert(list()[1].onclick);
assert.match(text(get("home-time")),/Last checked/);
s = await screenOf({covered:100,total:100,changed:100,awaiting_comparison:82},rows.slice(0,18));
assert.equal(s.heading,"Checking saved spreadsheets…");
assert.match(s.notice,/82 left to check/);
const clean = Array.from({length:100}, (_,i)=>({id:"x"+i,title:"Open "+i,healthy:true,active:i===99,report:true}));
s = await screenOf({covered:100,total:100});
s.ui.setOpen(clean);
assert.equal(list().length,2);
assert.match(text(list()[0]),/Open 99/);
assert.match(text(list()[1]),/99 open spreadsheets/);
s.ui.setOpen(clean.map(r=>({...r,mistake:true,healthy:false})));
assert.match(text(list()[0]),/Open 99/);
s.ui.setOpen(clean.slice().reverse().map(r=>({...r,mistake:true,healthy:false})));
assert.match(text(list()[1]),/Open 0/);
""")
