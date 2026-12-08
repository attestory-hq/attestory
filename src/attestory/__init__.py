"""Attestory: deterministic checks for AI-edited Excel workbooks.

    import attestory

    attestory.lint_workbook("Model.xlsx")                       # like `attestory lint`
    attestory.compare_workbooks("Model-before.xlsx", "Model.xlsx")  # like `attestory compare`
    attestory.notify_app("Model.xlsx", before="Model-before.xlsx")  # tell the desktop app
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

# The single source of the package version (read by hatch at build time).
__version__ = "0.5.0"

# Public names are loaded on first use, so lightweight modules such as
# attestory.core can be imported without the CLI.
_EXPORTS = {
    "WorkbookReadError": "attestory.core.workbook",
    "compare_workbooks": "attestory.api",
    "lint_workbook": "attestory.api",
    "notify_app": "attestory.notify",
}

__all__ = ["WorkbookReadError", "__version__", "compare_workbooks", "lint_workbook", "notify_app"]

if TYPE_CHECKING:
    from attestory.api import compare_workbooks, lint_workbook
    from attestory.core.workbook import WorkbookReadError
    from attestory.notify import notify_app


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module 'attestory' has no attribute {name!r}")
    value = getattr(import_module(module), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_EXPORTS))
