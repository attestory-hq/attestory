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
    script = "gh() { return 0; }\n" + JOBS["publish"]["steps"][1]["run"]
    env = dict(os.environ, ASSET=asset.name)
    subprocess.run(["bash", "-e", "-c", script], env=env, cwd=tmp_path, check=True)
    asset.write_bytes(b"changed")
    assert (
        subprocess.run(
            ["bash", "-e", "-c", script], env=env, cwd=tmp_path, check=False
        ).returncode
        != 0
    )


def test_mac_jobs_fall_back_to_intel_when_no_runner_picks_them_up():
    desktop = yaml.safe_load((WORKFLOWS / "desktop.yml").read_text(encoding="utf-8"))
    jobs = desktop["jobs"]
    for primary, fallback in (("rust", "rust-intel"), ("package", "package-intel")):
        job = jobs[fallback]
        assert job["needs"] == ["changes", primary]
        # Only a job no runner picked up ("abandoned"); a failure is not retried.
        assert job["if"] == (
            "always() && inputs.platform == 'macos' && "
            f"(needs.{primary}.result == 'abandoned' || needs.{primary}.result == 'cancelled')"
        )
        [entry] = job["strategy"]["matrix"]["include"]
        assert entry["os"] == "macos-15-intel"
        assert job["steps"] == jobs[primary]["steps"]
    [mac] = jobs["package-intel"]["strategy"]["matrix"]["include"]
    assert mac["args"] == "--target universal-apple-darwin"
    assert mac["artifact"] == "macos"
    assert mac["portable"].endswith("=Attestory-macos-universal.dmg")
    assert jobs["rust-intel"]["strategy"]["matrix"]["include"][0]["target"] == "x86_64-apple-darwin"
    assert {"rust-intel", "package-intel"} <= set(jobs["summary"]["needs"])
    publish = JOBS["publish"]
    # A build with an abandoned job reports failure; the summary job decides.
    assert "needs.build.result == 'failure'" in publish["if"]
    assert "needs.tests.result == 'success'" in publish["if"]
    assert "needs.prepare.result == 'success'" in publish["if"]
    assert '-n "attestory-desktop-$PLATFORM"' in publish["steps"][1]["run"]

    mac = yaml.safe_load((WORKFLOWS / "macos.yml").read_text(encoding="utf-8"))["jobs"]
    assert mac["python-intel"]["runs-on"] == "macos-15-intel"
    assert mac["python-intel"]["if"] == (
        "always() && (needs.python.result == 'abandoned' || needs.python.result == 'cancelled')"
    )
    assert mac["python-intel"]["steps"] == mac["python"]["steps"]


@pytest.mark.skipif(sys.platform == "win32", reason="Summary runs under Bash on Linux")
@pytest.mark.parametrize(
    "rust,rust_fallback,package,package_fallback,validated",
    [
        ("success", "skipped", "success", "skipped", True),
        ("abandoned", "success", "abandoned", "success", True),
        ("cancelled", "success", "cancelled", "success", True),
        ("abandoned", "skipped", "abandoned", "skipped", False),
        ("cancelled", "failure", "success", "skipped", False),
        ("cancelled", "skipped", "success", "skipped", False),
        ("failure", "skipped", "success", "skipped", False),
    ],
)
def test_summary_counts_a_fallback_in_place_of_the_cancelled_job(
    rust, rust_fallback, package, package_fallback, validated, tmp_path
):
    desktop = yaml.safe_load((WORKFLOWS / "desktop.yml").read_text(encoding="utf-8"))
    script = desktop["jobs"]["summary"]["steps"][0]["run"]
    env = dict(
        os.environ,
        SELECTION="success", CORE="false", CORE_RESULT="skipped",
        DESKTOP="true", RUST_RESULT=rust, RUST_FALLBACK=rust_fallback,
        PACKAGING="true", PACKAGE_RESULT=package, PACKAGE_FALLBACK=package_fallback,
        GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
    )
    run = subprocess.run(["bash", "-c", script], env=env, check=False)
    assert (run.returncode == 0) == validated


@pytest.mark.skipif(sys.platform == "win32", reason="Release jobs run under Bash on Linux")
@pytest.mark.parametrize(
    "conclusions,published",
    [
        ("success", True),
        ("failure", False),
        ("", False),
        ("success,failure", False),
    ],
)
def test_release_publishes_only_after_the_validation_summary_passed(conclusions, published):
    # gh's --jq output stands in for the run's jobs.
    script = f"gh() {{ printf '%s' '{conclusions}'; }}\n" + JOBS["publish"]["steps"][0]["run"]
    run = subprocess.run(["bash", "-e", "-c", script], check=False, capture_output=True)
    assert (run.returncode == 0) == published


def test_desktop_tags_do_not_start_python_publication():
    publish = yaml.safe_load((WORKFLOWS / "publish.yml").read_text(encoding="utf-8"))
    assert publish["jobs"]["version-check"]["if"] == "startsWith(github.ref, 'refs/tags/v')"
