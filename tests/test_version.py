"""The package version has a single source (#86)."""

import tomllib
from pathlib import Path

import yaml

import attestory
from attestory.engine import engine_version

ROOT = Path(__file__).resolve().parents[1]


def test_version_has_a_single_source():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "version" not in project["project"]
    assert project["project"]["dynamic"] == ["version"]
    assert project["tool"]["hatch"]["version"]["path"] == "src/attestory/__init__.py"


def test_action_schema_matches_the_package_version():
    schema = yaml.safe_load(
        (ROOT / "skills" / "chatgpt-action" / "openapi.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert schema["info"]["version"] == attestory.__version__
    health = schema["paths"]["/health"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["properties"]["version"]
    assert "const" not in health


def test_engine_version_falls_back_to_the_package_version(monkeypatch):
    from importlib import metadata

    def missing(_name):
        raise metadata.PackageNotFoundError

    monkeypatch.setattr(metadata, "version", missing)
    assert engine_version() == attestory.__version__
