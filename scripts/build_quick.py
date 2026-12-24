"""Build the 60-second round from game/pool.json.

    python scripts/build_quick.py --out site/quiz/index.html --redirect-from site/quick/index.html

Five quick questions on the small Sales sheet, one tap each, the formula's
ranges outlined only once answered; then the player's score next to
Attestory's, and a reminder that real workbooks hold thousands. Only
questions Attestory answers right take part, so "Attestory: 5/5" is true of
every round; the page says so and links to the cases it gets wrong.
"""

import argparse
import base64
import json
import shutil
import sys
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from game.generate import sales

POOL = ROOT / "game" / "pool.json"
TEMPLATE = ROOT / "web" / "quick.template.html"
QUIZ_URL = "https://getattestory.com/quiz/"
REDIRECT = f"""<!DOCTYPE html>
<html lang="en">
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'">
<meta name="robots" content="noindex">
<meta http-equiv="refresh" content="0; url={QUIZ_URL}">
<link rel="canonical" href="{QUIZ_URL}">
<title>Attestory · Would you catch it?</title>
<p>The quiz has moved to <a href="{QUIZ_URL}">getattestory.com/quiz</a>.</p>
</html>
"""
PREVIEW = ROOT / "web" / "quick-preview.png"
# A round: two at level 1, two at level 2, one at level 3.
ROUND = (1, 1, 2, 2, 3)
# Where link previews (Slack, LinkedIn) fetch the brand image from.
ORIGIN = "https://getattestory.com"


# The answers are in the page, but not readable at a glance: a player who
# hands the page to an AI shouldn't get them from its source. Each answer
# is decoded when the question is answered. This hides them from a quick
# read, not from someone set on finding them.
KEY = "attestory-race"


def _scramble(text: str) -> str:
    key = KEY.encode()
    data = bytes(b ^ key[i % len(key)] for i, b in enumerate(text.encode()))
    return base64.b64encode(data).decode()


# The start screen's sample question: the classic slip, amounts a row off.
SAMPLE = '=SUMIFS(B3:B6,A2:A5,"North")'


# What a rule found, in the words the page uses after "Attestory flagged it:".
RULES = {
    "ERR001": "its ranges don’t line up",
    "ERR002": "it counts some cells twice",
    "ERR006": "it shows an Excel error",
}


def eligible(pool: list[dict]) -> list[dict]:
    """Questions Attestory gets right: it flags E2 exactly when the answer is No."""
    return [q for q in pool if bool(q["attestory"]) == (q["answer"] == "no")]


def _shown(value) -> str:
    return f"{value:,}" if isinstance(value, (int, float)) else str(value)


def page(pool: list[dict]) -> str:
    questions = []
    for q in eligible(pool):
        secret = {"answer": q["answer"], "value": _shown(q["value"]), "why": q["why"], "attestory": q["attestory"]}
        questions.append({
            "id": q["id"], "level": q["level"], "complexity": q["complexity"], "pattern": q["pattern"], "question": q["question"],
            "formula": q["formula"], "total": q.get("total"), "secret": _scramble(json.dumps(secret, ensure_ascii=False)),
        })
    sheet = sales()
    logo = (ROOT / "desktop/ui/attestory.svg").read_text(encoding="utf-8")
    favicon = next(line for line in (ROOT / "web/index.template.html").read_text(encoding="utf-8").splitlines()
                   if line.startswith('<link rel="icon"'))
    data = {"sheet": sheet, "total": sum(v for r, v in sheet.items() if r[0] == "B" and isinstance(v, int)),
            "round": ROUND, "questions": questions, "rules": RULES, "sample": SAMPLE}
    return Template(TEMPLATE.read_text(encoding="utf-8")).substitute(
        logo=logo, favicon=favicon, key=KEY, size=len(ROUND), origin=ORIGIN,
        css=(ROOT / "web" / "game.css").read_text(encoding="utf-8"),
        highlight=(ROOT / "web" / "highlight.js").read_text(encoding="utf-8"),
        verdict=(ROOT / "web" / "verdict.js").read_text(encoding="utf-8"),
        game=json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=ROOT / "site" / "quiz" / "index.html")
    parser.add_argument("--redirect-from", type=Path, help="Also write a page here that sends visitors to the quiz.")
    args = parser.parse_args()
    pool = json.loads(POOL.read_text(encoding="utf-8"))["questions"]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(page(pool), encoding="utf-8")
    # The link preview, rendered by scripts/render_quick_preview.py.
    shutil.copyfile(PREVIEW, args.out.parent / "preview.png")
    if args.redirect_from:
        # The quiz used to be at /quick/: links shared before the move still arrive.
        args.redirect_from.parent.mkdir(parents=True, exist_ok=True)
        args.redirect_from.write_text(REDIRECT, encoding="utf-8")
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
