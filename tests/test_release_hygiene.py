"""README links work off GitHub, docs match the commands that exist, and
releases match the package version and its dependencies."""

import ast
import re
import sys
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/attestory-hq/attestory/"


def test_readme_links_are_absolute():
    # PyPI renders the README without the repository, so relative links break.
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    targets = re.findall(r"\]\(([^)\s]+)\)", readme)
    targets += re.findall(r'(?:src|href)="([^"]+)"', readme)
    relative = [
        target
        for target in targets
        if not re.match(r"(https?:|mailto:|#)", target)
    ]
    assert not relative
    for target in targets:
        if target.startswith(REPOSITORY):
            path = re.sub(r"^(blob|raw)/main/", "", target[len(REPOSITORY) :])
            path = path.partition("#")[0]
            if not path.startswith(("actions/", "issues", "pulls", "releases/")):
                assert (ROOT / path).exists(), target


REMOVED_COMMANDS = (
    "init", "commit", "snapshot-before", "status", "diff", "report", "approve",
    "log", "watch", "keygen", "verify-manifest",
)
# Documents for users: they describe the current release only. CHANGELOG.md
# names the removed commands on purpose.
USER_DOCS = [
    ROOT / "README.md",
    ROOT / "CONTRIBUTING.md",
    ROOT / "SECURITY.md",
    *sorted((ROOT / "docs").glob("*.md")),
    *sorted((ROOT / "skills" / "claude-excel").glob("*.md")),
]


def test_docs_mention_no_removed_command_or_history():
    removed = re.compile(
        r"attestory (" + "|".join(map(re.escape, REMOVED_COMMANDS)) + r")\b"
        r"|\.attestory/|verify-manifest|--recalculate"
    )
    found = [
        f"{path.relative_to(ROOT)}:{number}: {line.strip()}"
        for path in USER_DOCS
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if removed.search(line)
    ]
    assert not found, "\n".join(found)


def test_readme_has_no_install_warning():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "0.4.0" not in readme
    assert "attestory==0.3.2" not in readme


def test_readme_leads_with_the_browser_demo():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Find the formulas that are quietly wrong." in readme
    assert "[**Try it on a sample workbook**](https://attestory-hq.github.io/attestory/)" in readme
    assert "No account. No upload." in readme
    assert "Sales.xlsx browser example" in readme
    assert "desktop app is in **preview**" in readme
    assert "**Desktop preview** builds are unsigned" in readme
    assert "Download for Windows" in readme
    assert "Download for Mac" in readme
    assert "All downloads" in readme
    assert "Formula replaced by a displayed value" in readme


def test_desktop_release_publishes_predictable_assets():
    workflow = (ROOT / ".github/workflows/desktop.yml").read_text(encoding="utf-8")
    release = (ROOT / ".github/workflows/desktop-release.yml").read_text(encoding="utf-8")
    for name in (
        "attestory-windows-x64.exe",
        "attestory-windows-x64.msi",
        "attestory-windows-x64-setup.exe",
        "Attestory-macos-universal.dmg",
        "attestory-linux-x64.AppImage",
        "attestory-linux-arm64.AppImage",
    ):
        assert name in workflow + release
    assert "SHA256SUMS.txt" in release
    assert "sha256sum --check" in release


def test_every_import_is_a_declared_dependency():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = {
        re.split(r"[<>=!~ \[]", item, maxsplit=1)[0].lower()
        for item in project["project"]["dependencies"]
    }
    distributions = {"yaml": "pyyaml"}
    imported = set()
    for path in (ROOT / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                top = name.split(".")[0]
                if top not in sys.stdlib_module_names and top not in {"attestory", "__future__"}:
                    imported.add(distributions.get(top, top))
    assert imported == declared


def test_publish_workflow_is_valid_yaml():
    workflow_path = ROOT / ".github" / "workflows" / "publish.yml"
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    trigger = workflow.get("on", workflow.get(True))

    assert trigger["release"]["types"] == ["published"]
    assert workflow["jobs"]["pypi-publish"]["permissions"]["id-token"] == "write"
    assert workflow["jobs"]["pypi-publish"]["steps"][-1]["uses"].startswith(
        "pypa/gh-action-pypi-publish@"
    )
    assert workflow["jobs"]["pypi-publish"]["needs"] == "tests"
    assert workflow["jobs"]["tests"]["uses"] == "./.github/workflows/ci.yml"


def test_security_policy_exists():
    policy = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "Reporting a vulnerability" in policy
    assert "@" in policy


def test_publish_fails_when_the_tag_differs_from_the_version():
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "publish.yml").read_text(encoding="utf-8")
    )
    jobs = workflow["jobs"]
    check = jobs["version-check"]
    script = "\n".join(step.get("run", "") for step in check["steps"])
    assert "attestory.__version__" in script
    assert "exit 1" in script
    # Publishing waits for the tests, which wait for the version check.
    assert jobs["tests"]["needs"] == "version-check"
    assert jobs["pypi-publish"]["needs"] == "tests"


def test_release_smoke_test_checks_what_the_demo_writes(tmp_path):
    from typer.testing import CliRunner

    from attestory.cli import app

    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "publish.yml").read_text(encoding="utf-8"))
    script = "\n".join(step.get("run", "") for step in workflow["jobs"]["pypi-publish"]["steps"])
    expected = re.findall(r"test -f demo/(\S+)", script)
    assert expected, "the smoke test checks no file the demo writes"
    assert CliRunner().invoke(app, ["demo", "--dir", str(tmp_path / "demo")]).exit_code == 0
    for name in expected:
        assert (tmp_path / "demo" / name).is_file(), name
