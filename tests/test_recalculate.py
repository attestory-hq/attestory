"""The optional office process must never substitute converted workbook structure."""

import hashlib
import json
import os
import shutil
import subprocess

import pytest
from test_calculated_results import script_saved
from typer.testing import CliRunner

from attestory import compare_workbooks, recalculate
from attestory.cli import app
from attestory.core import read_workbook
from attestory.samples import _with_result


def model(n, saved=None):
    data = script_saved({"A1": n, "B1": "=ROUND(10/A1,0)"})
    if saved is not None:
        return _with_result(data, "xl/worksheets/sheet1.xml", "B1", saved)
    return data


@pytest.fixture
def pair(tmp_path):
    files = [tmp_path / role / "Model.xlsx" for role in ("old", "new")]
    for file, n in zip(files, [1, 2], strict=True):
        file.parent.mkdir()
        file.write_bytes(model(n))
    return files


def invoke(pair, *args):
    return CliRunner().invoke(app, ["compare", *map(str, pair), "--recalculate", *args])


def test_opt_in_missing_engine_and_original_hashes(pair, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(recalculate, "_install_places", list)
    before, after = pair
    data = [path.read_bytes() for path in pair]
    ordinary = compare_workbooks(*pair)
    assert "recalculation" not in ordinary
    html = tmp_path / "check.html"
    result = invoke(pair, "--json", "--html-report", str(html))
    assert result.exit_code == 3
    report = json.loads(result.stdout)
    assert report["outcome"] == "INCOMPLETE" and not report["passed"]
    assert report["recalculation"]["status"] == "incomplete"
    assert "soffice" in html.read_text(encoding="utf8")
    assert "soffice" in invoke(pair).stdout
    assert report["baseline_sha256"] == hashlib.sha256(data[0]).hexdigest()
    assert report["candidate_sha256"] == hashlib.sha256(data[1]).hexdigest()
    assert data == [before.read_bytes(), after.read_bytes()]
    assert (
        compare_workbooks(model(1, 10), model(2, 5), recalculate=True)["outcome"]
        == "INCOMPLETE"
    )


def test_soffice_found_in_install_folder_when_not_on_path(monkeypatch, tmp_path):
    # A Mac app or Windows install leaves soffice off PATH.
    missing = tmp_path / "Missing/soffice"
    installed = tmp_path / "LibreOffice.app/Contents/MacOS/soffice"
    installed.parent.mkdir(parents=True)
    installed.write_text("")
    installed.chmod(0o755)
    monkeypatch.setattr(shutil, "which", lambda _: None)
    monkeypatch.setattr(recalculate, "_install_places", lambda: [missing, installed])
    assert recalculate.find_soffice() == str(installed)
    monkeypatch.setattr(shutil, "which", lambda _: "/on/path/soffice")
    assert recalculate.find_soffice() == "/on/path/soffice"
    if os.name != "nt":  # Windows has no execute permission to take away
        installed.chmod(0o644)
        monkeypatch.setattr(shutil, "which", lambda _: None)
        assert recalculate.find_soffice() is None


def test_isolation_rules_and_cleanup(pair, monkeypatch):
    roots = []

    def run(cmd, *, cwd, **kwargs):
        roots.append(cwd)
        assert kwargs["timeout"] > 0 and kwargs["check"]
        assert "--headless" in cmd
        assert cmd[1] == "-env:UserInstallation=" + (cwd / "profile").as_uri()
        assert (
            "DisableMacrosExecution"
            in (cwd / "profile/user/registrymodifications.xcu").read_text()
        )
        for i, name in enumerate(cmd[-2:]):
            assert (cwd / name).read_bytes() == pair[i].read_bytes()
            # Simulate Calc rewriting a formula and column metadata.
            data = script_saved({"A1": i + 1, "B1": "=10/A1", "Z1": "added"})
            (cwd / "out" / name).write_bytes(
                _with_result(data, "xl/worksheets/sheet1.xml", "B1", [10, 5][i])
            )

    monkeypatch.setattr(shutil, "which", lambda _: "/test/soffice")
    monkeypatch.setattr(subprocess, "run", run)
    report = compare_workbooks(
        *pair,
        recalculate=True,
        rules={"assertions": [{"location": "Model!B1", "equals": 5}]},
    )
    assert report["outcome"] == "PASS"
    assert report["recalculation"]["original_outcome"] == "INCOMPLETE"
    assert report["direct_edits"] == ["Model!A1"]
    assert report["knock_on_changes"] == ["Model!B1"]
    assert report["calculated_results"] == []
    assert len(roots) == 1 and not roots[0].exists()


@pytest.mark.parametrize(
    "failure",
    ["timeout", "missing", "corrupt", "nonzero", "uncalculated", "lost_formula"],
)
def test_conversion_failure_cannot_pass(failure, monkeypatch):
    def run(cmd, *, cwd, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired(cmd, 1)
        if failure == "nonzero":
            raise subprocess.CalledProcessError(1, cmd)
        for name in cmd[-2:]:
            if failure == "missing":
                break
            data = {
                "corrupt": b"broken",
                "uncalculated": model(1),
                "lost_formula": script_saved({"A1": 1}),
            }[failure]
            (cwd / "out" / name).write_bytes(data)

    monkeypatch.setattr(shutil, "which", lambda _: "/test/soffice")
    monkeypatch.setattr(subprocess, "run", run)
    result = compare_workbooks(model(1, 10), model(2, 5), recalculate=True)
    assert result["outcome"] == "INCOMPLETE"
    assert result["checks"][-1]["status"] == "incomplete"
    assert result["recalculation"]["original_outcome"] == "PASS"


def test_saved_failure_survives_refresh(monkeypatch):
    def convert(_):
        return read_workbook(model(1, 10)), read_workbook(model(2, 5))

    monkeypatch.setattr("attestory.recalculate._convert", convert)
    report = compare_workbooks(
        model(1, 10),
        model(2, 99),
        recalculate=True,
        rules={"assertions": [{"location": "Model!B1", "max_value": 20}]},
    )
    assert report["outcome"] == "FAIL"
    assert any(f["kind"] == "rule_failed" for f in report["findings"])
    assert report["recalculation"]["status"] == "passed"


def test_html_cannot_replace_original(pair):
    before = pair[0].read_bytes()
    assert invoke(pair, "--html-report", str(pair[0])).exit_code == 2
    assert pair[0].read_bytes() == before


@pytest.mark.skipif(not recalculate.find_soffice(), reason="LibreOffice Calc not installed")
@pytest.mark.parametrize("saved", [None, 99])
def test_real_calc_finds_division_by_zero_and_accepts_safe_edit(pair, saved, tmp_path):
    before, after = pair
    before.write_bytes(model(1, saved))
    after.write_bytes(model(0, saved))
    original = [p.read_bytes() for p in pair]
    html = tmp_path / "review.html"
    result = invoke(pair, "--json", "--html-report", str(html))
    assert result.exit_code == 1, result.stdout
    report = json.loads(result.stdout)
    assert report["recalculation"]["status"] == "passed"
    assert "LibreOffice Calc" in html.read_text(encoding="utf8")
    assert any(
        f["kind"] == "new_error"
        and f["location"] == "Model!B1"
        and f["after"]["value"] == "#DIV/0!"
        for f in report["findings"]
    )
    assert original == [p.read_bytes() for p in pair]
    after.write_bytes(model(2, saved))
    result = invoke(pair, "--json")
    assert result.exit_code == 0, result.stdout
    assert any(
        f["location"] == "Model!B1" and f["after"]["value"] == 5
        for f in json.loads(result.stdout)["findings"]
    )


def test_unavailable_preserves_structural_failure(monkeypatch):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(recalculate, "_install_places", list)
    typed = script_saved({"A1": 1, "B1": 10})
    report = compare_workbooks(model(1, 10), typed, recalculate=True)
    assert report["outcome"] == "INCOMPLETE"
    assert report["recalculation"]["original_outcome"] == "FAIL"
    assert any(f["kind"] == "formula_replaced" for f in report["findings"])


def test_comparison_never_launches_calc_by_default(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Ordinary comparison must not start Calc")

    monkeypatch.setattr(subprocess, "run", unexpected)
    report = compare_workbooks(model(1), model(0))
    assert report["outcome"] == "INCOMPLETE" and "recalculation" not in report


def test_unsupported_function_does_not_get_a_clean_verdict(monkeypatch):
    from dataclasses import replace

    def converted(_):
        book = read_workbook(model(1, 10))
        book.cells["Model!B1"] = replace(
            book.cells["Model!B1"], value_type="error", value="#NAME?"
        )
        return book, book

    monkeypatch.setattr("attestory.recalculate._convert", converted)
    report = compare_workbooks(model(1, 10), model(2, 5), recalculate=True)
    assert report["outcome"] == "INCOMPLETE"
    assert "Model!B1" in report["recalculation"]["detail"]
