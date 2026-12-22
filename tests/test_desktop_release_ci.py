"""Test the platform-specific tag and package gates without publishing."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
JOBS = yaml.safe_load((WORKFLOWS / "desktop-release.yml").read_text(encoding="utf-8"))[
    "jobs"
]


@pytest.mark.parametrize(
    "platform,asset",
    [
        ("windows", "attestory-windows-x64.exe"),
        ("macos", "Attestory-macos-universal.dmg"),
    ],
)
def test_release_route(platform, asset, tmp_path):
    route = yaml.safe_load(
        (WORKFLOWS / f"desktop-release-{platform}.yml").read_text(encoding="utf-8")
    )
    assert route[True]["push"]["tags"] == [f"desktop-{platform}-v*"]
    job = route["jobs"]["release"]
    assert job["uses"] == "./.github/workflows/desktop-release.yml"
    assert job["with"] == {"platform": platform}
    assert JOBS["build"]["with"] == {
        "platform": "${{ inputs.platform }}",
        "full_build": True,
    }
    assert set(JOBS["publish"]["needs"]) == {"prepare", "build", "tests"}
    if sys.platform == "win32":
        return
    version = json.loads((ROOT / "desktop/src-tauri/tauri.conf.json").read_text())[
        "version"
    ]
    tag = f"desktop-{platform}-v{version}"
    output = tmp_path / "outputs"
    env = dict(os.environ, PLATFORM=platform, REF_TYPE="tag", GITHUB_OUTPUT=str(output))
    script = JOBS["prepare"]["steps"][-1]["run"]
    for candidate in (
        tag,
        tag + "9",
        f"desktop-v{version}",
        f"desktop-wrong-v{version}",
    ):
        run = subprocess.run(
            ["bash", "-e", "-c", script],
            env=dict(env, TAG=candidate),
            cwd=ROOT,
            check=False,
        )
        assert (run.returncode == 0) == (candidate == tag)
    assert dict(row.split("=") for row in output.read_text().splitlines()) == {
        "version": version,
        "asset": asset,
        "runner": f"{platform}-latest",
    }


@pytest.mark.skipif(
    sys.platform != "linux", reason="Release verification uses GNU sha256sum"
)
def test_release_rejects_corrupt_artifact(tmp_path):
    release = tmp_path / "release"
    release.mkdir()
    asset = release / "example.exe"
    asset.write_bytes(b"original")
    checksum = subprocess.check_output(["sha256sum", asset.name], cwd=release)
    (release / "example.exe.sha256").write_bytes(checksum)
    script = "gh() { return 0; }\n" + JOBS["publish"]["steps"][0]["run"]
    env = dict(os.environ, ASSET=asset.name)
    subprocess.run(["bash", "-e", "-c", script], env=env, cwd=tmp_path, check=True)
    asset.write_bytes(b"changed")
    assert (
        subprocess.run(
            ["bash", "-e", "-c", script], env=env, cwd=tmp_path, check=False
        ).returncode
        != 0
    )


def test_desktop_tags_do_not_start_python_publication():
    publish = yaml.safe_load((WORKFLOWS / "publish.yml").read_text(encoding="utf-8"))
    assert publish["jobs"]["version-check"]["if"] == "startsWith(github.ref, 'refs/tags/v')"
