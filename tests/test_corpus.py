"""Every case of the labelled corpus, through the Python and the JS cores.

tests/fixtures/corpus/cases.yaml lists must-fail edits (pasted values,
narrowed ranges, plugs, formulas saved as text, redirected names, rows moved
by a script, new errors, numbers saved as text, deleted sheets) and must-pass
edits that resemble them (input changes, rows inserted, deleted or sorted in
Excel, extended ranges, renamed sheets, ROUND), and edits to a small finance
model (DCF, comps, GAAP bridge) saved by Excel and by a script; the finance
edits Attestory misses so far are marked known_issue. Each must get its labelled
outcome and blocking findings from attestory.core, and the browser's
JavaScript core must produce the same report.
"""

import copy
import io
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import openpyxl
import pytest
import yaml
from openpyxl.workbook.defined_name import DefinedName

from attestory.core import audit, read_workbook

ROOT = Path(__file__).resolve().parents[1]
CORPUS = yaml.safe_load(
    (ROOT / "tests" / "fixtures" / "corpus" / "cases.yaml").read_text(encoding="utf-8")
)
DRIVER = ROOT / "tests" / "js" / "parity_driver.mjs"
CASES = CORPUS["cases"]


# ------------------------------------------------------------------ building


def _spec(reference) -> dict:
    """A workbook spec from a name or a case's candidate description."""
    if isinstance(reference, str):
        reference = {"from": reference}
    base = copy.deepcopy(CORPUS["workbooks"][reference["from"]]) if "from" in reference else {}
    ops = reference.get("ops", [])
    rename = reference.get("rename") or {}
    # Saved results are keyed by the final sheet names.
    cache = {} if ops else {rename.get(k, k): v for k, v in base.get("cache", {}).items()}
    for sheet, cells in (reference.get("cache") or {}).items():
        cache.setdefault(sheet, {}).update(cells)
    names = {**base.get("names", {}), **(reference.get("names") or {})}
    text = {**base.get("text", {}), **(reference.get("text") or {})}
    return {
        "sheets": base.get("sheets", {}),
        "ops": ops,
        "overrides": reference.get("sheets") or {},
        "rename": rename,
        "cache": cache,
        "names": {name: target for name, target in names.items() if target is not None},
        "text": text,
    }


def _cache(data: bytes, sheet_index: int, values: dict) -> bytes:
    """Set saved results of formula cells in one worksheet's XML."""
    source = zipfile.ZipFile(io.BytesIO(data))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == f"xl/worksheets/sheet{sheet_index}.xml":
                text = contents.decode("utf-8")
                for ref, value in values.items():
                    kind = ' t="e"' if isinstance(value, str) and value.startswith("#") else ""
                    text, count = re.subn(
                        rf'<c r="{ref}"([^>]*)>(<f[^>]*>.*?</f>)(<v>.*?</v>|<v\s*/>)?</c>',
                        lambda m, r=ref, k=kind, v=value: (
                            f'<c r="{r}"{m.group(1)}{k}>{m.group(2)}<v>{v}</v></c>'
                        ),
                        text,
                    )
                    assert count == 1, (item.filename, ref)
                contents = text.encode("utf-8")
            target.writestr(item, contents)
    return output.getvalue()


def build(reference) -> bytes:
    spec = _spec(reference)
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for name, cells in spec["sheets"].items():
        sheet = workbook.create_sheet(name)
        for ref, value in cells.items():
            sheet[ref] = value
    for operation, name, index in spec["ops"]:
        getattr(workbook[name], operation)(index)
    for name, cells in spec["overrides"].items():
        if cells is None:
            workbook.remove(workbook[name])
            continue
        sheet = workbook[name] if name in workbook.sheetnames else workbook.create_sheet(name)
        for ref, value in cells.items():
            sheet[ref] = value
    for name, cells in spec["text"].items():
        for ref in cells:
            workbook[name][ref].data_type = "s"
    for old, new in spec["rename"].items():
        workbook[old].title = new
    for name, target in spec["names"].items():
        workbook.defined_names[name] = DefinedName(name, attr_text=target)
    formulas = {
        sheet.title: {cell.coordinate for row in sheet.iter_rows() for cell in row if cell.data_type == "f"}
        for sheet in workbook.worksheets
    }
    buffer = io.BytesIO()
    workbook.save(buffer)
    data = buffer.getvalue()
    for index, name in enumerate(workbook.sheetnames, start=1):
        values = {
            ref: value
            for ref, value in spec["cache"].get(name, {}).items()
            if ref in formulas[name]
        }
        if values:
            data = _cache(data, index, values)
    return data


# ------------------------------------------------------------------ running


@pytest.fixture(scope="module")
def reports(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("corpus")
    manifest = []
    for case in CASES:
        entry = {"id": case["id"], "rules": None, "artifact": None}
        for role, key in (("baseline", "original"), ("candidate", "edited")):
            path = tmp_path / f"{case['id']}_{role}.xlsx"
            path.write_bytes(build(case[role]))
            entry[key] = str(path)
        manifest.append(entry)
    python = {}
    for entry in manifest:
        original, edited = read_workbook(entry["original"]), read_workbook(entry["edited"])
        python[entry["id"]] = {
            "original": original.to_dict(),
            "edited": edited.to_dict(),
            "report": audit(original, edited).to_dict(),
        }
    javascript = None
    if shutil.which("node") is not None:
        (tmp_path / "manifest.json").write_text(json.dumps({"cases": manifest}), encoding="utf-8")
        run = subprocess.run(
            ["node", str(DRIVER), str(tmp_path / "manifest.json"), str(tmp_path / "js.json")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert run.returncode == 0, run.stderr
        javascript = json.loads((tmp_path / "js.json").read_text(encoding="utf-8"))
    return python, javascript


def test_corpus_is_labelled_consistently():
    ids = [case["id"] for case in CASES]
    assert len(ids) == len(set(ids))
    for case in CASES:
        assert case["label"] in {"must-fail", "must-pass"}, case["id"]
        assert case["expected_outcome"] == ("FAIL" if case["label"] == "must-fail" else "PASS")
        if case["label"] == "must-pass" or not case.get("known_issue"):
            assert bool(case.get("expected_blocking")) == (case["label"] == "must-fail"), case["id"]
        assert case.get("description"), case["id"]
        assert set(case) <= {
            "id", "label", "description", "baseline", "candidate",
            "expected_outcome", "expected_blocking", "expected_review", "known_issue",
        }, case["id"]
    labels = {case["label"] for case in CASES}
    assert labels == {"must-fail", "must-pass"}


def _param(case: dict):
    # A known_issue case is labelled with the right answer, which the core
    # doesn't give yet; it fails here until the issue is fixed.
    marks = [pytest.mark.xfail(reason=case["known_issue"], strict=True)] if case.get(
        "known_issue"
    ) else []
    return pytest.param(case, id=case["id"], marks=marks)


@pytest.mark.parametrize("case", [_param(case) for case in CASES])
def test_corpus_case(case, reports):
    python, javascript = reports
    report = python[case["id"]]["report"]
    found = [(f["kind"], f["location"]) for f in report["findings"]]

    assert report["outcome"] == case["expected_outcome"], found
    if case["label"] == "must-pass" or "expected_blocking" in case:
        blocking = sorted(f["kind"] for f in report["findings"] if f["severity"] == "blocking")
        assert blocking == sorted(case.get("expected_blocking") or []), found
    if "expected_review" in case:
        review = {f["kind"] for f in report["findings"] if f["severity"] == "review"}
        assert review == set(case["expected_review"]), found

    if javascript is None:
        pytest.skip("node is not installed; the JavaScript core wasn't run")
    assert "error" not in javascript[case["id"]], javascript[case["id"]]
    assert javascript[case["id"]] == python[case["id"]]
