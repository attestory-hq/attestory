"""The package version has a single source (#86), and a changelog entry."""

import tomllib
from pathlib import Path

import attestory

ROOT = Path(__file__).resolve().parents[1]


def test_version_has_a_single_source():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "version" not in project["project"]
    assert project["project"]["dynamic"] == ["version"]
    assert project["tool"]["hatch"]["version"]["path"] == "src/attestory/__init__.py"


def test_the_version_has_a_changelog_entry():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"\n## {attestory.__version__}" in changelog


def test_the_command_shows_the_version():
    from typer.testing import CliRunner

    from attestory.cli import app

    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output == f"attestory {attestory.__version__}\n"
