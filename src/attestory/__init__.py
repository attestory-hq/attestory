"""Attestory — Local audit history and deterministic formula checks for analytics."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

# The single source of the package version (read by hatch at build time).
__version__ = "0.4.0"

# Public names are loaded on first use, so lightweight modules such as
# attestory.core can be imported without the CLI, DuckDB or Parquet stack.
_EXPORTS = {
    "AuditResult": "attestory.api",
    "ExcelEditResult": "attestory.api",
    "PreparedExcelEdit": "attestory.api",
    "audit_excel_edit": "attestory.api",
    "edit_and_verify_excel": "attestory.api",
    "prepare_excel_edit": "attestory.api",
    "snapshot": "attestory.api",
    "verify": "attestory.api",
    "verify_excel_edit": "attestory.api",
    "deterministic_json": "attestory.signing",
    "load_public_key": "attestory.signing",
    "verify_audit": "attestory.signing",
}

__all__ = [
    "AuditResult",
    "ExcelEditResult",
    "PreparedExcelEdit",
    "__version__",
    "audit_excel_edit",
    "deterministic_json",
    "edit_and_verify_excel",
    "load_public_key",
    "prepare_excel_edit",
    "snapshot",
    "verify",
    "verify_audit",
    "verify_excel_edit",
]

if TYPE_CHECKING:
    from attestory.api import (
        AuditResult,
        ExcelEditResult,
        PreparedExcelEdit,
        audit_excel_edit,
        edit_and_verify_excel,
        prepare_excel_edit,
        snapshot,
        verify,
        verify_excel_edit,
    )
    from attestory.signing import deterministic_json, load_public_key, verify_audit


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module 'attestory' has no attribute {name!r}")
    value = getattr(import_module(module), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_EXPORTS))
