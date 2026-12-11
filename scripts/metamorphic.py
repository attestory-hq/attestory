"""Metamorphic stress run: every property over many seeds, Python and JavaScript.

    python scripts/metamorphic.py                     # seeds 0-199, all properties
    python scripts/metamorphic.py --seeds 0:1000 --property invariant_whitespace
    python scripts/metamorphic.py --no-js --list

Failures are minimized (snippets dropped while the property still fails) and
printed as a case to paste into tests/metamorphic/regressions.py. Failures
that are all known defects (regressions.py) are counted apart. Exit code 1
when anything else fails. See docs/METAMORPHIC.md.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from metamorphic.properties import BY_NAME, PROPERTIES
from metamorphic.regressions import known
from metamorphic.runner import describe, minimize, run


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--seeds", default="0:200", help="FIRST:LAST (LAST excluded), default 0:200")
    parser.add_argument("--property", action="append", help="only these properties (repeatable)")
    parser.add_argument("--no-js", action="store_true", help="Python only")
    parser.add_argument("--no-minimize", action="store_true")
    parser.add_argument("--list", action="store_true", help="list the properties and exit")
    args = parser.parse_args()
    if args.list:
        for prop in PROPERTIES:
            print(f"{prop.name:32} {prop.group:13} {prop.statement}")
        return 0
    first, last = (int(x) for x in args.seeds.split(":"))
    chosen = [BY_NAME[name] for name in args.property] if args.property else PROPERTIES
    started = time.time()
    found, count = run(chosen, range(first, last), javascript=not args.no_js)
    failures = [f for f in found if not known(f.prop, f.problems)]
    print(
        f"{count} cases in {time.time() - started:.0f} s, {len(found)} failing: "
        f"{len(found) - len(failures)} known defects, {len(failures)} new"
    )
    for (name, engine), n in sorted(Counter((f.prop, f.engine) for f in failures).items()):
        print(f"  new  {name:32} {engine:10} {n}")
    for (name, engine), n in sorted(Counter((f.prop, f.engine) for f in found if f not in failures).items()):
        print(f"  known {name:31} {engine:10} {n}")
    shown = set()
    for failure in failures:
        if failure.prop in shown:
            continue  # one minimized example per property
        shown.add(failure.prop)
        prop = BY_NAME[failure.prop]
        case, found = (failure.case, failure.problems) if args.no_minimize else minimize(prop, failure)
        print("\n" + describe(prop, failure, case, found))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
