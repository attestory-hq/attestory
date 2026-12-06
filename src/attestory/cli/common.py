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


def print_json(data: dict) -> None:
    """One line of compact JSON with sorted keys on stdout."""
    typer.echo(json.dumps(data, sort_keys=True, separators=(",", ":"), default=str))
