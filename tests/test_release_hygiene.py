"""README links work off GitHub, docs match the commands that exist, and
releases match the package version and its dependencies."""

import ast
import json
import re
import sys
import tomllib
from pathlib import Path
from urllib.parse import unquote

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
    *sorted((ROOT / "docs").glob("*.md")),
    *sorted((ROOT / "skills" / "claude-excel").glob("*.md")),
]


def test_docs_mention_no_removed_command_or_history():
    removed = re.compile(
        r"attestory (" + "|".join(map(re.escape, REMOVED_COMMANDS)) + r")\b"
        # Recalculation is now on compare. The retired commit workflow stays removed.
        r"|\.attestory/|verify-manifest|\b(?:commit|lint|notify)\b[^`]*--recalculate"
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
    # The old warning about the Python package 0.4.0, not the desktop
    # preview 0.4.0, whose download links name it in their tags.
    python_only = re.sub(r"desktop-(?:windows|macos)-v0\.4\.0", "", readme)
    assert "0.4.0" not in python_only
    assert "attestory==0.3.2" not in readme


def test_readme_leads_with_the_install():
    # GitHub readers are technical: the README starts with pip. People who
    # don't use a terminal arrive at the website and its desktop downloads.
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Find the formulas that are quietly wrong." in readme
    intro = readme.split("\n## ", 1)[0]
    assert "python -m pip install attestory" in intro
    assert "attestory demo" in intro
    assert "](https://getattestory.com/)" in intro
    assert "No workbook uploads." in intro
    assert "Sales.xlsx example" in readme
    assert "sales-checker.png" in readme
    assert "?challenge=sumifs-misaligned" in readme
    assert "desktop app is in **preview**" in readme
    assert "**Desktop preview** builds are unsigned" in readme
    assert "Download for Windows" in readme
    assert "Download for Mac" in readme
    assert "All downloads" in readme
    assert "Formula replaced by a typed value" in readme
    assert "no finding reached the configured failure threshold" in readme.lower()
    assert "Linux users" in readme
    assert "not offered in this preview" in readme


def test_readme_capture_is_linked_and_regeneration_is_documented():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "docs/assets/sales-checker.png" in readme
    assert "?challenge=sumifs-misaligned" in readme
    capture = ROOT / "docs" / "assets" / "sales-checker.png"
    assert capture.is_file()
    assert capture.stat().st_size > 10_000
    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert "node scripts/build_brand.cjs" in contributing


def test_launch_assets_use_the_two_column_sales_worksheet():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "A2:A9" in readme
    assert "B3:B10" in readme
    assert "D/E" not in readme

    template = (ROOT / "web/index.template.html").read_text(encoding="utf-8")
    assert "A · Region" in template and "B · Amount" in template
    generator = (ROOT / "scripts/build_brand.cjs").read_text(encoding="utf-8")
    assert 'page.locator("#puzzle")' in generator
    assert "docs/assets/sales-checker.png" in generator
    assert "web/social-preview.png" in generator


def test_tagline_matches_across_public_entry_points():
    tagline = "Catch Excel mistakes before they become expensive."
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["description"].startswith(tagline)
    for filename in (project["readme"], "desktop/README.md", "desktop/ui/index.html"):
        assert tagline in (ROOT / filename).read_text(encoding="utf-8"), filename
    page = (ROOT / "web/index.template.html").read_text(encoding="utf-8")
    assert f'<p class="lede">{tagline}</p>' in page


def test_brand_artwork_matches_the_desktop_svg():
    artwork = (ROOT / "desktop/ui/attestory.svg").read_text(encoding="utf-8")
    shapes = re.sub(r"\s*\n\s*", "", artwork.split("</title>")[1].split("</svg>")[0])
    for filename in (
        "web/index.template.html", "web/social-preview.svg", "web/attestory-core.mjs",
        "src/attestory/core/receipt.py", "docs/examples/sample_report.html", "docs/assets/sales-example.svg",
    ):
        assert shapes in (ROOT / filename).read_text(encoding="utf-8"), filename
    for page in ("index", "popover"):
        assert 'src="attestory.svg"' in (ROOT / f"desktop/ui/{page}.html").read_text(encoding="utf-8")
    template = (ROOT / "web/index.template.html").read_text(encoding="utf-8")
    favicon = unquote(template.split("data:image/svg+xml,", 1)[1].split('"', 1)[0])
    assert shapes.split(">", 1)[1].split("</g>")[0] in favicon


def test_launch_visual_evidence_and_social_asset():
    evidence = ROOT / "docs" / "design" / "checker-visual-validation.html"
    assert evidence.is_file()
    html = evidence.read_text(encoding="utf-8")
    assert "Candidate renders are browser emulations" in html
    assert "1440 × 900" in html
    assert "1024 × 768" in html
    assert "initial state" in html
    assert "corrected state" in html

    for name in (
        "checker-redesign-concept.png",
        "candidate-desktop-before-1440x900.png",
        "candidate-desktop-fixed-1440x900.png",
        "candidate-ipad-before-1024x768.png",
        "candidate-ipad-fixed-1024x768.png",
    ):
        assert (evidence.parent / name).is_file()


def test_desktop_release_publishes_predictable_assets():
    workflow = (ROOT / ".github/workflows/desktop.yml").read_text(encoding="utf-8")
    release = (ROOT / ".github/workflows/desktop-release.yml").read_text(encoding="utf-8")
    for name in ("attestory-windows-x64.exe", "Attestory-macos-universal.dmg"):
        assert name in workflow + release
    for retired in (
        "attestory-windows-x64.msi",
        "attestory-windows-x64-setup.exe",
        "attestory-linux-x64.AppImage",
        "attestory-linux-arm64.AppImage",
        "attestory-linux-x64.deb",
        "attestory-linux-arm64.deb",
    ):
        assert retired not in workflow + release
    assert "SHA256SUMS.txt" in release
    assert "sha256sum --check" in release


def test_desktop_ci_splits_core_desktop_and_packaging():
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "desktop.yml").read_text(encoding="utf-8")
    )
    trigger = workflow.get("on", workflow.get(True))
    assert "pull_request" in trigger
    assert workflow["concurrency"]["cancel-in-progress"]

    jobs = workflow["jobs"]
    assert {"changes", "core", "rust", "package", "summary"} <= set(jobs)
    assert "tauri build" not in "\n".join(
        step.get("run", "") for step in jobs["core"]["steps"]
    )
    assert "pytest -q tests/test_js_lint_parity.py tests/test_js_parity.py tests/test_web.py" in "\n".join(
        step.get("run", "") for step in jobs["core"]["steps"]
    )
    assert "cmp web/attestory-core.mjs desktop/ui/vendor/attestory-core.mjs" in "\n".join(
        step.get("run", "") for step in jobs["core"]["steps"]
    )
    [entry] = jobs["package"]["strategy"]["matrix"]["include"]
    assert "inputs.platform == 'macos' && 'macos-latest' || 'windows-latest'" in entry["os"]
    # The Rust tests also compile the app on Linux, which has no installer.
    entry, linux = jobs["rust"]["strategy"]["matrix"]["include"]
    assert "inputs.platform == 'macos' && 'macos-latest' || 'windows-latest'" in entry["os"]
    assert linux == {"os": "ubuntu-latest", "target": "x86_64-unknown-linux-gnu"}
    package_text = "\n".join(
        json.dumps(step) for step in jobs["package"]["steps"]
    )
    assert "actions/cache@" in package_text
    assert "Cargo.lock" in package_text
    package_matrix = jobs["package"]["strategy"]["matrix"]["include"]
    assert "universal-apple-darwin" in package_matrix[0]["args"]
    assert all("," not in entry["cache_target"] for entry in package_matrix)
    assert "matrix.cache_target" in package_text


def test_desktop_release_docs_record_manual_launch_verification():
    guide = (ROOT / "docs" / "DESKTOP_RELEASES.md").read_text(encoding="utf-8")
    assert "## Launch verification" in guide
    assert "Windows x64" in guide
    assert "macOS Apple silicon / Intel" in guide
    assert "Clean launch" in guide
    assert "Excel save / finding" in guide
    assert "unsigned-preview" in guide


def test_regular_ci_cancels_superseded_pr_runs():
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    )
    assert workflow["concurrency"]["group"] == "ci-${{ github.event.pull_request.number || github.ref }}"
    assert "github.event_name == 'pull_request'" in workflow["concurrency"]["cancel-in-progress"]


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


def test_publish_fails_when_the_tag_differs_from_the_version():
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "publish.yml").read_text(encoding="utf-8")
    )
    jobs = workflow["jobs"]
    check = jobs["version-check"]
    script = "\n".join(step.get("run", "") for step in check["steps"])
    assert "attestory.__version__" in script
    assert "exit 1" in script
    # Publishing waits for the tests, which wait for the version check. The
    # macOS run reports but doesn't block: Mac runners can be unavailable for days.
    assert jobs["tests"]["needs"] == "version-check"
    assert jobs["pypi-publish"]["needs"] == "tests"
    assert jobs["macos"]["needs"] == "version-check"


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


def test_the_consistency_check_serves_every_desktop_module_it_loads():
    """CI's consistency check serves a fixed list of desktop modules. One
    imported but not listed fails only there, on pull requests into main."""
    runner = (ROOT / "scripts/consistency/runner.py").read_text(encoding="utf-8")
    served = set(re.findall(r'"/([\w./-]+\.m?js)"', runner))
    ui = ROOT / "desktop/ui"
    todo, seen = [name for name in served if (ui / name).exists()], set()
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        code = (ui / name).read_text(encoding="utf-8")
        for dependency in re.findall(r'from\s+"\./([\w./-]+)"', code):
            assert dependency in served, f"{name} imports {dependency}, not served by scripts/consistency/runner.py"
            # The vendored core exists only after scripts/sync-core.mjs.
            if (ui / dependency).exists():
                todo.append(dependency)
