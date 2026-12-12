"""Benchmark standalone lint in Python and Node 22. See docs/BENCHMARK.md."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT)]

from metamorphic.engine import Job, run_javascript, run_python
from metamorphic.model import Model

from benchmarks.lint import cases, score, scorecard, workbook


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--strict", action="store_true", help="also exit 1 on incorrect verdicts")
    args = parser.parse_args()
    revision = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    if subprocess.check_output(["git", "status", "--porcelain", "--", "src", "web/attestory-core.mjs"], cwd=ROOT):
        revision += "-dirty"
    suite = cases()
    jobs = {case["id"]: Job(Model(*workbook(case))) for case in suite}
    results = {}
    for engine, run in (("Python", run_python), ("JavaScript", run_javascript)):
        reports = run(jobs, rules=None)
        rows = []
        for case in suite:
            report = reports[case["id"]]
            rows.append(score(case, report.outcome, report.cells, report.error))
        results[engine] = rows
    args.out.mkdir(parents=True, exist_ok=True)
    report = scorecard(results, revision)
    (args.out / "SCORECARD.md").write_text(report, encoding="utf-8")
    data = {"revision": revision, "engines": results}
    (args.out / "results.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(report)
    bad = {"incomplete", "error"}
    if args.strict:
        bad.update({"miss", "off-target", "false alarm"})
    return int(any(row["status"] in bad for rows in results.values() for row in rows))


if __name__ == "__main__":
    sys.exit(main())
