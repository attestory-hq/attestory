"""What the commands share: the console, read errors and JSON output."""

import json
import zipfile

import typer
from openpyxl.utils.exceptions import InvalidFileException
from rich.console import Console

console = Console()

# Errors that mean "this file could not be checked", shown without a traceback.
READ_ERRORS = (
    OSError,
    RuntimeError,
    ValueError,
    KeyError,
    EOFError,
    zipfile.BadZipFile,
    InvalidFileException,
)

# Exit codes (docs/JSON.md).
EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_ERROR = 2
EXIT_INCOMPLETE = 3

OUTCOME_COLOURS = {"PASS": "green", "FAIL": "red", "INCOMPLETE": "yellow"}
SEVERITY_COLOURS = {"blocking": "red", "review": "yellow"}


def severity_tag(severity: str) -> str:
    """ERROR, WARNING or ADVISORY, in words as well as colour."""
    from attestory.core.audit import SEVERITY_NAMES

    name = SEVERITY_NAMES.get(severity, severity).upper()
    colour = SEVERITY_COLOURS.get(severity, "dim")
    return f"[{colour}]{name:<8}[/{colour}]"


def severity_counts(findings: list[dict]) -> str:
    """"2 errors, 1 warning, 3 advisories" for the levels that have findings."""
    from attestory.core.audit import SEVERITY_NAMES

    plurals = {"error": "errors", "warning": "warnings", "advisory": "advisories"}
    parts = []
    for severity, name in SEVERITY_NAMES.items():
        count = sum(1 for f in findings if f["severity"] == severity)
        if count:
            parts.append(f"{count} {name if count == 1 else plurals[name]}")
    return ", ".join(parts)


def print_json(data: dict) -> None:
    """One line of compact JSON with sorted keys on stdout."""
    typer.echo(json.dumps(data, sort_keys=True, separators=(",", ":"), default=str))
