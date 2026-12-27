"""attestory lint: check workbooks on their own."""

from pathlib import Path

import typer
from rich.markup import escape as escape_markup
from rich.padding import Padding

from attestory.api import DEFAULT_TIME_LIMIT, FORMAT_VERSION, lint_workbook
from attestory.cli.common import (
    EXIT_ERROR,
    EXIT_FAIL,
    EXIT_INCOMPLETE,
    READ_ERRORS,
    console,
    print_json,
    severity_counts,
    severity_tag,
)
from attestory.cli.settings import SettingsError, find_settings, split_codes
from attestory.core.lint import FAIL_ON, UnknownRuleError, selected_rules
from attestory.core.receipt import no_formulas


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
    time_limit: float = typer.Option(
        DEFAULT_TIME_LIMIT,
        "--time-limit",
        min=0,
        help="Seconds each rule may take; a rule that runs longer is reported incomplete.",
    ),
    no_time_limit: bool = typer.Option(
        False, "--no-time-limit", help="Let every rule run to the end, however long it takes."
    ),
    fail_on: str | None = typer.Option(
        None,
        "--fail-on",
        help="The lowest level that fails a workbook: error (the default), warning or advisory.",
    ),
):
    """Check workbooks on their own for formula mistakes (no original needed).

    Reads saved results without recalculating. For unattended recalculation,
    save a copy with LibreOffice Calc first. Calc can differ from Excel.

    Rules: ERR001 ranges that don't line up, ERR002 subtotals counted twice,
    ERR003 typed numbers in formulas (off by default), ERR004 #SPILL!, ERR005
    approximate lookups on unsorted data, ERR006 Excel errors, ERR007 circular
    references, ERR008 formulas referring to deleted cells behind a result (off by
    default, experimental), ERR009 dates typed as text in formulas, STR001 formulas that break their row's pattern, STR002 numbers
    stored as text, STR003 totals that leave out the numbers right above them and
    STR004 a number typed into many formulas (all three off by default,
    experimental), PERF001 volatile functions
    and PERF002 whole columns in array calculations (both off by default), REF001 sheet names typed in
    INDIRECT, CALC001 formulas without saved results, COMP001 functions older
    Excel doesn't have (off by default). Exits 1 when a workbook fails (an
    error, or a finding at the --fail-on level or above), 3 when a rule that
    counts stopped at the time limit and nothing failed.
    """
    try:
        settings_file, settings = find_settings(Path.cwd())
        chosen_select = split_codes(select) if select is not None else settings["select"]
        chosen_ignore = split_codes(ignore) if ignore is not None else settings["ignore"]
        selected_rules(chosen_select, chosen_ignore)
        chosen_fail_on = fail_on or settings.get("fail_on") or "error"
        if chosen_fail_on not in FAIL_ON:
            raise SettingsError(f"--fail-on must be error, warning or advisory, not {chosen_fail_on!r}.")
    except (SettingsError, UnknownRuleError) as error:
        console.print(f"[bold red]{escape_markup(str(error))}[/bold red]")
        raise typer.Exit(EXIT_ERROR) from error
    if html_report is not None and len(files) > 1:
        html_report.mkdir(parents=True, exist_ok=True)

    results = []
    failed = unreadable = incomplete = False
    for path in files:
        target = None
        if html_report is not None:
            target = html_report / f"{path.stem}_lint.html" if len(files) > 1 else html_report
        try:
            # The same function as attestory.lint_workbook, so the two can't differ.
            entry = lint_workbook(
                path, select=chosen_select, ignore=chosen_ignore, html_report=target,
                time_limit=None if no_time_limit else time_limit, fail_on=chosen_fail_on,
            )
        except READ_ERRORS as error:
            unreadable = True
            results.append({"file": str(path), "error": str(error)})
            if not json_output:
                console.print(
                    f"[bold red]{escape_markup(str(path))}: couldn't check the workbook: "
                    f"{escape_markup(str(error))}[/bold red]"
                )
            continue
        del entry["format_version"]  # printed once, at the top
        failed = failed or entry["outcome"] == "FAIL"
        incomplete = incomplete or entry["outcome"] == "INCOMPLETE"
        results.append(entry)
        if not json_output:
            print_lint_report(entry)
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
    if incomplete:
        raise typer.Exit(EXIT_INCOMPLETE)


def print_lint_report(entry: dict) -> None:
    """One workbook's outcome, then every finding."""
    colour = {"FAIL": "red", "INCOMPLETE": "yellow"}.get(entry["outcome"], "green")
    label = "No formulas to check" if no_formulas(entry) else entry["outcome"]
    detail = "" if no_formulas(entry) else ": " + escape_markup(entry["headline"])
    # Paths aren't wrapped, so they can be copied whole.
    console.print(
        f"[bold {colour}]{label}[/bold {colour}] {escape_markup(entry['file'])}{detail}",
        soft_wrap=True,
    )
    counts = severity_counts(entry["findings"])
    if counts:
        console.print(f"  {counts}")
    for finding in entry["findings"]:
        console.print(
            f"  {severity_tag(finding['severity'])} {finding.get('code', '')} "
            f"{escape_markup(finding['location'])}  [bold]{escape_markup(finding['title'])}[/bold]"
        )
        console.print(
            Padding(escape_markup(finding["explanation"]), (0, 0, 0, 6)), highlight=False
        )
        console.print(
            Padding(f"[dim]What to do: {escape_markup(finding['next_step'])}[/dim]", (0, 0, 0, 6))
        )
    coverage = entry.get("coverage")
    if coverage:
        rules = len(coverage["rules_run"]) + len(coverage["rules_stopped"])
        line = (
            f"Checked: {coverage['sheets']} sheet{'s' if coverage['sheets'] != 1 else ''}, "
            f"{coverage['formulas']:,} formula{'s' if coverage['formulas'] != 1 else ''}, "
            f"{rules} rule{'s' if rules != 1 else ''}."
        )
        if coverage["formulas_without_saved_result"]:
            n = coverage["formulas_without_saved_result"]
            line += f" {n:,} formula{'s have' if n != 1 else ' has'} no saved result."
        if coverage["formulas"]:
            line += " Lint reads saved results without recalculating."
        if coverage["rules_stopped"]:
            line += f" Stopped at the time limit: {', '.join(coverage['rules_stopped'])}."
        console.print(f"  [dim]{line}[/dim]")
    if "html_report" in entry:
        console.print(f"  Report: {escape_markup(entry['html_report'])}", soft_wrap=True)
