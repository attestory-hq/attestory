"""attestory lint: check workbooks on their own."""

from datetime import UTC, datetime
from pathlib import Path

import typer
from rich.markup import escape as escape_markup
from rich.padding import Padding

from attestory.api import FORMAT_VERSION
from attestory.cli.common import (
    EXIT_ERROR,
    EXIT_FAIL,
    READ_ERRORS,
    SEVERITY_COLOURS,
    console,
    print_json,
)
from attestory.cli.settings import SettingsError, find_settings, split_codes
from attestory.core import read_workbook
from attestory.core.lint import UnknownRuleError, lint, selected_rules
from attestory.core.receipt import receipt_page


def lint_command(
    files: list[Path] = typer.Argument(..., help="Workbooks (.xlsx or .xlsm) to check."),
    json_output: bool = typer.Option(
        False, "--json", help="Output the reports as machine-readable JSON."
    ),
    select: str | None = typer.Option(
        None,
        "--select",
        help="Rules to run: codes or prefixes, comma-separated (ERR001,STR or ALL).",
    ),
    ignore: str | None = typer.Option(
        None, "--ignore", help="Rules to skip: codes or prefixes, comma-separated."
    ),
    html_report: Path | None = typer.Option(
        None,
        "--html-report",
        help="Write an HTML report: to this file for one workbook, into this folder for several.",
    ),
):
    """Check workbooks on their own for formula mistakes (no original needed).

    Rules: ERR001 ranges that don't line up, ERR002 subtotals counted twice,
    ERR003 typed numbers in formulas (off by default), ERR004 #SPILL!, ERR005
    approximate lookups on unsorted data, ERR006 Excel errors, ERR007 circular
    references, STR001 formulas that break their row's pattern, STR002 numbers
    stored as text, PERF001 volatile functions and PERF002 whole columns in
    array calculations (both off by default), REF001 sheet names typed in
    INDIRECT, CALC001 formulas without saved results, COMP001 functions older
    Excel doesn't have (off by default). Exits 1 when a workbook fails.
    """
    try:
        settings_file, settings = find_settings(Path.cwd())
        chosen_select = split_codes(select) if select is not None else settings["select"]
        chosen_ignore = split_codes(ignore) if ignore is not None else settings["ignore"]
        selected_rules(chosen_select, chosen_ignore)
    except (SettingsError, UnknownRuleError) as error:
        console.print(f"[bold red]{escape_markup(str(error))}[/bold red]")
        raise typer.Exit(EXIT_ERROR) from error
    if html_report is not None and len(files) > 1:
        html_report.mkdir(parents=True, exist_ok=True)

    results = []
    failed = unreadable = False
    for path in files:
        try:
            snapshot = read_workbook(path)
            report = lint(snapshot, chosen_select, chosen_ignore)
            formulas = sum(1 for cell in snapshot.cells.values() if cell.formula)
        except READ_ERRORS as error:
            unreadable = True
            results.append({"file": str(path), "error": str(error)})
            if not json_output:
                console.print(
                    f"[bold red]{escape_markup(str(path))}: couldn't read the workbook: "
                    f"{escape_markup(str(error))}[/bold red]"
                )
            continue
        failed = failed or report.outcome == "FAIL"
        entry = {"file": str(path), **report.to_dict()}
        if html_report is not None:
            target = html_report / f"{path.stem}_lint.html" if len(files) > 1 else html_report
            # The one report (attestory.core.receipt), as compare and the browser make.
            target.write_text(
                receipt_page(report, {
                    "name": path.name,
                    "path": str(path.resolve()),
                    "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "compared_with": "nothing (checked on its own)",
                    "formulas": formulas,
                }),
                encoding="utf-8",
            )
            entry["html_report"] = str(target)
        results.append(entry)
        if json_output:
            continue
        colour = "red" if report.outcome == "FAIL" else "green"
        console.print(
            f"[bold {colour}]{report.outcome}[/bold {colour}] {escape_markup(str(path))}: "
            f"{escape_markup(report.headline)}"
        )
        for finding in report.findings:
            mark = SEVERITY_COLOURS.get(finding.severity, "dim")
            console.print(
                f"  [{mark}]{finding.code}[/{mark}] {escape_markup(finding.location)}  "
                f"[bold]{escape_markup(finding.title)}[/bold]"
            )
            console.print(
                Padding(escape_markup(finding.explanation), (0, 0, 0, 6)), highlight=False
            )
            console.print(
                Padding(f"[dim]What to do: {escape_markup(finding.next_step)}[/dim]", (0, 0, 0, 6))
            )
        if "html_report" in entry:
            console.print(f"  Report: {escape_markup(entry['html_report'])}", soft_wrap=True)
    if json_output:
        print_json({
            "format_version": FORMAT_VERSION,
            "settings": str(settings_file) if settings_file else None,
            "results": results,
        })
    if unreadable:
        raise typer.Exit(EXIT_ERROR)
    if failed:
        raise typer.Exit(EXIT_FAIL)
