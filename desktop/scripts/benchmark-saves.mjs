// Invoked by scripts/benchmark_desktop.py. Compare the optimized path with
// independent standalone parsing, lint and comparison for every edited file.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {join} from "node:path";
import {audit, lint, readWorkbook} from "../ui/vendor/attestory-core.mjs";
import {checkSaved, combine} from "../ui/report.js";
import {unpack} from "../ui/session.js";

const [folder, size, runs] = process.argv.slice(2);
const read = name => new Uint8Array(readFileSync(join(folder, name + ".xlsx")));
const bytes = read("base");
const baseline = await readWorkbook(bytes);
const initial = await checkSaved(null, bytes, {retain: true});
assert.equal(initial.facts.formulas, Number(size));
const prior = lint(baseline);
const repacked = new Uint8Array(bytes.length + 1);
repacked.set(bytes);
repacked[bytes.length - 2] = 1; // only change the ZIP comment
const median = a => a.sort((x,y) => x-y)[Math.floor(a.length / 2)];
console.log("| Formulas | Edit | Median ms | Sheets reused | First signal ms |");
console.log("|---:|---|---:|---:|---:|");
for (const name of ["same", "repacked", "overwrite", "input", "bulk", "insert", "strings"]) {
  const saved = name === "same" ? bytes : name === "repacked" ? repacked : read(name);
  const durations = [], signals = [];
  let result;
  for (let run = 0; run < Number(runs); run++) {
    const started = performance.now();
    result = await checkSaved(null, saved, {retain: true, previous: initial.next, reuseHash: baseline.sha256,
      early: kind => {
        if (name === "overwrite") assert.equal(kind, "formula_replaced");
        signals.push(Math.round(performance.now() - started));
      }});
    durations.push(result.facts.ms);
  }
  const {timings} = result.facts;
  console.log(`| ${size} | ${name} | ${median(durations)} | ${timings.reusedSheets} | ${median(signals) ?? "—"} |`);
  if (name === "same" || name === "repacked") {
    assert.equal(result.unchanged, true);
    assert.equal(result.next, initial.next);
    assert.equal(timings.reusedSheets, 5);
    assert.deepEqual(timings.rules, {});
    continue;
  }
  assert.ok(!result.unchanged);
  const candidate = await readWorkbook(saved);
  assert.deepEqual(unpack(result.next).snapshot, candidate);
  assert.deepEqual(result.report, combine(audit(baseline, candidate), lint(candidate), prior));
  assert.ok(timings.rules.ERR006 >= 0);
  if (name === "strings") assert.equal(timings.reusedSheets, 0);
  if (name === "overwrite") {
    assert.equal(timings.reusedSheets, 4);
    assert.equal(signals.length, Number(runs));
    assert.equal(result.report.outcome, "FAIL");
  }
}
