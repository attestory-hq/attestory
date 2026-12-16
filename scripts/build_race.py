"""Build the race: game/race.json from game/race.py, then the page from it.

    python scripts/build_race.py data                        # write game/race.json
    python scripts/build_race.py page --out site/race/index.html

``data`` runs both lint engines (Python, and JavaScript in Node 22) and
stops unless both report findings on exactly the planted cells and nothing
on the clean sheet, every value on the page was confirmed by LibreOffice
and Excel (game/verification.json), and a check takes under a second.
``page`` only reads game/race.json, so the site builds without Node.
"""

import argparse
import base64
import html
import json
import re
import sys
import time
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT)]

DATA = ROOT / "game" / "race.json"
VERIFICATION = ROOT / "game" / "verification.json"
TEMPLATE = ROOT / "web" / "race.template.html"
# Where link previews (Slack, LinkedIn) fetch the brand image from.
ORIGIN = "https://getattestory.com"


def _model(cells):
    from metamorphic.model import Model

    from game.race import values

    found = values(cells)
    formulas = {ref for ref, v in cells.items() if isinstance(v, str) and v.startswith("=")}
    return Model({"Sales": cells}, {f"Sales!{ref}": found[ref] for ref in formulas})


def data() -> dict:
    from metamorphic.engine import Job, run_javascript, run_python
    from metamorphic.model import build

    from attestory.core import read_workbook
    from attestory.core.lint import lint
    from game.race import race, sheets, values

    clean, planted = sheets()
    checks = json.loads(VERIFICATION.read_text(encoding="utf-8"))["race"]
    for name, cells in (("race-clean", clean), ("race-planted", planted)):
        expected = values(cells)
        formulas = {ref for ref, v in cells.items() if isinstance(v, str) and v.startswith("=")}
        if set(checks.get(name, {})) != formulas:
            raise SystemExit(f"{name} isn't verified: run scripts/verify_game_pool.py")
        for ref in formulas:
            if set(checks[name][ref].values()) != {expected[ref]}:
                raise SystemExit(f"{name} {ref}: game {expected[ref]!r}, applications {checks[name][ref]}")

    page = race()
    jobs = {"clean": Job(_model(clean)), "planted": Job(_model(planted))}
    runs = {"Python": run_python(jobs, rules=None), "JavaScript": run_javascript(jobs, rules=None)}
    for engine, results in runs.items():
        if results["clean"].findings:
            raise SystemExit(f"{engine} reports findings on the clean sheet")
        flagged = {location.removeprefix("Sales!") for location in results["planted"].cells}
        if flagged != set(page["mistakes"]):
            raise SystemExit(f"{engine} flags {sorted(flagged)}, not the planted {sorted(page['mistakes'])}")
    if runs["Python"]["planted"].cells != runs["JavaScript"]["planted"].cells:
        raise SystemExit("The engines report different findings")

    workbook = build(_model(planted))
    started = time.perf_counter()
    lint(read_workbook(workbook))
    if time.perf_counter() - started >= 1:
        raise SystemExit("The page says Attestory takes under a second; it took longer")

    # The finding the page shows for a cell: its most serious, as the
    # engine words it.
    order = {"blocking": 0, "warning": 1, "review": 2}
    for ref, mistake in page["mistakes"].items():
        found = [f for f in runs["Python"]["planted"].findings if f["location"] == f"Sales!{ref}"]
        top = min(found, key=lambda f: (order.get(f["severity"], 3), f.get("code") or "~"))
        mistake["attestory"] = {k: top[k] for k in ("code", "title", "explanation", "next_step") if k in top}
    return page


# Shares (column J) keep one decimal, as a percentage column would show.
DECIMALS = {"J": 1}


def _shown(value, ref: str = "") -> str:
    if isinstance(value, bool) or value is None:
        return "" if value is None else str(value).upper()
    if isinstance(value, (int, float)):
        return f"{value:,.{DECIMALS.get(ref[:1], 0)}f}"
    return str(value)


def page(race: dict) -> str:
    cells = race["cells"]
    rows = max(int(re.sub(r"[A-Z]", "", ref)) for ref in cells)
    columns = "ABCDEFGHIJ"
    head = "".join(f"<th>{c}</th>" for c in columns)
    body = []
    for row in range(1, rows + 1):
        tds = []
        for col in columns:
            ref = f"{col}{row}"
            cell = cells.get(ref)
            if cell is None:
                tds.append(f'<td data-ref="{ref}"></td>')
                continue
            kind = "n" if isinstance(cell["value"], (int, float)) else "t"
            tds.append(f'<td class="{kind}" data-ref="{ref}"><button data-ref="{ref}">{html.escape(_shown(cell["value"], ref))}</button></td>')
        body.append(f"<tr><th>{row}</th>{''.join(tds)}</tr>")
    logo = (ROOT / "desktop/ui/attestory.svg").read_text(encoding="utf-8")
    favicon = next(line for line in (ROOT / "web/index.template.html").read_text(encoding="utf-8").splitlines()
                   if line.startswith('<link rel="icon"'))
    shown = {ref: {"value": _shown(c["value"], ref), **({"formula": c["formula"]} if "formula" in c else {})}
             for ref, c in cells.items()}
    reveal = {ref: {**m, "value": _shown(m["value"], ref), "correct": _shown(m["correct"], ref)}
              for ref, m in race["mistakes"].items()}
    hashed = {ref: _hash(ref) for ref in cells}
    if len(set(hashed.values())) != len(hashed):
        raise SystemExit("Two cells share a hash: change KEY")
    game = {
        "cells": shown,
        "mistakes": sorted(hashed[ref] for ref in race["mistakes"]),
        "affected": sorted(hashed[ref] for ref in race["affected"]),
        "reveal": _scramble(json.dumps(reveal, ensure_ascii=False)),
    }
    return Template(TEMPLATE.read_text(encoding="utf-8")).substitute(
        logo=logo, favicon=favicon, count=len(race["mistakes"]), key=KEY, origin=ORIGIN,
        css=(ROOT / "web" / "game.css").read_text(encoding="utf-8"),
        highlight=(ROOT / "web" / "highlight.js").read_text(encoding="utf-8"),
        verdict=(ROOT / "web" / "verdict.js").read_text(encoding="utf-8"),
        head=head, rows="".join(body), xlsx=base64.b64encode(workbook(race)).decode(),
        game=json.dumps(game, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"),
    )


# The answers are in the page, but not readable at a glance: a player who
# hands the page to an AI shouldn't get them from its source. Flags are
# checked against hashes of the cells, and the reveal is decoded at the end.
# This hides them from a quick read, not from someone set on finding them.
KEY = "attestory-race"


def _hash(ref: str) -> str:
    """FNV-1a, 32 bits, of KEY and the cell, as the page computes it."""
    value = 0x811C9DC5
    for byte in f"{KEY}:{ref}".encode():
        value = ((value ^ byte) * 0x01000193) & 0xFFFFFFFF
    return f"{value:08x}"


def _scramble(text: str) -> str:
    key = KEY.encode()
    data = bytes(b ^ key[i % len(key)] for i, b in enumerate(text.encode()))
    return base64.b64encode(data).decode()


def workbook(race: dict) -> bytes:
    """The sheet as a player downloads it: its formulas, and the results
    Excel would have saved with them."""
    from metamorphic.model import Model, build

    cells = {ref: c.get("formula", c["value"]) for ref, c in race["cells"].items()}
    results = {f"Sales!{ref}": c["value"] for ref, c in race["cells"].items() if "formula" in c}
    return build(Model({"Sales": cells}, results))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("data", "page"))
    parser.add_argument("--out", type=Path, default=ROOT / "site" / "race" / "index.html")
    args = parser.parse_args()
    if args.step == "data":
        DATA.write_text(json.dumps(data(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Wrote {DATA.relative_to(ROOT)}")
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(page(json.loads(DATA.read_text(encoding="utf-8"))), encoding="utf-8")
        print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
