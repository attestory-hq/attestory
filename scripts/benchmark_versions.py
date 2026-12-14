"""Version-pair benchmark: how reliably compare fails regressions and passes
legitimate edits. See docs/BENCHMARK.md.

    python scripts/benchmark_versions.py --out docs/benchmark
    python scripts/benchmark_versions.py --seeds 0:10 --suites synthetic --out /tmp/bench
    python scripts/benchmark_versions.py --real pairs.jsonl --out /private/folder   # never commit
    python scripts/benchmark_versions.py --engine ../main --out /tmp/base   # these cases, another checkout's code

Writes results.json (every case, every measure, the configuration),
SCORECARD.md, MISSED.md and BACKLOG.md.
"""

from __future__ import annotations

import argparse
import json
import platform
import resource
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _engine_argument() -> Path:
    """The checkout whose attestory is measured (--engine), read before
    attestory is imported: the cases always come from this checkout's
    benchmarks/, so two checkouts' code is measured on the same pairs."""
    for index, arg in enumerate(sys.argv):
        if arg == "--engine" and index + 1 < len(sys.argv):
            return Path(sys.argv[index + 1]).resolve()
        if arg.startswith("--engine="):
            return Path(arg.split("=", 1)[1]).resolve()
    return ROOT


ENGINE = _engine_argument()
sys.path[:0] = [str(ENGINE / "src"), str(ROOT)]

from attestory import __version__
from attestory.core.audit import AUDIT_LINT_RULES
from benchmarks.versions import metrics, recalc, report, suites
from benchmarks.versions.run import run_all


def _git(*args) -> str:
    run = subprocess.run(["git", *args], cwd=ENGINE, capture_output=True, text=True, check=False)
    return run.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--seeds", default="0:40", help="synthetic model seeds FIRST:LAST (LAST excluded)")
    parser.add_argument("--suites", default="synthetic,fixtures,injected")
    parser.add_argument("--real", type=Path, help="JSON-lines file of confirmed real pairs (private)")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--memory", action="store_true", help="trace peak memory per case (slower)")
    parser.add_argument("--engine", type=Path, default=ROOT,
                        help="checkout whose attestory is measured, on this checkout's cases (default: this one)")
    args = parser.parse_args()
    import attestory
    if Path(attestory.__file__).resolve().parents[1] != (ENGINE / "src").resolve():
        print(f"attestory was imported from {attestory.__file__}, not {ENGINE / 'src'}", file=sys.stderr)
        return 2

    if not recalc.available():
        print("LibreOffice (soffice) is needed to save formula results: see docs/BENCHMARK.md.", file=sys.stderr)
        return 2
    first, last = (int(x) for x in args.seeds.split(":"))
    chosen = [s.strip() for s in args.suites.split(",") if s.strip()]
    cases = []
    if "synthetic" in chosen:
        cases += suites.synthetic(range(first, last))
    if "fixtures" in chosen:
        cases += suites.fixtures()
    if "injected" in chosen:
        cases += suites.injected()
    if args.real:
        cases += suites.real(args.real)
    print(f"{len(cases)} cases; running compare", file=sys.stderr)
    records = run_all(cases, memory=args.memory, progress=lambda i, n: print(f"  {i}/{n}", file=sys.stderr))

    groups = {}
    for suite in [s for s in ("synthetic", "injected", "fixtures", "real") if any(r["suite"] == s for r in records)]:
        for split in ("dev", "heldout"):
            mine = [r for r in records if r["suite"] == suite and r["split"] == split]
            if mine:
                groups[f"{suite} {split}"] = {"summary": metrics.summary(mine)}
    mutated = [r for r in records if r["suite"] in {"synthetic", "injected"}]
    results = {
        "meta": {
            "attestory_version": __version__, "commit": _git("rev-parse", "--short", "HEAD"),
            "cases_from": "this checkout" if ENGINE == ROOT else str(ROOT.name),
            "dirty": bool(_git("status", "--porcelain", "--untracked-files=no")),
            "python": f"Python {platform.python_version()} on {platform.system()}",
            "libreoffice": recalc.version(), "compare_lint_rules": list(AUDIT_LINT_RULES),
            "configuration": "attestory.core.audit(baseline, candidate) with no rules file or change list",
            "seeds": args.seeds, "suites": chosen + (["real"] if args.real else []),
            "held_out_share": f"{suites.HELD_OUT_SHARE}/10 of families, by hash of suite and family",
            "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
            "dropped_no_effect": dict(sorted(suites.NO_EFFECT.items())),
        },
        "groups": groups,
        "by_mutation": metrics.by_mutation(mutated),
        "by_rule": metrics.by_rule(mutated),
        "runtime": metrics.runtime(records),
        "records": records,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "results.json").write_text(json.dumps(results, separators=(",", ":")) + "\n", encoding="utf-8")
    (args.out / "SCORECARD.md").write_text(report.scorecard(results), encoding="utf-8")
    (args.out / "MISSED.md").write_text(report.missed(results), encoding="utf-8")
    (args.out / "BACKLOG.md").write_text(report.backlog(results), encoding="utf-8")
    print(f"wrote {args.out}/results.json, SCORECARD.md, MISSED.md, BACKLOG.md", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
