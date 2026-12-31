"""Exercise first-run decisions without ever writing OS startup settings."""
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_first_run_consent_progress_and_recovery():
    script = """
import assert from 'node:assert/strict';
import {createSetup} from './ui/setup.js';
import {coverage, savedCopies} from './ui/coverage.js';

function fixture(platform, denied = false, installed = true) {
  const nodes = new Map();
  function get(id) {
    if (!nodes.has(id)) nodes.set(id, {checked: id === "setup-login", focus(){}, removeAttribute(){}});
    return nodes.get(id);
  }
  globalThis.document = {getElementById:get};
  const calls = [];
  const invoke = async (name, args) => {
    // Read-only: whether sign-in can work from where the app runs.
    if (name === 'can_launch_at_login') return installed;
    calls.push([name,args]);
    if (name === 'launch_at_login') {
      if (denied && args.enabled) throw Error('denied');
      return !!args.enabled;
    }
  };
  const setup = createSetup(invoke, {choose(){},retry(){}},()=>{});
  setup.start(platform);
  return {setup, get, calls};
}
const folder = {name:'Reports', covered:47, pending:0, unavailable:0};
const {setup,get,calls} = fixture('windows');
assert(!get('setup-folder').hidden);
setup.update({...folder,scanning:true,progress:[8,47]},false);
// One bar for the whole scan: moving while the folder is read, without a
// value, then filling as each spreadsheet is checked.
assert(!get('setup-progress').hidden);
assert.equal(get('setup-progress').value,undefined);
assert.equal(get('setup-title').textContent,'Checking your spreadsheets…');
assert.equal(get('setup-coverage').textContent,'Reading the folder · 8 of 47');
assert(get('setup-baseline').hidden);
assert(get('dismiss-welcome').hidden);
setup.update(folder,false);
assert.equal(get('setup-coverage').textContent,'Watching 47 spreadsheets');
assert(!get('setup-baseline').hidden);
assert.equal(calls.length,0);
await get('dismiss-welcome').onclick();
assert.deepEqual(calls.map(([cmd,args])=>args.action ?? cmd),
  ['launch_at_login','launch_at_login','set_preferences','finish-setup']);
assert.equal(calls[1][1].enabled,true);
assert.equal(setup.active,false);
const scan = fixture('macos');
scan.setup.update({name:'Reports',total:0,covered:0},false);
assert(!scan.get('setup-change').hidden);
scan.setup.update({...folder,first:{total:47,left:20}},false);
assert.equal(scan.get('setup-coverage').textContent,'27 of 47 checked');
assert.equal(scan.get('setup-title').textContent,'Checking your spreadsheets…');
assert.equal([scan.get('setup-progress').value,scan.get('setup-progress').max].join(),'27,47');
assert(scan.get('setup-found').hidden);
// About how long is left, and what was found so far.
scan.setup.update({...folder,first:{total:47,left:20,mistakes:2,eta_ms:125000}},false);
assert.equal(scan.get('setup-coverage').textContent,'27 of 47 checked · about 2 min left');
assert.equal(scan.get('setup-found').textContent,'2 spreadsheets with a possible mistake so far.');
assert(!scan.get('setup-found').hidden);
assert(!scan.get('setup-background').hidden);
await Promise.all([scan.get('setup-background').onclick(),scan.get('setup-background').onclick()]);
assert.equal(scan.calls.filter(([cmd])=>cmd==='set_preferences').length,1);
const partial = fixture('macos');
partial.setup.update({...folder,online:2,total:49},false);
assert(!partial.get('setup-review').hidden);
assert(partial.get('setup-baseline').hidden);
assert(partial.get('setup-online').textContent.includes("only online"));
// A Mac app outside Applications can't start at sign-in: the box is
// cleared with the reason before Done, and Done works the first time.
const moved = fixture('macos', false, false);
await new Promise(r => setTimeout(r));
assert.equal(moved.get('setup-login').checked,false);
assert(moved.get('setup-login').disabled);
assert.equal(moved.get('setup-login-hint').textContent,'To start Attestory when you sign in, move it to Applications first.');
// Not on the first screen, which doesn't ask about sign-in yet.
assert(moved.get('setup-login-hint').hidden && moved.get('setup-login-row').hidden);
moved.get('setup-skip').onclick();
assert(!moved.get('setup-login-hint').hidden && moved.get('setup-login-row').hidden);
await moved.get('dismiss-welcome').onclick();
assert(!moved.setup.active);
assert(!moved.get('setup-error').textContent);
assert(!moved.calls.some(([cmd])=>cmd==='launch_at_login'));
const skip=fixture('windows');
skip.get('setup-skip').onclick();
skip.get('setup-login').checked=false;
await skip.get('dismiss-welcome').onclick();
assert(!skip.calls.some(([cmd,args])=>args.enabled));
const denied=fixture('macos',true);
assert(!denied.get('setup-folder').hidden);
denied.get('setup-skip').onclick();
await denied.get('dismiss-welcome').onclick();
assert(denied.setup.active && denied.get('setup-error').textContent);
await denied.get('dismiss-welcome').onclick();
assert(!denied.setup.active);
assert.equal(denied.calls.filter(([,args])=>args.enabled).length,1);
const linux=fixture('linux');
await linux.get('dismiss-welcome').onclick();
assert(!linux.calls.some(([cmd])=>cmd==='launch_at_login'));
assert(coverage({...folder,offline:true}).limited);
assert(!coverage({...folder,offline:true}).text.includes("47"));
assert(coverage({...folder,unavailable:2}).text.includes("2 spreadsheets couldn’t be read"));
assert(coverage({...folder,index_unavailable:true}).text.includes("Settings"));
assert.equal(coverage(folder).label,"Watching");
assert.equal(coverage({...folder,covered:1,pending:1}).text,"Watching 1 spreadsheet · 1 new file to review");
assert.equal(coverage({...folder,pending:2}).text,"Watching 47 spreadsheets · 2 new files to review");
assert.equal(coverage({...folder,scanning:true,progress:[12,47]}).text,"Reading the folder · 12 of 47");
assert.equal(savedCopies(47,12400000),"47 saved copies · 12.4 MB");
assert.equal(savedCopies(1,5000),"1 saved copy · <0.1 MB");
assert.equal(coverage(folder,true).label,'Paused');
assert.equal(coverage({...folder,needs:2}).label,'Needs a look');
"""
    subprocess.run(["node", "--input-type=module", "-e", script],
                   cwd=Path(__file__).resolve().parents[1] / "desktop", check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_change_folder_cancellation_failure_and_success():
    script = """
import assert from 'node:assert/strict';
import {createFolder} from './ui/folder.js';
const events = {}, nodes = new Map();
function get(id) {
  if (!nodes.has(id)) nodes.set(id, {
    hidden: id !== "preferences", attachShadow(){return {};}, classList:{toggle(){}},
    removeAttribute(){}, replaceChildren(){}
  });
  return nodes.get(id);
}
globalThis.document = {getElementById:get};
const actions=[];
let mode="cancel";
const invoke=async (cmd, args) => {
  assert.equal(cmd,"folder_action");
  actions.push(args);
  if (args.action==="change") {
    assert(get("stop-folder").disabled && get("change-folder").disabled);
    if (mode==="fail") throw "Can’t read folder";
    if (mode==="switch") {
      events["folder-switch-progress"]({payload:[1,3]});
      assert.match(get("switch-progress").textContent,/1 of 3/);
    }
  }
  const switched = mode==="switch";
  const name = switched ? "New folder" : "Original";
  return {name,switched,coverage:{name,covered:3},count:3,bytes:300000,
    supported:true,notice:"",rows:[],choices:[]};
};
const ui = createFolder(invoke,async (name,cb)=>{events[name]=cb},()=>{},()=>{});
await ui.start();
const change=get("change-folder");
assert(!change.hidden);
const original=get("folder-storage").textContent;
await change.onclick();
assert.equal(get("folder-storage").textContent,original);
mode="fail";
await change.onclick();
assert.equal(get("folder-error").textContent,"Can’t read folder");
assert.equal(get("folder-storage").textContent,original);
mode="switch";
await change.onclick();
assert.match(get("folder-storage").textContent,/New folder/);
assert(!change.disabled && !get("stop-folder").disabled && get("switch-progress").hidden);
assert.deepEqual(actions.map(x=>x.action),["status","change","change","change"]);
assert(actions.every(x=>Object.keys(x).length===1));
"""
    subprocess.run(["node", "--input-type=module", "-e", script],
                   cwd=Path(__file__).resolve().parents[1] / "desktop", check=True)


STUB = """
import assert from 'node:assert/strict';
import {createFolder} from './ui/folder.js';
const nodes = new Map(), events = {}, workers = [], actions = [];
const receipt = {replaceChildren(){this.innerHTML = ""}};
function node(tag) {
  return {tag, dataset:{}, attachShadow(){return receipt}, removeAttribute(){}, setAttribute(){}, classList:{toggle(){}}, focus(){},
    append(...xs){(this.children ??= []).push(...xs)}, replaceChildren(...xs){this.children=xs},
    add(o){(this.options ??= []).push(o)}, replaceWith(x){this.replaced = x}};
}
function get(id) {
  if (!nodes.has(id)) nodes.set(id,node());
  return nodes.get(id);
}
const all = n => [n, ...(n.children ?? []).flatMap(all)];
const find = (root, label) => all(get(root)).find(n => n.textContent === label);
const text = n => all(n).map(x => x.textContent ?? "").join(" ").replace(/ +/g, " ").trim();
const buttons = li => li.children.filter(c => c.tag === "button");
globalThis.document = {getElementById:get, createElement:node};
globalThis.window = {scrollTo(){}};
globalThis.Option = class { constructor(label, value){ this.label = label; this.value = value; } };
globalThis.Worker = class {
  constructor(){workers.push(this)}
  terminate(){this.stopped = true}
};
const tick = () => new Promise(resolve=>setImmediate(resolve));
// A file's screen: one possible mistake and one other change.
const screen = {complete:true, mistakes:[{location:"Plan!F4", name:"Fee", sentence:"A formula was deleted", oldFormula:"=B4*C4"}],
  changes:[{location:"Plan!B2", name:"Price, 2027", before:"49", after:"52", phrase:null}]};
const ordinary = {complete:true, mistakes:[], changes:screen.changes};
"""


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_review_is_bound_to_the_saved_version():
    script = STUB + """
let hash = "a";
const invoke = async (cmd, args) => {
  if (cmd === "folder_bytes") return new Uint8Array(1);
  actions.push(args);
  return {name:"Board",coverage:{covered:1},choices:[],rows:[
    {name:"Plan.xlsx",parent:"West",job:{id:"plan",base:"old",hash},comparable:true,needs:true}
  ]};
};
const ui = createFolder(invoke,async (n,cb)=>{events[n]=cb},()=>ui.close(),()=>{});
await ui.start();
get("folder-rows").children[0].onclick();
await tick();
const flagged = {complete:true, review:true, blocking:true};
workers[0].onmessage({data:{summary:flagged,html:"old report",screen}});
await tick();
assert(receipt.innerHTML.includes("old report"));
// "Mark as reviewed" accepts the whole version, asking once in the same
// place when it keeps a possible mistake.
assert(!find("folder-items", "It’s intentional"));
get("folder-seen").onclick();
assert(!get("folder-confirm").hidden);
assert.equal(get("review-place").textContent,"Board / West");
assert.equal(get("confirm-book").textContent,"Board / West / Plan");
assert.equal(get("folder-confirm-text").textContent, "Mark as reviewed? The possible mistake stays in this version.");
get("folder-keep").onclick();
assert(get("folder-confirm").hidden);
assert.deepEqual(actions.filter(a=>a.action!=="status").map(a=>a.action), ["preview"]);
assert.equal(actions.find(a=>a.action==="preview").summary, flagged);
get("folder-seen").onclick();
hash="b";
await events["folder-update"]();
assert.equal(receipt.innerHTML,"");
assert(get("folder-confirm").hidden && get("folder-seen").disabled);
assert(!get("folder-latest").hidden);
get("folder-latest").onclick();
await tick();
hash="c";
await events["folder-update"]();
assert(workers[1].stopped);
workers[1].onmessage({data:{summary:flagged,html:"late report",screen}});
await tick();
assert.equal(receipt.innerHTML,"");
get("folder-latest").onclick();
await tick();
workers[2].onmessage({data:{summary:flagged,html:"current report",screen}});
await tick();
get("folder-seen").onclick();
await get("folder-accept").onclick();
assert.equal(actions.at(-1).action,"intentional");
assert.equal(actions.at(-1).job.hash,"c");
assert.equal(actions.at(-1).summary,flagged);
"""
    subprocess.run(["node", "--input-type=module", "-e", script],
                   cwd=Path(__file__).resolve().parents[1] / "desktop", check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_only_possible_mistakes_ask_for_confirmation():
    """Ordinary changes are accepted with one click. A confirmation on every
    ordinary update would be clicked through without reading, and then mean
    nothing for a possible mistake."""
    script = STUB + """
const invoke = async (cmd, args) => {
  if (cmd === "folder_bytes") return new Uint8Array(1);
  actions.push(args);
  return {name:"Board",coverage:{covered:1},choices:[],rows:[
    {name:"Plan.xlsx",job:{id:"plan",base:"old",hash:"a"},comparable:true,needs:true}
  ]};
};
const ui = createFolder(invoke,async()=>{},()=>ui.close(),()=>{});
await ui.start();
const show = async (summary, screen) => {
  get("folder-rows").children[0].onclick();
  await tick();
  workers.at(-1).onmessage({data:{summary,html:"report",screen}});
  await tick();
};
const warnings = {complete:true, review:true, blocking:false};
await show(warnings, ordinary);
assert.equal(get("folder-seen").textContent,"Mark as reviewed");
assert(!get("folder-seen").hidden);
assert(!find("folder-items", "It’s intentional"));
await get("folder-seen").onclick();
assert(get("folder-confirm").hidden);
assert.equal(actions.at(-1).action,"seen");
assert.equal(actions.at(-1).summary,warnings);
const mistake = {complete:true, review:true, blocking:true};
await show(mistake, screen);
// The same button; this time it asks first.
assert.equal(get("folder-seen").textContent,"Mark as reviewed");
assert(!get("folder-seen").hidden);
assert(find("folder-items", "Show in Excel") && find("folder-items", "Copy old formula"));
const before = actions.length;
await get("folder-seen").onclick();
assert(!get("folder-confirm").hidden);
assert.equal(actions.length,before);
await get("folder-accept").onclick();
assert.equal(actions.at(-1).action,"intentional");
"""
    subprocess.run(["node", "--input-type=module", "-e", script],
                   cwd=Path(__file__).resolve().parents[1] / "desktop", check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_the_list_for_testers():
    script = STUB + r"""
import {createSetup} from './ui/setup.js';
import {coverage, onlineOnly} from './ui/coverage.js';
const folder = {name:"Clients", covered:4, online:38, protected:2, total:46, missing:1, unavailable:0, pending:1, mac:false};
const job = id => ({id, hash:"h-" + id, base:"b-" + id});
const view = {name:"Clients", coverage:folder, count:5, bytes:1, choices:[["v2.x","Budget v2.xlsx"],["f.x","Forecast.xlsx"],["v3.x","Budget v3.xlsx"]],
  rows:[
    {name:"Budget v4.xlsx", parent:"", job:job("b4"), new_file:true, suggested:"v3.x", likely:["v3.x","v2.x"]},
    {name:"Old.xlsx", parent:"", job:job("old"), missing:true, message:"Deleted or moved"},
    {name:"A.xlsx", parent:"", job:job("a"), comparable:true, bulk:true, message:"2 inputs changed."},
    {name:"B.xlsx", parent:"", job:job("b"), comparable:true, bulk:true, message:"Spreadsheet changed."},
  ]};
const invoke = async (cmd, args) => { actions.push(args); return view; };
const ui = createFolder(invoke, async()=>{}, ()=>{}, ()=>{});
await ui.start();
// Nothing with a possible mistake: everything else is folded into one line.
// Files only online or password-protected are normal: no check failed.
assert.equal(get("folder-heading").textContent, "1 spreadsheet to review");
assert.equal(get("folder-notice").textContent, "Watching 4 spreadsheets in Clients.");
let rows = get("folder-rows").children;
assert.equal(rows.length, 2);
assert.match(text(rows[0]), /^4 new or changed/);
rows[0].onclick();
rows = get("folder-rows").children;
// 1. The next version: ask, with the earlier file named.
const [, next, old, a, b, bulk, unchecked] = rows;
assert.match(text(next), /Compare with Budget v3\.xlsx\?/);
assert.deepEqual(buttons(next).map(x => x.textContent), ["Compare", "No", "Choose another earlier file"]);
await buttons(next)[0].onclick();
assert.deepEqual([actions.at(-1).action, actions.at(-1).earlier], ["pair", "v3.x"]);
const choose = buttons(next)[2];
choose.onclick();
assert.deepEqual(choose.replaced.options.map(o => o.value), ["", "v3.x", "v2.x", "f.x"]);
// 2. A deleted or moved file can leave the list.
assert.deepEqual(buttons(old).map(x => x.textContent), ["Remove from list"]);
await buttons(old)[0].onclick();
assert.deepEqual([actions.at(-1).action, actions.at(-1).job.id], ["remove", "old"]);
assert(!coverage(folder).limited);
assert(get("folder-retry").hidden);
// 4. Several files: seen, not reviewed.
assert.equal(get("folder-all").textContent, "Mark 2 as reviewed");
assert(bulk.children.includes(get("folder-all")));
// 6. One line for what wasn't checked, then why, file by file.
assert.equal(text(unchecked), "40 spreadsheets weren’t checked ›");
unchecked.onclick();
const why = get("folder-rows").children.at(-1);
// The hint on files only online says it once, not twice.
assert.doesNotMatch(text(why), /38 spreadsheets are only online, so they aren’t checked/);
assert.match(text(why), /38 of 46 spreadsheets are only online/);
assert.match(text(why), /2 spreadsheets are password-protected, so they aren’t checked\./);
const message = "38 of 46 spreadsheets are only online, so Attestory can’t check them. To include them, right-click the folder in File Explorer and choose ‘Always keep on this device’.";
assert.equal(get("folder-online").textContent, message);
assert(why.children.includes(get("folder-online")));
assert.equal(onlineOnly({...folder, online:1, mac:true}),
  "1 of 46 spreadsheets is only online, so Attestory can’t check it. To include it, right-click the folder in Finder and choose ‘Always keep on this device’.");
assert.equal(onlineOnly({...folder, online:0}), "");
// At setup too.
const setup = createSetup(async()=>{}, {choose(){}, retry(){}}, ()=>{});
setup.start("windows");
setup.update(folder, false);
assert.equal(get("setup-online").textContent, message);
"""
    subprocess.run(["node", "--input-type=module", "-e", script],
                   cwd=Path(__file__).resolve().parents[1] / "desktop", check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_an_unchecked_file_is_always_mentioned():
    """"You’re up to date" never hides a file that wasn't checked: with nothing
    else in the list, with ordinary changes, and with possible mistakes."""
    script = STUB + """
const cases = [
  [{online:2}, [], "2 spreadsheets are only online, so they aren’t checked"],
  [{protected:1}, [{comparable:true, message:"3 cells changed."}], "1 spreadsheet is password-protected, so it isn’t checked"],
  [{gaps:true}, [{comparable:true, needs:true, message:"A formula was deleted"}], "Some checks couldn’t finish"],
  [{}, [{message:"Couldn’t be read"}], "1 spreadsheet couldn’t be read"],
  [{index_unavailable:true}, [], "The saved list can’t be opened"],
  [{online:3, protected:1}, [], "4 spreadsheets weren’t checked"],
];
for (const [cover, rows, line] of cases) {
  const view = {name:"Clients", coverage:{name:"Clients", covered:4, total:9, ...cover}, count:1, bytes:1, choices:[],
    rows: rows.map((r, i) => ({name:"F" + i + ".xlsx", parent:"", job:{id:"f" + i, hash:"h", base:"b"}, ...r}))};
  const ui = createFolder(async () => view, async()=>{}, ()=>{}, ()=>{});
  await ui.start();
  const lines = get("folder-rows").children.map(text);
  assert(lines.some(t => t.startsWith(line)), JSON.stringify([line, lines]));
  // Files only online or password-protected aren't a failed check.
  if (!rows.some(r => r.needs)) assert.equal(get("folder-heading").textContent,
    cover.online || cover.protected ? "Watching 4 spreadsheets" : "Some checks couldn’t finish");
  // Open spreadsheets in the same list never push it out either.
  ui.setOpen([{id:"o", title:"Open", hover:"/o.xlsx", sentence:"3 changes", mistake:false, onClick(){}}]);
  assert(get("folder-rows").children.map(text).some(t => t.startsWith(line)));
}
"""
    subprocess.run(["node", "--input-type=module", "-e", script],
                   cwd=Path(__file__).resolve().parents[1] / "desktop", check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_the_first_look_summary():
    """After the first scan: at most two lines, earlier versions then possible
    mistakes, each shown only with something to say. Looking changes nothing:
    no "Mark as reviewed" in the summary or in a pair's report."""
    script = """
import assert from 'node:assert/strict';
import {createFolder} from './ui/folder.js';
const nodes = new Map(), actions = [], copies = [], workers = [];
const receipt = {replaceChildren(){this.innerHTML = ""}};
function node(tag) {
  return {tag, attachShadow(){return receipt}, removeAttribute(){}, setAttribute(){}, classList:{toggle(){}}, focus(){},
    append(...xs){(this.children ??= []).push(...xs)}, replaceChildren(...xs){this.children=xs},
    add(o){(this.options ??= []).push(o)}, replaceWith(x){this.replaced = x}};
}
function get(id) {
  if (!nodes.has(id)) nodes.set(id,node());
  return nodes.get(id);
}
const all = n => [n, ...(n.children ?? []).flatMap(all)];
const text = n => all(n).map(x => x.textContent ?? "").join(" ").replace(/ +/g, " ").trim();
const button = (n, label) => all(n).find(x => x.tag === "button" && x.textContent === label);
globalThis.document = {getElementById:get, createElement:node};
globalThis.window = {scrollTo(){}};
globalThis.Worker = class {
  constructor(){workers.push(this)}
  postMessage(data){this.sent = data}
  terminate(){this.stopped = true}
};
const tick = () => new Promise(resolve=>setImmediate(resolve));
const pair = n => ({key:"k" + n, newer:"n" + n + ".h", older:"o" + n + ".h", parent:"",
  name:"Budget " + n + " v4.xlsx", older_name:"Budget " + n + " v3.xlsx", text: n === 1 ? "2 inputs changed." : null});
const mistakes = [{name:"Forecast.xlsx", parent:"", text:"14 cells show #REF!"},
                  {name:"Cash.xlsx", parent:"Q4", text:"1 cell shows #DIV/0!"}];
let first = {earlier:[1,2,3,4,5,6,7,8].map(pair), mistakes, unchecked:2, waiting:0, next:null};
const invoke = async (cmd, args) => {
  if (cmd === "folder_copy") { copies.push(args.token); return new Uint8Array(1); }
  actions.push(args);
  return {name:"Clients", coverage:{covered:9}, choices:[], rows:[], first};
};
const ui = createFolder(invoke, async()=>{}, ()=>ui.close(), ()=>{});
await ui.start();
const look = get("first-look"), lines = get("first-lines");
assert(!look.hidden);
// Both lines, earlier versions first. The list opens on request.
const [earlier, mistaken] = lines.children;
assert.match(text(earlier), /^8 spreadsheets have an earlier version\\. See what changed$/);
// The heading counts them, so the list is only labelled; no time on each row.
assert.equal(get("folder-heading").textContent, "2 spreadsheets to check");
assert.equal(text(mistaken), "Possible mistakes " +
  "Forecast 14 cells show #REF! Cash Q4 1 cell shows #DIV/0!");
button(earlier, "See what changed").onclick();
let open = lines.children[0];
// Open, its button closes it.
assert(button(open, "Hide") && !button(open, "See what changed"));
assert.equal(all(open).filter(x => x.textContent === "Not the same file").length, 5);
assert.match(text(open), /Budget 1 v4, compared with Budget 1 v3 2 inputs changed\\./);
button(open, "3 more").onclick();
open = lines.children[0];
assert.equal(all(open).filter(x => x.textContent === "Not the same file").length, 8);
// What couldn't be checked has its own row in the list, with its reasons:
// not counted a second, different way here.
assert.equal(get("first-status").textContent, "");
// Never a word about warnings, and nothing to mark as reviewed.
const words = text(look);
assert.doesNotMatch(words, /warning|worth reviewing|Mark /i);
// "Not the same file" removes the pair.
await button(open, "Not the same file").onclick();
assert.deepEqual([actions.at(-1).action, actions.at(-1).key], ["not-same", "k1"]);
// A click opens the normal report, without "Mark as reviewed".
button(lines.children[0], "Budget 2 v4, compared with Budget 2 v3").onclick();
await tick(); await tick();
assert.deepEqual(copies, ["o2.h", "n2.h"]);
workers.at(-1).onmessage({data:{summary:{complete:true, blocking:true, text:"x"}, html:"report"}});
await tick();
assert.match(receipt.innerHTML, /report/);
assert(get("folder-seen").hidden);
assert.equal(get("folder-name").textContent, "Budget 2 v4, compared with Budget 2 v3");
// The full names on hover.
assert.equal(get("folder-name").title, "Budget 2 v4.xlsx, compared with Budget 2 v3.xlsx");
assert(!actions.some(a => ["seen", "intentional", "finish", "pair"].includes(a.action)));
ui.close();
// One line: possible mistakes only.
first = {earlier:[], mistakes:mistakes.slice(0, 1), unchecked:0, waiting:3, next:null};
await ui.refresh();
assert.equal(get("first-lines").children.length, 1);
assert.match(text(get("first-lines")), /^Possible mistakes Forecast/);
// The line under the heading says how far the check is; not again here.
assert.equal(get("first-status").textContent, "");
// Still checking: the list can be hidden, not done.
assert.equal(get("first-done").textContent, "Hide");
assert.notEqual(get("folder-heading").textContent, "You’re up to date");
first = {earlier:[], mistakes:mistakes.slice(0, 1), unchecked:0, waiting:0, next:null};
await ui.refresh();
assert.equal(get("first-done").textContent, "Done");
// None: the screen stays as it was.
first = {earlier:[], mistakes:[], unchecked:1, waiting:0, next:null};
await ui.refresh();
assert(get("first-look").hidden);
// The next check runs in the background on Attestory's own copy, and its
// result is only recorded.
first = {earlier:[], mistakes:[], unchecked:0, waiting:1, next:{token:"p.h", older:null}};
copies.length = 0;
await ui.refresh();
await tick(); await tick();
assert.deepEqual(copies, ["p.h"]);
// A check of a workbook open in Excel interrupts it; it runs again later.
ui.interrupt();
await ui.refresh();
await tick(); await tick();
assert.deepEqual(copies, ["p.h", "p.h"]);
const worker = workers.at(-1);
first = {earlier:[], mistakes:[], unchecked:0, waiting:0, next:null};
worker.onmessage({data:{ready:true}});
assert.equal(worker.sent.lint, true);
worker.onmessage({data:{found:{complete:true, blocking:1, text:"1 cell shows #REF!"}}});
await tick(); await tick();
const posted = actions.find(a => a.action === "first-found");
assert.deepEqual([posted.token, posted.found.blocking], ["p.h", 1]);
// Done.
first = {earlier:[pair(1)], mistakes:[], unchecked:0, waiting:0, next:null};
await ui.refresh();
await get("first-done").onclick();
assert.equal(actions.at(-1).action, "first-done");
// After "Done": no summary, and what it found is neither gone nor counted
// as to check. It waits, folded, under the list.
first = {done:true, earlier:[], mistakes, unchecked:0, waiting:0, next:null};
await ui.refresh();
assert(get("first-look").hidden);
assert.notEqual(get("folder-heading").textContent, "2 spreadsheets to check");
const quiet = get("folder-rows").children.find(r => text(r) === "2 spreadsheets already had a possible mistake ›");
assert(quiet, JSON.stringify(get("folder-rows").children.map(text)));
quiet.onclick();
assert.match(text(get("folder-rows")), /already had a possible mistake › Forecast 14 cells show #REF! Cash Q4/);
"""
    subprocess.run(["node", "--input-type=module", "-e", script],
                   cwd=Path(__file__).resolve().parents[1] / "desktop", check=True)
