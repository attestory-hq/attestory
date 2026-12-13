"""Generate fixtures and report differences without changing any customer workbook."""

import argparse
import json
import subprocess
from pathlib import Path

from .cases import generate
from .dashboard import write_dashboard
from .runner import ROOT, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "build/consistency-report")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 on differences needing investigation",
    )
    parser.add_argument("--fixtures-only", action="store_true")
    args = parser.parse_args()
    folder = args.out.resolve()
    cases = generate(folder / "cases")
    if args.fixtures_only:
        return 0
    revision = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True
    ).strip()
    target = folder / "results.json"
    rows = run(cases, folder / "cases")
    target.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf8")
    tally = write_dashboard(rows, folder, revision)
    print(dict(tally), folder / "index.html")
    if any(
        "error" in row[channel] for row in rows for channel in ("cli", "web", "desktop")
    ):
        return 2
    return int(args.strict and bool(tally["difference"]))


if __name__ == "__main__":
    raise SystemExit(main())
