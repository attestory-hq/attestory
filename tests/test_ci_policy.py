"""Exercise the actual job selection and gate shell scripts on Linux."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"


def workflow(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def test_core_platforms_and_release_coverage():
    test = workflow("ci.yml")["jobs"]["test"]
    assert not test.get("continue-on-error")
    matrix = test["strategy"]["matrix"]
    assert matrix["os"] == ["ubuntu-latest"]
    assert matrix["include"] == [{"os": "windows-latest", "python-version": "3.12"}]
    mac = workflow("macos.yml")
    assert {"schedule", "workflow_dispatch", "workflow_call"} <= mac[True].keys()
    assert mac["jobs"]["desktop"]["with"]["platform"] == "macos"
    assert mac["jobs"]["python"]["runs-on"] == "macos-latest"
    assert workflow("publish.yml")["jobs"]["macos"]["uses"].endswith("/macos.yml")


@pytest.mark.skipif(sys.platform == "win32", reason="Summary runs under Bash on Linux")
@pytest.mark.parametrize(
    "selection,selected,result,success",
    [
        ("success", "false", "skipped", True),
        ("success", "true", "success", True),
        ("success", "true", "skipped", False),
        ("success", "true", "failure", False),
        ("success", "true", "cancelled", False),
        ("failure", "", "skipped", False),
    ],
)
def test_desktop_summary(tmp_path, selection, selected, result, success):
    step = workflow("desktop.yml")["jobs"]["summary"]["steps"][0]
    env = dict(
        os.environ,
        GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
        GITHUB_OUTPUT=str(tmp_path / "output"),
        SELECTION=selection,
        CORE=selected,
        CORE_RESULT=result,
        DESKTOP="false",
        RUST_RESULT="skipped",
        PACKAGING="false",
        PACKAGE_RESULT="skipped",
    )
    run = subprocess.run(["bash", "-e", "-c", step["run"]], check=False, env=env)
    assert (run.returncode == 0) == success


@pytest.mark.skipif(sys.platform == "win32", reason="Selection uses Bash")
@pytest.mark.parametrize(
    "base,platform,full,expected",
    [
        ("missing", "windows", "false", ["true", "true", "true"]),
        ("HEAD", "windows", "false", ["false", "false", "false"]),
        ("HEAD", "macos", "false", ["false", "true", "false"]),
        ("HEAD", "macos", "true", ["true", "true", "true"]),
    ],
)
def test_desktop_selection(tmp_path, base, platform, full, expected):
    script = workflow("desktop.yml")["jobs"]["changes"]["steps"][-1]["run"]
    output = tmp_path / "outputs"
    env = dict(
        os.environ,
        BASE_SHA=base,
        SHA="HEAD",
        PLATFORM=platform,
        FULL_BUILD=full,
        GITHUB_OUTPUT=str(output),
        GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
    )
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=CI",
            "-c",
            "user.email=ci@example.invalid",
            "commit",
            "--allow-empty",
            "-qm",
            "fixture",
        ],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(["bash", "-e", "-c", script], env=env, cwd=tmp_path, check=True)
    results = dict(row.split("=") for row in output.read_text().splitlines())
    assert [results[k] for k in ("core", "desktop", "packaging")] == expected
