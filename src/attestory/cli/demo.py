"""attestory demo: lint a sample workbook, lint it fixed, then compare an edit."""

from pathlib import Path

import typer
from rich.markup import escape as escape_markup
from rich.panel import Panel

from attestory.api import compare_workbooks, lint_workbook
from attestory.cli.common import EXIT_ERROR, console
from attestory.cli.compare import print_report
from attestory.cli.lint import print_lint_report
from attestory.samples import (
    SALES_TOTAL,
    SALES_TOTAL_FIXED,
    forecast_workbook,
    sales_workbook,
)

SALES = "Sales.xlsx"
SALES_FIXED = "Sales_fixed.xlsx"
SALES_REPORT = "Sales_report.html"
SALES_FIXED_REPORT = "Sales_fixed_report.html"
BEFORE = "Q4_Forecast_before.xlsx"
AFTER = "Q4_Forecast_after.xlsx"
REPORT = "Q4_Forecast_report.html"


def demo_command(
    directory: Path = typer.Option(
        Path("./attestory-demo"),
        "--dir",
        help="Empty folder to write the sample workbooks and reports to.",
    ),
):
    """Check a sample workbook, check it fixed, then compare a sample edit.

    The sample's total uses SUMIFS ranges that start a row apart, so the first
    check FAILs and the fixed workbook passes. The edit replaces a total's
    formula with the number it showed, so the comparison FAILs too.
    """
    target = directory.expanduser().resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        console.print(
            f"[red]{escape_markup(str(target))} isn't an empty folder. "
            "Choose a new or empty one with --dir.[/red]"
        )
        raise typer.Exit(EXIT_ERROR)
    target.mkdir(parents=True, exist_ok=True)
    # Paths as the user typed them: shorter, and still valid from here.
    shown = {name: directory / name for name in (
        SALES, SALES_FIXED, SALES_REPORT, SALES_FIXED_REPORT, BEFORE, AFTER, REPORT,
    )}

    # 1. One workbook on its own: a total whose ranges don't line up.
    (target / SALES).write_bytes(sales_workbook())
    _step(1, f"Check a workbook on its own: attestory lint {shown[SALES]}")
    report = lint_workbook(target / SALES, html_report=target / SALES_REPORT)
    print_lint_report({**report, "file": str(shown[SALES]), "html_report": str(shown[SALES_REPORT])})

    # 2. The same workbook, fixed.
    (target / SALES_FIXED).write_bytes(sales_workbook(fixed=True))
    _step(
        2,
        f"Fix the total ({SALES_TOTAL} becomes {SALES_TOTAL_FIXED}) and check again: "
        f"attestory lint {shown[SALES_FIXED]}",
    )
    report = lint_workbook(target / SALES_FIXED, html_report=target / SALES_FIXED_REPORT)
    print_lint_report({
        **report, "file": str(shown[SALES_FIXED]), "html_report": str(shown[SALES_FIXED_REPORT]),
    })

    # 3. An edit: a formula replaced by the number it showed.
    (target / BEFORE).write_bytes(forecast_workbook())
    (target / AFTER).write_bytes(forecast_workbook(typed_total=True))
    _step(3, f"Compare a workbook before and after an edit: attestory compare {shown[BEFORE]} {shown[AFTER]}")
    report = compare_workbooks(target / BEFORE, target / AFTER, html_report=target / REPORT)
    print_report(report, shown[BEFORE], shown[AFTER])
    console.print(f"  Report: {escape_markup(str(shown[REPORT]))}", soft_wrap=True)

    console.print()
    console.print(
        Panel.fit(
            "Expected: the first check [bold red]FAIL[/bold red]s (ERR001: the SUMIFS ranges "
            "start a row apart), the fixed workbook [bold green]PASS[/bold green]es, and the "
            "edit [bold red]FAIL[/bold red]s (a formula replaced by the number it showed).\n"
            "Next: attestory lint on a workbook of your own.",
            title="Attestory demo",
        )
    )


def _step(number: int, text: str) -> None:
    console.print()
    console.print(f"[bold]{number}. {escape_markup(text)}[/bold]", soft_wrap=True)
