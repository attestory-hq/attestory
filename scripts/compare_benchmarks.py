"""Compare two version-benchmark runs on the same cases; fail if any got worse.

    python scripts/compare_benchmarks.py BASE/results.json HEAD/results.json [--summary FILE]

Both runs come from scripts/benchmark_versions.py on the same checkout's
cases (the base one with --engine pointing at the base branch's checkout).
A case got worse when, by the head run's label for it:

- a regression the base run failed no longer fails (a mistake now missed),
- a legitimate edit the base run passed now fails (a new false alarm),
- or compare crashed on it where it didn't before.

Exits 1 when any case got worse, 0 otherwise. Cases that got better, and
cases only one run has, are listed but don't fail. Prints a Markdown summary
(also appended to --summary, such as $GITHUB_STEP_SUMMARY).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _records(path: Path) -> dict[str, dict]:
    return {r["id"]: r for r in json.loads(path.read_text(encoding="utf-8"))["records"]}


def _failed(record: dict) -> bool:
    return record["outcome"] == "FAIL"


def changes(base: dict[str, dict], head: dict[str, dict]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"worse": [], "better": [], "only_base": [], "only_head": []}
    for case, now in sorted(head.items()):
        before = base.get(case)
        if before is None:
            out["only_head"].append(case)
            continue
        truth = now["truth"]
        if now["outcome"] == "CRASH" and before["outcome"] != "CRASH":
            out["worse"].append(f"{case}: crashed ({now.get('error', '')})")
        elif truth == "regression" and _failed(before) and not _failed(now):
            out["worse"].append(f"{case}: regression no longer fails ({now['outcome']})")
        elif truth == "legitimate" and not _failed(before) and _failed(now):
            kinds = sorted({f["kind"] for f in now["findings"] if f["severity"] == "blocking"})
            out["worse"].append(f"{case}: legitimate edit now fails ({', '.join(kinds)})")
        elif truth == "regression" and not _failed(before) and _failed(now):
            out["better"].append(f"{case}: regression now fails")
        elif truth == "legitimate" and _failed(before) and not _failed(now):
            out["better"].append(f"{case}: legitimate edit now passes")
    out["only_base"] = sorted(set(base) - set(head))
    return out


def _caught(records: dict[str, dict]) -> str:
    regressions = [r for r in records.values() if r["truth"] == "regression"]
    legitimate = [r for r in records.values() if r["truth"] == "legitimate"]
    caught = sum(_failed(r) for r in regressions)
    false_alarms = sum(_failed(r) for r in legitimate)
    return f"{caught}/{len(regressions)} regressions fail, {false_alarms}/{len(legitimate)} legitimate edits fail"


def summary(base: dict, head: dict, found: dict[str, list[str]]) -> str:
    lines = ["## Version benchmark: base vs this change", "",
             f"- Base: {_caught(base)}", f"- This change: {_caught(head)}", ""]
    titles = {"worse": "Worse (fails the check)", "better": "Better",
              "only_head": "New cases", "only_base": "Cases no longer generated"}
    for key, title in titles.items():
        if found[key]:
            lines += [f"### {title}: {len(found[key])}", ""] + [f"- {item}" for item in found[key][:200]] + [""]
    lines.append("Result: " + ("FAIL, a case got worse." if found["worse"] else "PASS, no case got worse."))
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("base", type=Path)
    parser.add_argument("head", type=Path)
    parser.add_argument("--summary", type=Path, help="also append the Markdown summary to this file")
    args = parser.parse_args()
    base, head = _records(args.base), _records(args.head)
    found = changes(base, head)
    text = summary(base, head, found)
    print(text)
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as out:
            out.write(text)
    return 1 if found["worse"] else 0


if __name__ == "__main__":
    sys.exit(main())
