"""The ``attestory`` command. Each command is in its own module."""

import typer

from attestory.cli.compare import compare_command
from attestory.cli.demo import demo_command
from attestory.cli.lint import lint_command
from attestory.cli.notify import notify_command

app = typer.Typer(
    help="Attestory: deterministic checks for AI-edited Excel workbooks.",
    no_args_is_help=True,
)
app.command("compare")(compare_command)
app.command("lint")(lint_command)
app.command("notify")(notify_command)
app.command("demo")(demo_command)

__all__ = ["app"]
