"""Time synthetic desktop saves. Run from the repository with Python and Node 22."""

import argparse
import math
import platform
import re
import statistics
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


def native_release(runs: int) -> None:
    """Measure the native scanner independently of compilation and UI work."""
    samples: dict[str, list[float]] = {}
    units = {"s": 1000, "ms": 1, "µs": 0.001, "ns": 0.000001}
    labels = ("first scan of 500 files: ", "summary: ", "First scan ", "repeat ")
    print(f"Native release | {platform.system()} {platform.machine()} | {runs} runs", flush=True)
    for _ in range(runs):
        result = subprocess.run(
            ["cargo", "test", "--locked", "--release", "--lib", "--",
             "--include-ignored", "--test-threads=1", "--nocapture",
             "the_first_look_at_500_files", "large_workbook_benchmark"],
            cwd=ROOT / "desktop/src-tauri", capture_output=True, text=True, encoding="utf-8", check=False,
        )
        if result.returncode:
            raise SystemExit(result.stdout + result.stderr)
        for label in labels:
            match = re.search(re.escape(label) + r"([0-9.]+)(ms|s|µs|ns)\b", result.stderr)
            if not match:
                raise SystemExit(f"Missing measurement {label!r} in native benchmark output")
            samples.setdefault(label, []).append(float(match[1]) * units[match[2]])
    print("| Operation | Median ms | p95 ms | Max ms |")
    print("|---|---:|---:|---:|")
    names = ("500 files", "Folder summary", "500,000 cells", "500,000 cells repeated")
    for name, label in zip(names, labels):
        values = sorted(samples[label])
        p95 = values[math.ceil(0.95 * runs) - 1]
        print(f"| {name} | {statistics.median(values):.1f} | {p95:.1f} | {values[-1]:.1f} |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[100, 1000, 5000])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--native-release", action="store_true", help="Run only optimized Rust scanner benchmarks")
    args = parser.parse_args()
    if args.runs < 1 or min(args.sizes) < 4:
        parser.error("Use at least four formulas and one run")
    subprocess.run(["node", "desktop/scripts/sync-core.mjs"], cwd=ROOT, check=True)
    if args.native_release:
        native_release(args.runs)
        return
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
