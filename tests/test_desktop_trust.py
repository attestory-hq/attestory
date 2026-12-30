"""Regression checks for the open workbook and folder review screens."""

import shutil
import subprocess
from pathlib import Path

import pytest
from openpyxl import Workbook
from test_desktop_setup import STUB

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="requires Node")


def run(script, *args):
    subprocess.run(["node", "--input-type=module", "-e", script, *args],
                   cwd=Path(__file__).resolve().parents[1] / "desktop", check=True)


def test_unrelated_saves_keep_overwrites_until_restored(tmp_path):
    book = Workbook()
    sheet = book.active
    sheet.title = "Plan"
    sheet["B1"] = 10
    for row in range(2, 12):
        sheet[f"B{row}"] = f"=B{row - 1}+1"
    book.save(tmp_path / "0.xlsx")
    for i, (cell, value) in enumerate([("B6", 15), ("E2", "note"), ("E3", "more"), ("B6", "=B5+1")], 1):
        sheet[cell] = value
        book.save(tmp_path / f"{i}.xlsx")
    run("""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {fullCheck} from './ui/report.js';
import {openModel, openSentence} from './ui/open-model.js';
import {describeReview} from './ui/review.js';
let previous, pending = [];
for (let i = 0; i <= 4; i++) {
  const bytes = new Uint8Array(readFileSync(process.argv[1] + "/" + i + ".xlsx"));
  const {review, next} = await fullCheck(bytes, previous, "Plan.xlsx", null, null, null, null, true, pending);
  const rows = openModel(review).mistakes.filter(m => m.location === "Plan!B6" && m.oldFormula);
  assert.equal(rows.length, i >= 1 && i <= 3 ? 1 : 0, "save " + i);
  if (i === 2 || i === 3) {
    assert.equal(rows[0].oldFormula, "=B5+1");
    assert(!describeReview(review, new Set()).problems.some(p => p.location === "Plan!B6"));
    assert(!openModel(review, new Set([rows[0].signature])).mistakes.some(m => m.oldFormula));
  }
  if (i === 4) {
    const model = openModel(review);
    assert.equal(model.changes.find(c => c.location === "Plan!B6").phrase, "Formula restored");
    assert.equal(openSentence(model), "All issues resolved");
  }
  previous = next;
  pending = review.items.filter(f => f.pendingEdit && f.signature);
}
""", str(tmp_path))


def test_range_navigation_and_visible_addresses():
    run(STUB + """
import {relatedFindings, relative} from './ui/changes.js';
assert.equal(relative("=SUM(A1:B2)+LOG10(C3)", "Plan!B2"), "=SUM(C[-1]R[-1]:C[0]R[0])+LOG10(C[1]R[1])");
const mistakes = Array.from({length:2478}, (_,i) => ({name:"Price", hiddenSheet:true, location:"West!B"+(i+1),
  sentence:"A formula was deleted", signature:String(i)}));
const groups = relatedFindings([...mistakes, {...mistakes[0],location:"East!B1"}]);
assert.equal(groups.length, 2);
assert.deepEqual(groups[0].ranges, ["B1:B2478"]);
const ui = createFolder(async()=>{},async()=>{},()=>{},()=>{});
ui.showOpen({id:"test",name:"Forecast.xlsx",path:"/Forecast.xlsx",
  model:{complete:false, mistakes, changes:[]},details:"",onIntentional(){}});
const list = get("folder-items");
assert.equal(get("folder-name").textContent,"Forecast.xlsx");
assert.match(get("folder-progress").textContent,/couldn’t finish/);
assert.equal(list.children.length,1);
assert.match(text(list),/West · B1:B2478/);
assert.match(text(list),/2478 cells · on a hidden sheet/);
find("folder-items","Review cells").onclick();
assert.equal(list.children.length,12);
assert.equal(text(list).split("on a hidden sheet").length - 1, 11);
assert(find("folder-items","West!B1"));
find("folder-items","Next").onclick();
assert(find("folder-items","West!B11"));
find("folder-items","Previous").onclick();
assert(find("folder-items","West!B1"));
const jump = all(list).find(n => n.tag === "select");
jump.value = "247";
jump.onchange();
assert(find("folder-items","West!B2478"));
assert(!find("folder-items","Next"));
""")


def test_small_numeric_changes_remain_visible_in_open_review():
    run("""
import assert from 'node:assert/strict';
import {openModel} from './ui/open-model.js';
import {changeCount} from './ui/changes.js';
const pairs = [[0.05251,0.05252], [100.001,100.002], [0.052501,0.052502]];
const items = pairs.map(([from,to],i) => ({from,to,changed:true,section:'inputs',location:'Plan!B'+(i+1)}));
const model = openModel({items,compared:true});
assert.equal(changeCount(model.changes),3);
assert.deepEqual(model.changes.map(row => [row.before,row.after]),pairs.map(pair => pair.map(String)));
""")


def test_only_exact_restorations_can_clear_the_review():
    run("""
import assert from 'node:assert/strict';
import {retainEdits, recognizeRestoration} from './ui/review.js';
import {openModel, openSentence} from './ui/open-model.js';
const location = "Plan!B6";
const old = {location, kind:"formula_replaced", from:"=B5+1", to:15};
const warning = {location:"Plan!C7", signature:"review", severity:"review", kind:"formula_changed"};
function restore(formula, incomplete = false, extra = []) {
  const review = {compared:true, incomplete, items:[{location, section:"other", changed:true,
    from:15, to:formula}, ...extra]};
  retainEdits(review, [old], {sheets:["Plan"], cells:{[location]:{formula}}});
  return openModel(review);
}
assert.equal(restore("=B5+2").changes[0].phrase, "new formula");
assert(!restore(old.from, true).allResolved);
assert(!restore(old.from, false, [warning]).allResolved);
const prior = {location, pendingEdit:true, section:"existing", kind:"range_narrowed",
  from:"=SUM(A1:A5)", to:"=SUM(A1:A4)"};
const current = {compared:true, items:[{location, kind:"formula_changed", severity:"review",
  section:"new", signature:"reverse", changed:true, from:prior.to, to:prior.from}]};
recognizeRestoration(current, {items:[prior]});
assert.equal(openSentence(openModel(current)), "All issues resolved");
""")


def test_references_after_a_row_moves(tmp_path):
    """A copied formula can be textually identical but read a different row."""
    book = Workbook()
    sheet = book.active
    sheet.title = "Plan"
    sheet.append(["Team", "Units", "Rate", "Amount"])
    for row in range(2, 30):
        sheet.append([f"Team {row}", row, 50])
    sheet["D9"] = "=B9*C9"
    book.save(tmp_path / "0.xlsx")
    sheet["D9"] = 450
    book.save(tmp_path / "1.xlsx")
    sheet.insert_rows(4)
    book.save(tmp_path / "2.xlsx")
    sheet["A27"] = "Updated team"
    book.save(tmp_path / "3.xlsx")
    sheet["D10"] = "=B9*C9"
    book.save(tmp_path / "4.xlsx")
    sheet["A26"] = "Updated label"
    book.save(tmp_path / "5.xlsx")
    sheet["D10"] = "=B10*C10"
    book.save(tmp_path / "6.xlsx")
    run("""
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {fullCheck} from "./ui/report.js";
import {compareFolder} from "./ui/folder-report.js";
import {openModel} from "./ui/open-model.js";
const read = i => new Uint8Array(readFileSync(process.argv[1] + "/" + i + ".xlsx"));
let previous, pending = [];
for (let i = 0; i <= 6; ++i) {
  const {review, next} = await fullCheck(read(i), previous, "Plan.xlsx", null, null, null, null, true, pending);
  const model = openModel(review);
  assert(!model.allResolved, "save " + i);
  const row = model.mistakes.find(m => m.location === (i < 2 ? "Plan!D9" : "Plan!D10"));
  if (i === 1) assert.equal(row.oldFormula, "=B9*C9");
  if (i >= 2 && i <= 5) assert.equal(row.oldFormula, null);
  if (i === 4 || i === 5) assert.match(row.sentence, /references/);
  if (i === 6) assert(!row);
  pending = review.items.filter(f => f.signature && f.pendingEdit);
  previous = next;
}
const folder = await compareFolder(read(0), read(2), true);
const row = folder.screen.mistakes.find(m => m.location === "Plan!D10");
assert.equal(row.oldFormula, null);
""", str(tmp_path))


def test_other_sheet_layout_changes_invalidate_old_references():
    run("""
import assert from 'node:assert/strict';
import {retainEdits, recognizeRestoration} from './ui/review.js';
import {openModel} from './ui/open-model.js';
const location = "Board!A1", from = "=Sales!B4", to = 42;
const after = {sheets:["Board","Sales"], cells:{[location]:{value:to}}};
const finding = {location, from, to, kind:"formula_replaced", code:"formula_replaced",
  section:"new", pendingEdit:true, severity:"blocking", signature:"old"};
const review = {items:[], compared:true};
retainEdits(review, [finding], after, cell => cell === "Sales!B4" ? "Sales!B5" : cell);
assert.equal(openModel(review).mistakes[0].oldFormula, null);
assert(review.items[0].layoutChanged);
const narrow = {location, from:"=SUM(A1:A5)",to:"=SUM(A1:A4)",kind:"range_narrowed",
  pendingEdit:true,layoutChanged:true};
const reverse = {compared:true, items:[{location,kind:"formula_changed",severity:"review",
  signature:"live",section:"new",changed:true,from:narrow.to,to:narrow.from}]};
recognizeRestoration(reverse,{items:[narrow]});
assert.equal(reverse.items[0].signature, "live");
assert(!openModel(reverse).allResolved);
""")


def test_probe_idle_worker_before_transferring_a_save():
    run("""
import assert from "node:assert/strict";
import {wakeWorker, workerReader} from "./ui/inflate.js";
let checks = 0;
const reader = workerReader(() => { checks++; });
const worker = {postMessage(data) {
  assert.deepEqual(data, {wake:true});
  queueMicrotask(() => reader({data}));
}};
globalThis.self = {postMessage: data => worker.onmessage({data})};
assert.equal(await wakeWorker(worker), true);
assert.equal(checks, 0);
assert.equal(worker.onmessage, null);
assert.equal(worker.onerror, null);
await reader({data:{bytes:new Uint8Array(10)}});
assert.equal(checks, 1);
const suspended = {postMessage() {}};
assert.equal(await wakeWorker(suspended, 5), false);
assert.equal(suspended.onmessage, null);
assert.equal(await wakeWorker({postMessage(){ throw Error("closed"); }}), false);
""")


def test_reused_review_tracks_visibility_in_both_directions(tmp_path):
    book = Workbook()
    sheet = book.active
    sheet.title = "Plan"
    book.create_sheet("Summary")
    sheet["B1"] = 10
    for row in range(2, 12):
        sheet[f"B{row}"] = f"=B{row - 1}+1"
    book.save(tmp_path / "base.xlsx")
    sheet["B6"] = 15
    for state in ("visible", "hidden", "veryHidden"):
        sheet.sheet_state = state
        book.save(tmp_path / f"{state}.xlsx")
    run("""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {fullCheck} from './ui/report.js';
import {openModel} from './ui/open-model.js';
let previous, review;
for (const state of ["base", "visible", "hidden", "veryHidden", "visible"]) {
  const bytes = new Uint8Array(readFileSync(process.argv[1] + "/" + state + ".xlsx"));
  const checked = await fullCheck(bytes, previous, "Plan.xlsx", null, null, review?.sha256, null, true);
  if (review?.items.length) assert(checked.unchanged);
  review = checked.unchanged ? {...review, ...checked.facts} : checked.review;
  previous = checked.next;
  if (state === "base") continue;
  const row = openModel(review).mistakes.find(m => m.location === "Plan!B6");
  assert.equal(row.oldFormula, "=B5+1");
  assert.equal(!!row.hiddenSheet, state !== "visible");
}
""", tmp_path)


def test_worker_reuses_only_identical_small_successful_parts():
    run("""
import assert from 'node:assert/strict';
import {workerReader} from './ui/inflate.js';
let calls = 0, fail = false;
const receive = workerReader((bytes, inflate) => inflate(bytes));
globalThis.self = {postMessage({inflate}) {
  calls++;
  receive({data:fail ? {error:"failed"} : {inflated:inflate}});
}};
const read = data => receive({data});
const part = new Uint8Array([0,1,2,3]).subarray(1);
(await read(part))[0] = 9;
assert.deepEqual(await read(part), part);
assert.equal(calls, 1);
part[1] = 7;
assert.deepEqual(await read(part), part);
assert.equal(calls, 2);
fail = true;
await assert.rejects(read(new Uint8Array(4)), /failed/);
fail = false;
await read(new Uint8Array(4));
assert.equal(calls, 4);
for (let i=5; i<=36; i++) await read(new Uint8Array(i));
await read(part);
assert.equal(calls, 37);
const large = new Uint8Array(300000);
await read(large);
await read(large);
assert.equal(calls, 39);
""")
