"""Rule metadata (lint.RULES): one source, the same in both engines and the docs."""

import json
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path

import pytest

from attestory.core.lint import RULES

ROOT = Path(__file__).resolve().parents[1]


def test_metadata_values_are_valid():
    for rule in RULES:
        assert rule.maturity in {"stable", "experimental", "deprecated"}, rule.code
        assert rule.severities and set(rule.severities) <= {"blocking", "review", "info"}, rule.code
        assert rule.category in {"correctness", "structure", "performance", "references", "coverage",
                                 "compatibility"}, rule.code
        # A blocking finding only matters if its check decides the outcome.
        assert "blocking" not in rule.severities or rule.required, rule.code
        # Experimental rules are opt-in.
        assert rule.maturity != "experimental" or not rule.default, rule.code
    assert len({rule.code for rule in RULES}) == len(RULES)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_javascript_has_the_same_rule_metadata():
    core = (ROOT / "web" / "attestory-core.mjs").as_uri()
    out = subprocess.run(
        ["node", "--input-type=module", "-e",
         f"import {{LINT_RULES}} from {json.dumps(core)}; console.log(JSON.stringify(LINT_RULES));"],
        capture_output=True, text=True, check=True,
    )
    javascript = json.loads(out.stdout)
    python = [{**asdict(rule), "severities": list(rule.severities)} for rule in RULES]
    assert javascript == python


def test_the_rule_table_in_the_docs_matches_the_metadata():
    text = (ROOT / "docs" / "LINT.md").read_text(encoding="utf-8")
    table = text[text.index("| Code | Checks |"):]
    rows = [line for line in table.splitlines()[2:] if line.startswith("| ")]
    documented = {}
    for row in rows[: len(RULES)]:
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        documented[cells[0].strip("`")] = cells
    for rule in RULES:
        cells = documented[rule.code]
        assert cells[1] == rule.label, rule.code
        assert cells[2] == rule.category, rule.code
        assert cells[3] == ("on" if rule.default else "off"), rule.code
        assert cells[4] == rule.maturity, rule.code
        assert cells[5] == ", ".join(rule.severities), rule.code
        assert cells[6] == ("yes" if rule.required else "no"), rule.code
