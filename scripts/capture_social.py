"""Generate the Attestory public Sales.xlsx social card.

Run after changing the public sample or branded checker treatment:

    python scripts/capture_social.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "web" / "social-preview.png"


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(name, size=size)


def wrap(text: str, width: int, typeface: ImageFont.FreeTypeFont) -> list[str]:
    words = text.split()
    lines: list[str] = []
    line = ""
    for word in words:
        candidate = f"{line} {word}".strip()
        if typeface.getlength(candidate) <= width:
            line = candidate
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def main() -> None:
    image = Image.new("RGB", (1200, 630), "#f7f7f4")
    draw = ImageDraw.Draw(image)

    draw.rounded_rectangle((32, 32, 80, 80), radius=8, fill="#ff7a1a")
    draw.rectangle((40, 40, 72, 72), outline="#111111", width=5)
    draw.line((40, 51, 72, 51), fill="#111111", width=5)
    draw.line((56, 40, 56, 72), fill="#111111", width=5)
    draw.line((40, 62, 72, 62), fill="#111111", width=5)
    draw.text((96, 34), "Attestory", font=font(38, bold=True), fill="#111111")

    title = "Can you spot why the North sales total is wrong?"
    y = 112
    for line in wrap(title, 1080, font(46, bold=True)):
        draw.text((56, y), line, font=font(46, bold=True), fill="#111111")
        y += 58

    sheet_left, sheet_top = 56, 220
    widths = [54, 220, 220, 430]
    headers = ["", "A Region", "B Amount", "Sales"]
    x = sheet_left
    for width, header in zip(widths, headers, strict=True):
        draw.rectangle((x, sheet_top, x + width, sheet_top + 48),
                       fill="#d8d8d4", outline="#c4c4bf", width=2)
        if header:
            draw.text((x + 10, sheet_top + 11), header,
                      font=font(18, bold=True), fill="#111111")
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
    y = sheet_top + 48
    for row_number, region, amount in rows:
        x = sheet_left
        for index, (width, value) in enumerate(zip(
            widths, [row_number, region, amount, ""], strict=True
        )):
            fill = "#ffffff"
            if index == 1:
                fill = "#f4f7fb"
            if index == 2:
                fill = "#fff7ef"
            draw.rectangle((x, y, x + width, y + 31),
                           fill=fill, outline="#c4c4bf", width=2)
            if value:
                draw.text((x + 10, y + 7), value,
                          font=font(16), fill="#111111")
            x += width
        y += 31

    region_x = sheet_left + widths[0]
    amount_x = region_x + widths[1]
    draw.rectangle((region_x - 4, sheet_top + 48,
                    region_x + widths[1] - 2, sheet_top + 48 + 31 * 8),
                   outline="#1e5aa8", width=5)
    draw.rectangle((amount_x - 4, sheet_top + 48,
                    amount_x + widths[2] - 2, sheet_top + 48 + 31 * 8),
                   outline="#ff7a1a", width=5)

    formula_x = region_x + widths[1] + widths[2] + 18
    formula_x = 982
    draw.rounded_rectangle((formula_x - 4, sheet_top + 48, 1144, 446),
                           radius=8, fill="#fff1ed", outline="#c4241a", width=3)
    draw.text((formula_x + 18, 286), "=SUMIFS(B3:B10,", font=font(15), fill="#111111")
    draw.text((formula_x + 18, 312), 'A2:A9,"North")', font=font(15), fill="#111111")
    draw.text((formula_x + 18, 354), "ERR001", font=font(18, bold=True), fill="#c4241a")
    draw.text((formula_x + 18, 384), "Sales!E2", font=font(16, bold=True), fill="#111111")

    draw.text((56, 584), "Open the public challenge. Inspect first. Reveal the answer second.",
              font=font(18, bold=True), fill="#5b5b57")
    image.save(OUT, optimize=True)
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
