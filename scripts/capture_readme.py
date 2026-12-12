"""Regenerate the README capture of the public Sales.xlsx checker.

Run after changing the Sales sample or browser checker:

    python scripts/capture_readme.py

The output is docs/assets/sales-checker.png. Pillow is needed for this
maintenance-only script, but the built checker and documentation run normally
without it.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "assets" / "sales-checker.png"


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(name, size=size)


def main() -> None:
    image = Image.new("RGB", (1200, 600), "#ffffff")
    draw = ImageDraw.Draw(image)

    draw.rounded_rectangle((0, 0, 1200, 92), radius=0, fill="#c6ef36")
    draw.rounded_rectangle((32, 22, 80, 70), radius=8, fill="#ff7a1a")
    draw.rectangle((40, 30, 72, 62), outline="#111111", width=5)
    draw.line((40, 41, 72, 41), fill="#111111", width=5)
    draw.line((56, 30, 56, 62), fill="#111111", width=5)
    draw.line((40, 51, 72, 51), fill="#111111", width=5)
    draw.text((96, 24), "Attestory", font=font(38, bold=True), fill="#111111")
    draw.text((1050, 36), "FAIL", font=font(24, bold=True), fill="#c4241a")

    draw.text((40, 116), "Sales.xlsx", font=font(28, bold=True), fill="#111111")
    draw.text((220, 122), "North total", font=font(20), fill="#5b5b57")

    left, top = 40, 170
    widths = [58, 250, 250, 360]
    headers = ["", "A Region", "B Amount", "Sales!E2"]
    y = top
    x = left
    for width, header in zip(widths, headers, strict=True):
        draw.rectangle((x, y, x + width, y + 46), fill="#d8d8d4", outline="#c4c4bf", width=2)
        if header:
            draw.text((x + 12, y + 10), header, font=font(18, bold=True), fill="#111111")
        x += width

    rows = [
        ("2", "North", "1,200"),
        ("3", "South", "900"),
        ("4", "North", "1,500"),
        ("5", "East", "700"),
        ("6", "South", "1,100"),
        ("7", "North", "1,300"),
        ("8", "East", "800"),
        ("9", "North", "1,600"),
        ("10", "", ""),
    ]
    y = top + 46
    for row_number, region, amount in rows:
        x = left
        cells = [row_number, region, amount, ""]
        for index, (width, value) in enumerate(zip(widths, cells, strict=True)):
            fill = "#fff7ef" if index == 2 else "#ffffff"
            if index == 1:
                fill = "#f4f7fb"
            draw.rectangle((x, y, x + width, y + 34), fill=fill, outline="#c4c4bf", width=2)
            if value:
                draw.text((x + 12, y + 7), value, font=font(16), fill="#111111")
            x += width
        y += 34

    region_x = left + widths[0]
    amount_x = region_x + widths[1]
    draw.rectangle((amount_x - 4, top + 46, amount_x + widths[2] - 2, top + 46 + 34 * 8),
                   outline="#ff7a1a", width=5)
    draw.rectangle((region_x - 4, top + 46, region_x + widths[1] - 2, top + 46 + 34 * 8),
                   outline="#1e5aa8", width=5)

    finding_x = 790
    draw.rounded_rectangle((finding_x, 170, 1160, 476), radius=8,
                           fill="#fff1ed", outline="#c4241a", width=3)
    draw.text((816, 194), "ERR001 · Sales!E2", font=font(20, bold=True), fill="#111111")
    draw.text((816, 236), '=SUMIFS(B3:B10,', font=font(18), fill="#111111")
    draw.text((816, 264), 'A2:A9,"North")', font=font(18), fill="#111111")
    draw.text((816, 306), "Ranges start one row apart.", font=font(18, bold=True), fill="#111111")
    draw.text((816, 342), "North", font=font(17, bold=True), fill="#1e5aa8")
    draw.text((816, 368), "is matched with the sale", font=font(17), fill="#111111")
    draw.text((816, 394), "one row above it.", font=font(17), fill="#111111")
    draw.text((816, 432), "Saved total: 2,400", font=font(18, bold=True), fill="#c4241a")

    draw.text((40, 548),
              "A2:A9 is fixed  |  B3:B10 is offset  |  B10 is empty",
              font=font(17, bold=True), fill="#111111")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    image.save(OUT, optimize=True)
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
