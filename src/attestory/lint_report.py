"""Settings for ``attestory lint`` (see attestory.core.lint). Its receipt is
the one every check makes (attestory.core.receipt).

Rules are chosen on the command line (``--select``, ``--ignore``) or in a
settings file, found in the current folder or the nearest folder above it:

    # .attestory.toml
    [lint]
    select = ["ERR", "STR"]
    ignore = ["ERR006"]

    # pyproject.toml
    [tool.attestory.lint]
    ignore = ["STR002"]
"""

from __future__ import annotations

import tomllib
from pathlib import Path

SETTINGS_FILES = (".attestory.toml", "pyproject.toml")


class SettingsError(ValueError):
    """A settings file couldn't be read."""


def _codes(value, where: str) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise SettingsError(f"{where} must be a list of rule codes, such as [\"ERR001\", \"STR\"].")
    return value


def find_settings(start: Path) -> tuple[Path | None, dict]:
    """The nearest settings file at or above ``start`` that has lint settings, and those settings."""
    for folder in [start, *start.parents]:
        for name in SETTINGS_FILES:
            path = folder / name
            if not path.is_file():
                continue
            try:
                data = tomllib.loads(path.read_text(encoding="utf-8"))
            except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
                raise SettingsError(f"Couldn't read {path}: {error}") from error
            section = data.get("lint") if name == ".attestory.toml" else (
                data.get("tool", {}).get("attestory", {}).get("lint")
            )
            if section is None:
                continue
            if not isinstance(section, dict):
                raise SettingsError(f"The lint settings in {path} must be a table.")
            return path, {
                "select": _codes(section.get("select"), f"select in {path}"),
                "ignore": _codes(section.get("ignore"), f"ignore in {path}"),
            }
    return None, {"select": None, "ignore": None}


def split_codes(text: str | None) -> list[str] | None:
    """'ERR001, STR' -> ['ERR001', 'STR']."""
    if text is None:
        return None
    return [part.strip() for part in text.split(",") if part.strip()]
