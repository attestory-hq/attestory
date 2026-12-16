"""Build game/pool.json: the challenge game's questions, with Attestory's verdicts.

Each question comes from game/generate.py with its answer already calculated.
This script runs both lint engines (Python, and JavaScript in Node 22) on
every question's workbook and records which rules flag E2, so the page can
say whether Attestory caught it. The engines must agree on every question:
a disagreement is a parity bug, and the build stops on it.

Only questions that LibreOffice and Microsoft Excel calculated to the same
value as the game are kept (game/verification.json, written by
scripts/verify_game_pool.py).

    python scripts/build_game_pool.py            # write game/pool.json
    python scripts/build_game_pool.py --check    # fail if it is out of date
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT)]

from metamorphic.engine import Job, run_javascript, run_python
from metamorphic.model import Model

from game.generate import AMOUNTS, LEVELS, questions, sales

POOL = ROOT / "game" / "pool.json"
VERIFICATION = ROOT / "game" / "verification.json"
TARGET = "Sales!E2"


def model(question: dict) -> Model:
    """The question's workbook, with results saved as Excel would save them."""
    results = {TARGET: question["value"]}
    if "total" in question:
        results["Sales!B6"] = sum(AMOUNTS)
    return Model({"Sales": sales(question.get("total"), question["formula"])}, results)


def verdicts(pool: list[dict]) -> dict[str, list[str]]:
    """The rule codes both engines report on E2, by question id."""
    jobs = {q["id"]: Job(model(q)) for q in pool}
    runs = {name: run(jobs, rules=None) for name, run in (("Python", run_python), ("JavaScript", run_javascript))}
    out, problems = {}, []
    for q in pool:
        codes = {}
        for name, results in runs.items():
            result = results[q["id"]]
            if result.error or result.outcome not in {"PASS", "FAIL"}:
                problems.append(f"{q['id']} {q['formula']}: {name} {result.outcome} {result.error or ''}")
            codes[name] = sorted({code for code, _, _ in result.cells.get(TARGET, ())})
        if codes["Python"] != codes["JavaScript"]:
            problems.append(f"{q['id']} {q['formula']}: Python {codes['Python']}, JavaScript {codes['JavaScript']}")
        out[q["id"]] = codes["Python"]
    if problems:
        raise SystemExit("The engines did not agree:\n" + "\n".join(problems))
    return out


def verified(pool: list[dict]) -> list[dict]:
    """The questions LibreOffice and Excel both calculated to the same value.

    A question using a function an application lacks (Excel 2016 has no
    XLOOKUP; verification.json holds None for it there) waits until a
    version that has it checks it. Any other difference stops
    the build: it means game/evaluate.py is wrong somewhere.
    """
    data = json.loads(VERIFICATION.read_text(encoding="utf-8"))["results"]
    out, problems = [], []
    for q in pool:
        found = data.get(q["id"])
        if found is None:
            problems.append(f"{q['formula']}: not verified, run scripts/verify_game_pool.py")
            continue
        if None in found.values():
            continue
        wrong = {app: value for app, value in found.items() if value != q["value"]}
        if wrong:
            problems.append(f"{q['formula']} {q.get('total', '')}: game {q['value']!r}, {wrong}")
            continue
        out.append(q)
    if problems:
        raise SystemExit("Spreadsheet applications disagree with the game:\n" + "\n".join(problems))
    return out


def build() -> dict:
    pool = verified(questions())
    found = verdicts(pool)
    for q in pool:
        q["attestory"] = found[q["id"]]
    return {
        "levels": [{"level": n, "name": name, "most": most} for n, (most, name) in enumerate(LEVELS, 1)],
        "questions": pool,
    }


def summary(data: dict) -> str:
    rows = ["level  questions  mistakes  correct  Attestory right"]
    for level in (1, 2, 3):
        group = [q for q in data["questions"] if q["level"] == level]
        right = sum(bool(q["attestory"]) == (q["answer"] == "no") for q in group)
        answers = Counter(q["answer"] for q in group)
        rows.append(f"{level:>5}  {len(group):>9}  {answers['no']:>8}  {answers['yes']:>7}  {right:>8}/{len(group)}")
    return "\n".join(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="fail if game/pool.json is out of date")
    args = parser.parse_args()
    data = build()
    text = json.dumps(data, indent=1, ensure_ascii=False) + "\n"
    print(summary(data))
    if args.check:
        if not POOL.exists() or POOL.read_text(encoding="utf-8") != text:
            print("game/pool.json is out of date: run python scripts/build_game_pool.py", file=sys.stderr)
            return 1
        return 0
    POOL.write_text(text, encoding="utf-8")
    print(f"Wrote {POOL.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
