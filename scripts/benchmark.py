"""Time and measure the Python and JavaScript cores on a synthetic workbook.

Builds a workbook of SHEETS tabs: half are data tabs (typed values only), half
are formula schedules (row formulas reading the data tab beside them, a total
per column, a few lookups). Then, in each core, it reads the workbook, lints
it, and audits it against a copy with one input changed, and prints the
seconds and peak memory of each step.

    python scripts/benchmark.py                   # 20 tabs, 100,000 cells
    python scripts/benchmark.py --sheets 4 --rows 200

Python memory is tracemalloc's peak for the step (tracing slows Python down,
so its times come from a separate untraced run); JavaScript memory is the
process's resident size after the step. Needs node for the JavaScript core.
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from attestory.core import audit, read_workbook
from attestory.core.lint import lint

JS = """
import {readFileSync} from "node:fs";
const core = await import(process.argv[2]);
const [a, b] = process.argv.slice(3);
const mb = () => Math.round(process.memoryUsage().rss / 1048576);
const out = {};
let t = performance.now();
const before = await core.readWorkbook(new Uint8Array(readFileSync(a)));
const after = await core.readWorkbook(new Uint8Array(readFileSync(b)));
out.read = [(performance.now() - t) / 2000, mb()];
t = performance.now(); const linted = core.lint(after); out.lint = [(performance.now() - t) / 1000, mb()];
t = performance.now(); const report = core.audit(before, after); out.audit = [(performance.now() - t) / 1000, mb()];
out.findings = [linted.findings.length, report.outcome];
console.log(JSON.stringify(out));
"""


def build(path: Path, sheets: int, rows: int, cols: int, change: bool) -> None:
    rng = random.Random(7)
    book = openpyxl.Workbook()
    book.remove(book.active)
    for index in range(sheets):
        sheet = book.create_sheet(f"Tab{index + 1}")
        if index % 2 == 0:  # data: an id column, then numbers
            for row in range(1, rows + 1):
                sheet.cell(row, 1, row)
                for col in range(2, cols + 1):
                    value = round(rng.uniform(0, 1000), 2)
                    if change and index == 0 and row == 2 and col == 2:
                        value += 1
                    sheet.cell(row, col, value)
            continue
        data = f"Tab{index}"
        for row in range(1, rows):
            sheet.cell(row, 1, f"=VLOOKUP({row},{data}!$A$1:$B${rows},2,FALSE)")
            for col in range(2, cols + 1):
                letter = get_column_letter(col)
                sheet.cell(row, col, f"={data}!{letter}{row}*1.05+{get_column_letter(col - 1)}{row}/10")
        for col in range(1, cols + 1):
            letter = get_column_letter(col)
            sheet.cell(rows, col, f"=SUM({letter}1:{letter}{rows - 1})")
    book.save(path)


def python_steps(original: Path, edited: Path) -> dict:
    out = {}
    for traced in (False, True):
        if traced:
            tracemalloc.start()
        t = time.perf_counter()
        before, after = read_workbook(original), read_workbook(edited)
        read = (time.perf_counter() - t) / 2
        peak = tracemalloc.get_traced_memory()[1] if traced else 0
        steps = {"read": (read, peak)}
        steps_to_run = (("lint", lambda a=after: lint(a)), ("audit", lambda b=before, a=after: audit(b, a)))
        for name, step in steps_to_run:
            if traced:
                tracemalloc.reset_peak()
            t = time.perf_counter()
            result = step()
            steps[name] = (time.perf_counter() - t, tracemalloc.get_traced_memory()[1] if traced else 0)
            if name == "lint":
                linted = len(result.findings)
            else:
                outcome = result.outcome
        if traced:
            tracemalloc.stop()
            for name in steps:
                out[name] = (out[name][0], steps[name][1] / 1e6)
        else:
            out = steps
    out["findings"] = (linted, outcome)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sheets", type=int, default=20)
    parser.add_argument("--rows", type=int, default=500)
    parser.add_argument("--cols", type=int, default=10)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        original, edited = Path(tmp, "original.xlsx"), Path(tmp, "edited.xlsx")
        build(original, args.sheets, args.rows, args.cols, change=False)
        build(edited, args.sheets, args.rows, args.cols, change=True)
        cells = args.sheets * args.rows * args.cols
        print(f"{args.sheets} tabs, {cells:,} cells, {original.stat().st_size / 1e6:.1f} MB")
        python = python_steps(original, edited)
        print(f"Python      read {python['read'][0]:6.2f} s {python['read'][1]:6.0f} MB peak | "
              f"lint {python['lint'][0]:6.2f} s {python['lint'][1]:6.0f} MB | "
              f"audit {python['audit'][0]:6.2f} s {python['audit'][1]:6.0f} MB | "
              f"{python['findings'][0]} lint findings, audit {python['findings'][1]}")
        if shutil.which("node") is None:
            print("JavaScript  skipped: node is not installed")
            return
        script = Path(tmp, "bench.mjs")
        script.write_text(JS, encoding="utf-8")
        run = subprocess.run(
            ["node", str(script), (ROOT / "web" / "attestory-core.mjs").as_uri(), str(original), str(edited)],
            capture_output=True, text=True, check=True,
        )
        js = json.loads(run.stdout)
        print(f"JavaScript  read {js['read'][0]:6.2f} s {js['read'][1]:6.0f} MB rss  | "
              f"lint {js['lint'][0]:6.2f} s {js['lint'][1]:6.0f} MB | "
              f"audit {js['audit'][0]:6.2f} s {js['audit'][1]:6.0f} MB | "
              f"{js['findings'][0]} lint findings, audit {js['findings'][1]}")


if __name__ == "__main__":
    main()
