"""README links work off GitHub, and releases match the package version."""

import re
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
            if not path.startswith(("actions/", "issues", "pulls")):
                assert (ROOT / path).exists(), target


def test_readme_warns_about_the_0_4_0_release():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Trusted Publishing" in readme
    assert 'pip install "attestory==0.3.2"' in readme
    assert "git+https://github.com/attestory-hq/attestory.git" in readme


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
