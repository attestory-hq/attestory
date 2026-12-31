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
assert.equal(get("folder-name").textContent,"Forecast");
assert.match(get("folder-progress").textContent,/couldn’t finish/);
assert.equal(list.children.length,1);
assert.match(text(list),/West · B1:B2478/);
assert.match(text(list),/2478 cells · on a hidden sheet/);
find("folder-items","Review cells").onclick();
assert.equal(list.children.length,12);
assert.equal(text(list).split("on a hidden sheet").length - 1, 11);
const address = cell => all(list).some(n => n.className === "address" &&
  n.children.map(c => c.textContent).join("") === "West!" + cell);
assert(address("B1"));
find("folder-items","Next").onclick();
assert(address("B11"));
find("folder-items","Previous").onclick();
assert(address("B1"));
const jump = all(list).find(n => n.tag === "select");
jump.value = "247";
jump.onchange();
assert(address("B2478"));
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
await read({forget:true});
await read(part);
assert.equal(calls, 40);
""")


def test_reopening_and_prioritizing_incomplete_checks():
    run("""
import assert from "node:assert/strict";
import {openRows} from "./ui/freshness.js";
import {reviewRows, folderHeading, folderLead} from "./ui/coverage.js";
const w = {id:"a", path:"/North/Plan.xlsx", name:"Plan.xlsx", checking:true};
const warning = {name:w.name, outcome:"FAIL", reveal:w.id, message:"Shorter range"};
const rows = openRows({workbooks:[w], notices:[warning]});
assert.equal(rows.length, 1);
assert.equal(rows[0].mistake, true);
assert.match(rows[0].sentence, /Checking the latest version.*Shorter range/);
assert(!rows[0].report);
const clean = {...w, checking:false, last:{outcome:"PASS", headline:"No mistakes found"}};
assert(!openRows({workbooks:[clean], notices:[warning]})[0].mistake);
const open = Array.from({length:7}, (_, i) => ({...clean, id:String(i), path:i+".xlsx"}));
const stopped = {...warning, outcome:"INCOMPLETE", place:"North/Reports"};
const list = reviewRows(openRows({workbooks:[...open,w], notices:[{...stopped,reveal:"other"}]}), []);
assert.equal(list.rows[0].place, "North/Reports");
assert(list.rows[0].incomplete);
assert(list.rows[1].checking);
const c = {name:"Reports", covered:1, total:201, online:200};
assert.equal(folderHeading(c), "Watching 1 spreadsheet");
assert.match(folderLead(c), /200 spreadsheets are only online/);
""")


def test_reopen_rechecks_only_unresolved_edits_from_the_same_file(tmp_path):
    book = Workbook()
    sheet = book.active
    sheet.title = "Plan"
    for row in range(1, 12):
        sheet[f"A{row}"] = row
        sheet[f"B{row}"] = f"=A{row}*2"
    sheet["B12"] = "=SUM(B1:B11)"
    book.save(tmp_path / "clean.xlsx")
    sheet["B6"] = 12
    sheet["B12"] = "=SUM(B1:B10)"
    book.save(tmp_path / "broken.xlsx")
    sheet["D1"] = "Note"
    book.save(tmp_path / "edited.xlsx")
    sheet["B12"] = "=SUM(B1:B11)"
    book.save(tmp_path / "partial.xlsx")
    run("""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {PendingEdits} from './ui/session.js';
import {fullCheck} from './ui/report.js';
import {describeReview} from './ui/review.js';
const path = "/North/Plan.xlsx";
const edits = new PendingEdits();
const check = (file, previous) => fullCheck(new Uint8Array(readFileSync(process.argv[1]+"/"+file+".xlsx")),
  previous, "Plan.xlsx", null, null, null, null, true, edits.read(path));
const original = await check("clean");
const broken = await check("broken", original.next);
edits.remember(path, broken.review, new Set());
assert.deepEqual(edits.read("/South/Plan.xlsx"), []);
const locations = r => r.items.filter(f=>f.pendingEdit).map(f=>f.location).sort();
assert.deepEqual(locations(broken.review), ["Plan!B12","Plan!B6"]);
for (const file of ["broken","edited"]) {
  const {review} = await check(file, broken.next);
  assert.deepEqual(locations(review), locations(broken.review));
  const status = describeReview(review, new Set());
  assert.equal(status.outcome,"FAIL");
  assert.deepEqual(status.problems, []);
}
edits.remember(path, {incomplete:true}, new Set());
assert.equal(edits.read(path).length, 2);
const partial = await check("partial", broken.next);
assert.deepEqual(locations(partial.review), ["Plan!B6"]);
edits.remember(path, partial.review, new Set());
const repeated = await check("partial",partial.next);
assert.deepEqual(locations(repeated.review), ["Plan!B6"]);
assert.deepEqual(describeReview(repeated.review,new Set()).problems, []);
const repaired = await check("clean", repeated.next);
assert.deepEqual(locations(repaired.review), []);
edits.remember(path, repaired.review, new Set());
assert.deepEqual(edits.read(path), []);
const ignore = new Set(broken.review.items.filter(f=>f.pendingEdit).map(f=>f.signature));
edits.remember(path, broken.review, ignore);
assert.deepEqual(edits.read(path), []);
""", tmp_path)


def test_unavailable_warning_and_folder_coverage():
    run("""
import assert from "node:assert/strict";
import {openRows} from "./ui/freshness.js";
import {folderHeading, folderLead} from "./ui/coverage.js";
const w = {name:"Forecast.xlsx", path:"/South/Forecast.xlsx", id:"south"};
const n = {name:w.name, reveal:w.id, outcome:"FAIL", message:"Range narrowed"};
for (const status of [{unavailable:"No local copy"}, {last:{outcome:"INCOMPLETE",headline:"Stopped"}}]) {
  const rows = openRows({workbooks:[{...w,...status}], notices:[n]});
  assert.equal(rows.length,1);
  assert.match(rows[0].sentence,/Last check found: Range narrowed/);
  assert(!rows[0].mistake);
}
const last = {outcome:"ERROR", headline:"Locked", previous_warning:n.message};
assert.match(openRows({workbooks:[{...w,last}]})[0].sentence,/Locked.*Range narrowed/);
for (const [field,text] of [["protected","password-protected"],["large","too large"],["online","only online"]]) {
  const c = {name:"Reports", covered:1,total:201,[field]:200};
  assert.equal(folderHeading(c),"Watching 1 spreadsheet");
  assert(folderLead(c).includes(text));
}
assert.equal(folderHeading({covered:0,total:0}),"Waiting for spreadsheets");
""")


def test_reopen_alignment_identity_and_restoration(tmp_path):
    for case in ("base", "broken", "row", "column", "rename", "hidden", "note",
                 "different", "smaller", "changed_formula", "changed_value", "cleared"):
        book = Workbook()
        sheet = book.active
        sheet.title = "Revised" if case == "rename" else "Plan"
        support = book.create_sheet("Support")
        support["A2"] = 4
        if case == "hidden":
            sheet.sheet_state = "veryHidden"
        if case == "different":
            sheet["A1"], sheet["C11"] = "Staff roster", "Manager"
        else:
            offset = 7 if case == "row" else 0
            col = int(case == "column")
            for i in range(2, 6 if case == "smaller" else 31):
                row = i + offset
                sheet.cell(row, 1 + col, f"Product {i}")
                sheet.cell(row, 2 + col, i)
                sheet.cell(row, 3 + col, f"={'C' if col else 'B'}{row}*Support!$A$2")
            if case not in ("base", "smaller"):
                sheet.cell(11 + offset, 3 + col).value = {
                    "changed_formula": "=B11*1000", "changed_value": -55, "cleared": None,
                }.get(case, 44)
            if case == "note":
                support["A4"] = "Comment"
        book.save(tmp_path / f"{case}.xlsx")
    run("""
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {fullCheck} from "./ui/report.js";
import {PendingEdits} from "./ui/session.js";
import {describeReview} from "./ui/review.js";
import {openModel,openSentence} from "./ui/open-model.js";
const path = "/North/Plan.xlsx";
const cache = new PendingEdits();
const bytes = name => new Uint8Array(readFileSync(process.argv[1]+"/"+name+".xlsx"));
const check = (name, prev) => fullCheck(bytes(name),prev,"Plan.xlsx",null,null,null,null,true,cache.read(path));
const base = await check("base");
const broken = await check("broken",base.next);
const save = r => cache.remember(path, r.review, new Set());
const status = r => describeReview(r.review,new Set());
save(broken);
const fast = await cache.unchanged(path,bytes("broken"));
assert(fast.timings.reusedReopen);
assert.equal(describeReview(fast,new Set()).outcome,"FAIL");
assert.deepEqual(describeReview(fast,new Set()).problems,[]);
assert.equal(await cache.unchanged(path,bytes("note")),null);
assert.equal(await cache.unchanged("/South/Plan.xlsx",bytes("broken")),null);
for (const [name,cell] of Object.entries({row:"Plan!C18",column:"Plan!D11",rename:"Revised!C11",
    note:"Plan!C11",hidden:"Plan!C11",changed_value:"Plan!C11",cleared:"Plan!C11",changed_formula:"Plan!C11"})) {
  save(broken);
  const result = await check(name,broken.next);
  const model = openModel(result.review);
  assert.deepEqual(model.mistakes.map(f => f.location),[cell],name);
  assert.equal(status(result).outcome,"FAIL",name);
  assert.equal(model.mistakes[0].hiddenSheet, name === "hidden");
  assert.deepEqual(status(result).problems,[],name);
  if (["note","hidden","changed_value"].includes(name)) {
    save(result);
    const restored = await check("base",result.next);
    assert.equal(status(restored).outcome,"PASS",name);
    assert(openModel(restored.review).allResolved,name);
  }
}
for (const [name,snapshot] of [["different",broken.next],["smaller",broken.next],["note",undefined]]) {
  save(broken);
  const result = await check(name,snapshot);
  assert.equal(status(result).outcome,"INCOMPLETE",name);
  const model = openModel(result.review);
  assert.match(openSentence(model),/couldn’t be verified/);
  assert.deepEqual(model.mistakes,[]);
  assert.deepEqual(status(result).problems,[]);
  save(result);
  assert(!cache.has(path));
}
""", tmp_path)


def test_warm_save_analysis_matches_cold_with_changed_dependencies(tmp_path):
    book = Workbook()
    sheet = book.active
    sheet.title = "Budget"
    sheet.append([10, 15, 30, "=SUM(A1:C1)", "=D1/Drivers!A1"])
    sheet.append([2, 3, 4, "=SUM(A2:C2)", "=D2/Drivers!A1"])
    drivers = book.create_sheet("Drivers")
    versions = []
    for n, (amount, formula) in enumerate([(1, "=SUM(A1:C1)"), (0, "=SUM(A1:C1)"),
                                            (1, "=SUM(A1:B1)"), (2, "=SUM(A1:C1)")]):
        drivers["A1"] = amount
        sheet["D1"] = formula
        path = tmp_path / f"version{n}.xlsx"
        book.save(path)
        versions.append(str(path))
    run("""
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {checkSaved} from "./ui/report.js";
import {createSaveAnalyzer} from "./ui/vendor/attestory-core.mjs";
const analyze = createSaveAnalyzer();
let previous;
for (const path of process.argv.slice(1)) {
  const bytes = new Uint8Array(readFileSync(path));
  const options = {retain:true,previous};
  const cold = await checkSaved(null, bytes, options);
  const warm = await checkSaved(null, bytes, {...options,analyze});
  assert.deepEqual(warm.review, cold.review);
  assert.deepEqual(warm.report.findings, cold.report.findings);
  assert.equal(warm.report.outcome, cold.report.outcome);
  previous = warm.next;
}
""", *versions)
