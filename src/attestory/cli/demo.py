"""attestory demo: a sample edit, compared, in one command."""

from pathlib import Path

import openpyxl
import typer
from rich.markup import escape as escape_markup
from rich.panel import Panel

from attestory.api import compare_report
from attestory.cli.common import EXIT_ERROR, console
from attestory.cli.compare import print_report
from attestory.core.receipt import receipt_page

BEFORE = "Q4_Forecast_before.xlsx"
AFTER = "Q4_Forecast_after.xlsx"
REPORT = "Q4_Forecast_report.html"


def write_forecast(path: Path, *, typed_total: bool) -> None:
    """A small forecast whose total is =SUM(B2:B3), or the number it shows."""
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["A1"] = "Segment"
    sheet["B1"] = "Revenue"
    sheet["A2"] = "Enterprise"
    sheet["B2"] = 250000
    sheet["A3"] = "Mid-Market"
    sheet["B3"] = 162000
    sheet["A4"] = "Total"
    sheet["B4"] = 412000 if typed_total else "=SUM(B2:B3)"
    workbook.save(path)


def demo_command(
    directory: Path = typer.Option(
        Path("./attestory-demo"),
        "--dir",
        help="Empty folder to write the sample workbooks and report to.",
    ),
):
    """Write a sample workbook before and after an AI-style edit, and compare them.

    The edit replaces the total's formula with the number it showed, so the
    expected result is FAIL.
    """
    target = directory.expanduser().resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        console.print(
            f"[red]{escape_markup(str(target))} isn't an empty folder. "
            "Choose a new or empty one with --dir.[/red]"
        )
        raise typer.Exit(EXIT_ERROR)
    target.mkdir(parents=True, exist_ok=True)
    before, after = target / BEFORE, target / AFTER
    write_forecast(before, typed_total=False)
    write_forecast(after, typed_total=True)

    report, candidate = compare_report(before, after)
    (target / REPORT).write_text(
        receipt_page(report, {
            "name": AFTER,
            "path": str(after),
            "compared_with": BEFORE,
            "formulas": sum(1 for cell in candidate.cells.values() if cell.formula),
        }),
        encoding="utf-8",
    )
    # Paths as the user typed them: shorter, and still valid from here.
    shown = {name: escape_markup(str(directory / name)) for name in (BEFORE, AFTER, REPORT)}
    print_report(report, directory / BEFORE, directory / AFTER)
    console.print(
        Panel.fit(
            "Expected result: [bold red]FAIL[/bold red]. The edit replaced the formula "
            "in Revenue!B4 (=SUM(B2:B3)) with the number it showed, 412000.",
            title="Attestory demo",
        )
    )
    # Paths aren't wrapped, so they can be copied whole.
    console.print(f"Open the report: [bold]{shown[REPORT]}[/bold]", soft_wrap=True)
    console.print(
        f"Run it yourself: attestory compare {shown[BEFORE]} {shown[AFTER]}", soft_wrap=True
    )
