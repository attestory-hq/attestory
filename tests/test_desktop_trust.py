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
import {openModel} from './ui/open-model.js';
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
  previous = next;
  pending = review.items.filter(f => f.pendingEdit && f.signature);
}
""", str(tmp_path))


def test_range_navigation_and_visible_addresses():
    run(STUB + """
import {relatedFindings, relative} from './ui/changes.js';
assert.equal(relative("=SUM(A1:B2)+LOG10(C3)", "Plan!B2"), "=SUM(C[-1]R[-1]:C[0]R[0])+LOG10(C[1]R[1])");
const mistakes = Array.from({length:2478}, (_,i) => ({name:"Price", location:"West!B"+(i+1),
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
find("folder-items","Review cells").onclick();
assert.equal(list.children.length,12);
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
