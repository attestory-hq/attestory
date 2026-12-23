"""Time synthetic desktop saves. Run from the repository with Python and Node 22."""

import argparse
import subprocess
import tempfile
from pathlib import Path

import xlsxwriter

ROOT = Path(__file__).resolve().parents[1]


def generate(folder: Path, size: int, case: str) -> None:
    with xlsxwriter.Workbook(folder / f"{case}.xlsx") as book:
        inputs = book.add_worksheet("Inputs")
        inputs.write("A1", "Updated" if case == "strings" else "Units")
        inputs.write("B1", 4 if case == "input" else 3)
        for sheet in range(4):
            page = book.add_worksheet(f"Group{sheet}")
            for row in range(sheet, size, 4):
                i = row // 4
                if case == "insert" and sheet == 0:
                    i += 1
                quantity = row + 1 + int(case == "bulk" and row % 2 == 0)
                page.write_number(i, 0, quantity)
                price = 4 if case == "input" else 3
                if case == "overwrite" and row == 0:
                    page.write_number(i, 1, quantity * price)
                else:
                    page.write_formula(i, 1, f"=A{i + 1}*Inputs!$B$1", None, quantity * price)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[100, 1000, 5000])
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    if args.runs < 1 or min(args.sizes) < 4:
        parser.error("Use at least four formulas and one run")
    subprocess.run(["node", "desktop/scripts/sync-core.mjs"], cwd=ROOT, check=True)
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        for size in args.sizes:
            for case in ("base", "overwrite", "input", "bulk", "insert", "strings"):
                generate(folder, size, case)
            subprocess.run(
                ["node", "desktop/scripts/benchmark-saves.mjs", directory, str(size), str(args.runs)],
                cwd=ROOT, check=True,
            )


if __name__ == "__main__":
    main()
