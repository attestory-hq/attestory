"""Attestory: deterministic checks for AI-edited Excel workbooks."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

# The single source of the package version (read by hatch at build time).
__version__ = "0.5.0"

# Public names are loaded on first use, so lightweight modules such as
# attestory.core can be imported without the CLI.
_EXPORTS = {
    "ExcelEditResult": "attestory.api",
    "PreparedExcelEdit": "attestory.api",
    "audit_excel_edit": "attestory.api",
    "compare_workbooks": "attestory.api",
    "edit_and_verify_excel": "attestory.api",
    "prepare_excel_edit": "attestory.api",
    "verify_excel_edit": "attestory.api",
}

__all__ = [
    "ExcelEditResult",
    "PreparedExcelEdit",
    "__version__",
    "audit_excel_edit",
    "compare_workbooks",
    "edit_and_verify_excel",
    "prepare_excel_edit",
    "verify_excel_edit",
]

if TYPE_CHECKING:
    from attestory.api import (
        ExcelEditResult,
        PreparedExcelEdit,
        audit_excel_edit,
        compare_workbooks,
        edit_and_verify_excel,
        prepare_excel_edit,
        verify_excel_edit,
    )


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module 'attestory' has no attribute {name!r}")
    value = getattr(import_module(module), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_EXPORTS))
