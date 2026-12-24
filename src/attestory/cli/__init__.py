"""The ``attestory`` command. Each command is in its own module."""

import typer

from attestory import __version__
from attestory.cli.compare import compare_command
from attestory.cli.demo import demo_command
from attestory.cli.lint import lint_command
from attestory.cli.notify import notify_command

app = typer.Typer(
    help="Attestory: catch Excel mistakes before they become expensive.",
    no_args_is_help=True,
)


def _show_version(value: bool) -> None:
    if value:
        typer.echo(f"attestory {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False, "--version", callback=_show_version, is_eager=True,
        help="Show the version and exit.",
    ),
) -> None:
    """Attestory: catch Excel mistakes before they become expensive."""


app.command("compare")(compare_command)
app.command("lint")(lint_command)
# Kept for older scripts and hidden from --help: use `attestory compare`.
app.command("notify", hidden=True)(notify_command)
app.command("demo")(demo_command)

__all__ = ["app"]
