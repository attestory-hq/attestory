"""attestory compare: check an edit by comparing a workbook before and after it."""

from datetime import UTC, datetime
from pathlib import Path

import typer
from rich.markup import escape as escape_markup
from rich.padding import Padding

from attestory.api import FORMAT_VERSION, compare_output, compare_report
from attestory.cli.common import (
    EXIT_ERROR,
    EXIT_FAIL,
    EXIT_INCOMPLETE,
    EXIT_PASS,
    OUTCOME_COLOURS,
    READ_ERRORS,
    SEVERITY_COLOURS,
    console,
    print_json,
)
from attestory.core.audit import AuditReport
from attestory.core.receipt import receipt_page

EXIT_CODES = {"PASS": EXIT_PASS, "FAIL": EXIT_FAIL, "INCOMPLETE": EXIT_INCOMPLETE}


def compare_command(
    before: Path = typer.Argument(..., help="The workbook before the edit (.xlsx or .xlsm)."),
    after: Path = typer.Argument(..., help="The workbook after the edit (.xlsx or .xlsm)."),
    json_output: bool = typer.Option(
        False, "--json", help="Print the report as JSON (docs/JSON.md)."
    ),
    html_report: Path | None = typer.Option(
        None, "--html-report", help="Also write the report as a standalone HTML page."
    ),
    rules: Path | None = typer.Option(
        None,
        "--rules",
        help="A rules file in YAML: cells that must stay formulas (must_be_formula) "
        "and limits on values (assertions).",
    ),
    change_list: Path | None = typer.Option(
        None,
        "--change-list",
        help="A change list in YAML (docs/CHANGE_LIST.md) to check the edit against, "
        "instead of the workbook's own change list sheet.",
    ),
):
    """Compare a workbook before and after an edit, and check what changed.

    Fails when a formula was replaced by a typed value or deleted, a number
    became text, a formula's inputs changed, the edit added Excel errors, or a
    rule is broken. Stores nothing: the only file written is --html-report.

    Exits 0 on PASS, 1 on FAIL, 3 on INCOMPLETE (a required check couldn't
    run) and 2 when the files or options can't be read.
    """
    try:
        report, candidate = compare_report(
            before, after, rules=rules, change_list=change_list
        )
    except READ_ERRORS as error:
        message = str(error)
        if json_output:
            print_json({
                "format_version": FORMAT_VERSION,
                "before": str(before),
                "after": str(after),
                "error": message,
            })
        else:
            console.print(f"[bold red]{escape_markup(message)}[/bold red]")
        raise typer.Exit(EXIT_ERROR) from error

    output = compare_output(report, before, after)
    if html_report is not None:
        try:
            html_report.parent.mkdir(parents=True, exist_ok=True)
            html_report.write_text(
                receipt_page(report, {
                    "name": after.name,
                    "path": str(after.resolve()),
                    "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "compared_with": before.name,
                    "formulas": sum(1 for cell in candidate.cells.values() if cell.formula),
                }),
                encoding="utf-8",
            )
        except OSError as error:
            message = f"{html_report}: couldn't write the HTML report: {error}"
            if json_output:
                print_json({**output, "error": message})
            else:
                console.print(f"[bold red]{escape_markup(message)}[/bold red]")
            raise typer.Exit(EXIT_ERROR) from error
        output["html_report"] = str(html_report)

    if json_output:
        print_json(output)
    else:
        print_report(report, before, after)
        if html_report is not None:
            console.print(f"  Report: {escape_markup(str(html_report))}", soft_wrap=True)
    raise typer.Exit(EXIT_CODES.get(report.outcome, EXIT_ERROR))


def print_report(report: AuditReport, before: Path, after: Path) -> None:
    """The outcome, then each finding that fails the check or needs a look.

    Findings for information only, such as ordinary value changes, are counted
    rather than listed; --json and --html-report list them all.
    """
    colour = OUTCOME_COLOURS.get(report.outcome, "red")
    # Paths aren't wrapped, so they can be copied whole.
    console.print(
        f"[bold {colour}]{report.outcome}[/bold {colour}] {escape_markup(str(after))} "
        f"(compared with {escape_markup(str(before))}): {escape_markup(report.headline)}",
        soft_wrap=True,
    )
    if report.edit_summary:
        console.print(f"  [dim]{escape_markup(report.edit_summary)}[/dim]")
    if report.calculated_results:
        count = len(report.calculated_results)
        console.print(
            f"  [dim]Calculated: {count} formula {'result' if count == 1 else 'results'} "
            "not saved in the file (simple formulas).[/dim]"
        )
    groups = {group.id: group for group in report.groups}
    shown_groups = set()
    other = 0
    for finding in report.findings:
        if finding.severity not in SEVERITY_COLOURS:
            other += 1
            continue
        group = groups.get(finding.group) if finding.group else None
        if group is not None:
            if group.id in shown_groups:
                continue
            shown_groups.add(group.id)
            item = group
        else:
            item = finding
        mark = SEVERITY_COLOURS[finding.severity]
        console.print(
            f"  [{mark}]{escape_markup(item.location)}[/{mark}]  "
            f"[bold]{escape_markup(item.title)}[/bold]"
        )
        console.print(Padding(escape_markup(item.explanation), (0, 0, 0, 6)), highlight=False)
        console.print(
            Padding(f"[dim]What to do: {escape_markup(item.next_step)}[/dim]", (0, 0, 0, 6))
        )
    if other:
        console.print(
            f"  [dim]{other} other {'change' if other == 1 else 'changes'} for information; "
            "--json and --html-report list them.[/dim]"
        )
