"""Render the game's link preview, web/quick-preview.png, with Chrome.

    python scripts/render_quick_preview.py

Slack, LinkedIn and the like show this image under a shared link to the
game. It is drawn from the game's own parts (web/game.css, the wordmark,
the sample question with its ranges outlined by web/highlight.js) at
1200 x 630, the size those apps expect, and checked in: the site build
has no Chrome, and scripts/build_quick.py only copies it.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from game.generate import sales
from scripts.build_quick import ROUND, SAMPLE

OUT = ROOT / "web" / "quick-preview.png"
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
WIDTH, HEIGHT = 1200, 630


def html() -> str:
    css = (ROOT / "web" / "game.css").read_text(encoding="utf-8")
    logo = (ROOT / "desktop" / "ui" / "attestory.svg").read_text(encoding="utf-8")
    highlight = (ROOT / "web" / "highlight.js").read_text(encoding="utf-8")
    sheet = json.dumps({**sales(), "E2": "?"})
    rows = []
    for row in range(1, 7):
        cells = "".join(f'<td data-ref="{col}{row}"></td>' for col in "ABCDE")
        rows.append(f"<tr><th>{row}</th>{cells}</tr>")
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{css}
html,body{{margin:0;width:{WIDTH}px;height:{HEIGHT}px;overflow:hidden;background:var(--lime)!important;color:var(--ink)!important}}
.canvas{{box-sizing:border-box;width:{WIDTH}px;height:{HEIGHT}px;padding:46px 56px;display:grid;
  grid-template-columns:1fr 520px;grid-template-rows:auto 1fr auto;column-gap:52px}}
.brand svg{{width:230px}}
.text{{grid-row:2;align-self:center}}
.text h1{{font-size:84px;line-height:.92;margin:0}}
.text p{{font-size:27px;line-height:1.3;margin:24px 0 0;max-width:25ch}}
.eyebrow{{font-size:16px;margin-bottom:22px}}
.card{{grid-column:2;grid-row:1/4;align-self:center}}
.demo{{box-shadow:10px 10px 0 #111}}
.grid{{font-size:16px}}.grid td{{padding:6px 12px;height:38px}}
.formula{{font-size:19px}}
.ask{{padding:16px 18px;border-top:1px solid var(--line);font:bold 24px/1.2 Arial,sans-serif;letter-spacing:-.03em}}
.url{{grid-row:3;font:bold 18px ui-monospace,monospace;letter-spacing:.02em}}
td.sel{{outline:2px solid var(--ink);outline-offset:-2px;font-weight:bold;text-align:right}}
td.n{{text-align:right}}
</style></head><body><div class="canvas">
<div class="brand">{logo}</div>
<div class="text"><div class="eyebrow">{len(ROUND)} Excel formulas · 60 seconds</div>
<h1>Do you need Attestory?</h1>
<p>Get all {len(ROUND)} right and you’re an Excel master. Can you beat it?</p></div>
<div class="url">getattestory.com/quick</div>
<div class="card"><div class="demo">
<div class="bar"><span>Sales.xlsx</span><span>Right or wrong?</span></div>
<div class="formula"><b class="ref">E2</b><code id="f"></code></div>
<table class="grid"><thead><tr><th></th><th>A</th><th>B</th><th>C</th><th>D</th><th>E</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table>
<div class="ask">Does E2 return North’s sale?</div>
</div></div></div>
<script>{highlight}
const sheet = {sheet};
for (const td of document.querySelectorAll("td[data-ref]")) {{
  const v = sheet[td.dataset.ref];
  td.textContent = v === undefined ? "" : typeof v === "number" ? v.toLocaleString("en-US") : v;
  if (typeof v === "number") td.className = "n";
  if (td.dataset.ref === "E2") td.className = "sel";
}}
highlighter(ref => document.querySelector('td[data-ref="' + ref + '"]'), document.getElementById("f"))
  .show({json.dumps(SAMPLE)});
</script></body></html>"""


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="attestory-preview-") as folder:
        page = Path(folder) / "preview.html"
        page.write_text(html(), encoding="utf-8")
        subprocess.run(
            [str(CHROME), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
             "--blink-settings=preferredColorScheme=1", f"--window-size={WIDTH},{HEIGHT}",
             f"--screenshot={OUT}", page.as_uri()],
            check=True, capture_output=True, timeout=120,
        )
    print(f"Wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
