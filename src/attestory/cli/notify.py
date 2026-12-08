"""attestory notify: check an edit, and tell the desktop app about it."""

from pathlib import Path

import typer
from rich.markup import escape as escape_markup

from attestory.api import FORMAT_VERSION, compare_workbooks, lint_workbook
from attestory.cli.common import (
    EXIT_ERROR,
    EXIT_FAIL,
    EXIT_INCOMPLETE,
    EXIT_PASS,
    READ_ERRORS,
    console,
    print_json,
)
from attestory.cli.compare import print_report
from attestory.cli.lint import print_lint_report
from attestory.notify import app_running, build_request, write_request

EXIT_CODES = {"PASS": EXIT_PASS, "FAIL": EXIT_FAIL, "INCOMPLETE": EXIT_INCOMPLETE}


def notify_command(
    after: Path = typer.Argument(..., help="The workbook after the edit (.xlsx or .xlsm)."),
    before: Path | None = typer.Option(
        None, "--before", help="A copy of the workbook from before the edit, to compare with."
    ),
    change_list: Path | None = typer.Option(
        None,
        "--change-list",
        help="A change list in YAML (docs/CHANGE_LIST.md) to check the edit against. Needs --before.",
    ),
    source: str = typer.Option(
        "agent", "--source", help='Who made the edit, shown by the app: "claude", "script"...'
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Print the report as JSON (docs/JSON.md), with sent_to_app."
    ),
):
    """Check an edit, and tell the Attestory desktop app about it if it's running.

    With --before, checks like `attestory compare BEFORE AFTER`; without, like
    `attestory lint AFTER` with the default rules (settings files aren't
    read, as in the app). The result is printed either way. When the desktop
    app is running, a request is also written into its inbox folder, and the
    app shows the edit with its report; nothing goes over a network.

    Exits like compare (or lint without --before): 0 PASS, 1 FAIL, 3
    INCOMPLETE, 2 when the files or options can't be read. Nothing is sent
    when the check couldn't run.
    """
    try:
        if change_list is not None and before is None:
            raise ValueError("--change-list needs --before: it's checked by comparing the two versions.")
        if before is not None:
            report = compare_workbooks(before, after, change_list=change_list)
        else:
            report = lint_workbook(after)
        request = build_request(after, before, change_list, source)
    except READ_ERRORS as error:
        message = str(error)
        if json_output:
            failed = {"format_version": FORMAT_VERSION, "after": str(after), "error": message}
            if before is not None:
                failed["before"] = str(before)
            print_json(failed)
        else:
            console.print(f"[bold red]{escape_markup(message)}[/bold red]")
        raise typer.Exit(EXIT_ERROR) from error

    sent = False
    if app_running():
        try:
            write_request(request)
            sent = True
        except OSError as error:
            if not json_output:
                console.print(f"[yellow]Couldn't write to the Attestory app's inbox: {escape_markup(str(error))}[/yellow]")
    if json_output:
        print_json({**report, "sent_to_app": sent})
    else:
        if before is not None:
            print_report(report, before, after)
        else:
            print_lint_report(report)
        if sent:
            console.print("Sent to the Attestory app.")
        else:
            console.print("[dim]The Attestory app isn't running: nothing sent.[/dim]")
    raise typer.Exit(EXIT_CODES.get(report["outcome"], EXIT_ERROR))
