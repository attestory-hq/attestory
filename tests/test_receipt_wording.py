"""What the report says: a pass with things to review, names that moved to
another linked workbook (one card, not one per name), a name's target in its
Before/After, and advice that fits the formula change. Both reports match, and
users read "report", never "receipt" (the code keeps the name "receipt")."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_core_layout import _book
from test_resaved_workbooks import BOOK_A, BOOK_B, _named, _with_links

from attestory.core import audit_files
from attestory.core.receipt import receipt_page

DRIVER = Path(__file__).resolve().parent / "js" / "parity_driver.mjs"
CELLS = {"S": {"A1": 1, "A2": 2}}
LINKED = ["Costs", "Rates", "Volumes"]


def _relinked(link: str, local: str) -> bytes:
    names = {name: (None, f"{link}Data!$A${n}") for n, name in enumerate(LINKED, start=1)}
    names["Local"] = (None, local)
    return _with_links(_named(CELLS, names), [BOOK_A, BOOK_B])


CASES = {
    "relinked": (_relinked("[1]", "S!$A$1"), _relinked("[2]", "S!$A$2")),
    "volatile": (
        _book({"S": {"A1": "=NOW()"}}, {"S": {"A1": 46000}}),
        _book({"S": {"A1": "=NOW()+1000"}}, {"S": {"A1": 46000}}),
    ),
    "same": (_book(CELLS), _book(CELLS)),
    "blank-name": (_named(CELLS, {"HPVAL": (None, "")}), _book(CELLS)),
}


@pytest.fixture(scope="module")
def receipts(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("wording")
    python, cases = {}, []
    for name, (before, after) in CASES.items():
        (tmp / f"{name}-a.xlsx").write_bytes(before)
        (tmp / f"{name}-b.xlsx").write_bytes(after)
        meta = {"name": f"{name}.xlsx"}
        python[name] = receipt_page(audit_files(before, after), meta)
        cases.append({"id": name, "original": str(tmp / f"{name}-a.xlsx"),
                      "edited": str(tmp / f"{name}-b.xlsx"), "rules": None, "artifact": None, "meta": meta})
    javascript = None
    if shutil.which("node"):
        (tmp / "manifest.json").write_text(json.dumps({"cases": cases}), encoding="utf-8")
        run = subprocess.run(["node", str(DRIVER), str(tmp / "manifest.json"), str(tmp / "js.json")],
                             capture_output=True, text=True, check=False)
        assert run.returncode == 0, run.stderr
        javascript = {k: v["receipt"] for k, v in json.loads((tmp / "js.json").read_text(encoding="utf-8")).items()}
    return python, javascript


def test_names_moved_to_another_workbook_are_one_card(receipts):
    page = receipts[0]["relinked"]
    assert page.count("Names point to another workbook") == 1
    assert "3 names referred to cells in the linked workbook ACTUALS_2024_XLS" in page
    assert "same cells in FORECAST_XLS: Costs, Rates, Volumes." in page
    assert "Point them back to ACTUALS_2024_XLS" in page


def test_a_name_shows_where_it_pointed(receipts):
    page = receipts[0]["relinked"]
    assert "Name points to different cells" in page  # Local, alone: its own card
    assert '<span>Before</span><code>cell A1 on the S sheet</code>' in page
    assert '<span>After</span><code>cell A2 on the S sheet</code>' in page
    assert "nothing" not in page.split("</style>")[-1].replace("loads nothing", "")


def test_a_pass_with_things_to_review_says_so(receipts):
    volatile, same = receipts[0]["volatile"], receipts[0]["same"]
    assert "PASS • 1 to review" in volatile and "issue" not in volatile.split("</style>")[-1]
    assert "The formula uses the same cells as before" in volatile
    assert "covers the right cells" not in volatile
    assert '<span class="pill PASS">PASS</span>' in same


def test_both_receipts_match(receipts):
    python, javascript = receipts
    if javascript is None:
        pytest.skip("node is not installed")
    for name in CASES:
        assert javascript[name] == python[name], name


def test_a_name_without_a_definition_reads_well(receipts):
    page = receipts[0]["blank-name"]
    assert "The name HPVAL, which had no definition, was deleted. No formula uses it." in page
    assert "referred to ." not in page


def _visible_text(page: str) -> str:
    """The words a reader sees: no style sheet, tags or attributes."""
    page = re.sub(r"<style>.*?</style>", "", page, flags=re.DOTALL)
    return re.sub(r"<[^>]+>", " ", page)


def test_the_page_says_report_not_receipt(receipts):
    for pages in receipts:
        for name, page in (pages or {}).items():
            assert re.search(r"<title>[A-Z]+: [^<]+ \(Attestory report\)</title>", page), name
            assert "<h1>Workbook check report</h1>" in page, name
            assert "Keep this report with the exact file" in page, name
            assert "receipt" not in _visible_text(page).lower(), name
