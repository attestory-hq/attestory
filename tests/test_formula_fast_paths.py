"""Plain formulas (no text, quotes or spaces) are rewritten without the
tokenizer; the result must be exactly what the tokenizer path gives."""

import json
import random
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from attestory.core import align, formulas
from attestory.core.formulas import normalize_formula
from attestory.core.memo import TextCache

EDGE = [
    "=1E+5+A1", "=1.5E-3*C4", "=A1:B2:C3", "=SUM(A:A)+1:3", "=Tab1!A1*Tab.2!$B$3", "=-A1%",
    "=TRUE+A1", "=A1<>B1", "=A1>=B$2", "=INDEX(A1:B5,1,1):B5", "=SUM((A1:B2))", "=A!A1:A!B2",
    "=SUM(A1,B2)", "=_XLFN.SINGLE(A1)", "=Q4.Total+A1", "=SUM($A$2:E2)", "=XFD1048576+A1",
    "=AB+A1", "=R1C1", "=LOG10(A1)", "=A1.B2", "=+I9*0.091523", "=SUM(A1:B2)^2&C3",
]
PIECES = ["A1", "$B$2", "C$3", "$D4", "A:A", "$C:$D", "3:5", "Tab1!B2", "Tab1!B2:C9", "Rate", "10", "INF", "1_0", "NAN",
          "1.5", "2E+3", "TRUE", "XFD1048576", "Q4.Total", "AA10:AB11:AC12", "S!A1:S!A9"]
OPERATORS = ["+", "-", "*", "/", "^", "&", "=", "<>", "<=", ">", ","]
FUNCTIONS = ["SUM(", "INDEX(", "LOG10(", "IF(", "("]


def _random_formula(rng: random.Random, depth: int = 0) -> str:
    parts = []
    for i in range(rng.randint(1, 4)):
        if i:
            parts.append(rng.choice(OPERATORS))
        if rng.random() < 0.2:
            parts.append("-")
        if depth < 2 and rng.random() < 0.3:
            parts.append(rng.choice(FUNCTIONS) + _random_formula(rng, depth + 1) + ")")
        else:
            parts.append(rng.choice(PIECES) + ("%" if rng.random() < 0.05 else ""))
    return "".join(parts)


def _marker(sheet, parsed):
    return f"<{sheet}|" + ";".join(f"{kind}:{match.group(0)}" for kind, match in parsed) + ">"


def _both(monkeypatch, function, *args, **kwargs):
    fast = function(*args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(align, "_plain", lambda _: False)
        slow = function(*args, **kwargs)
    return fast, slow


@pytest.mark.parametrize("seed", range(4))
def test_plain_formulas_rewrite_as_the_tokenizer_does(monkeypatch, seed):
    rng = random.Random(seed)
    formulas = EDGE + ["=" + _random_formula(rng) for _ in range(500)]
    plain = 0
    for formula in formulas:
        norm = normalize_formula(formula) or formula[1:]
        plain += align._plain(norm)
        fast, slow = _both(monkeypatch, align._rewrite, norm, _marker)
        assert fast == slow, formula
        fast, slow = _both(monkeypatch, align.range_operands, norm)
        assert fast == slow, formula
        for col, row, absolute in ((1, 1, False), (7, 300, True)):
            fast, slow = _both(monkeypatch, align.relative_form, norm, col, row, absolute=absolute)
            assert fast == slow, formula
    assert plain > len(formulas) // 2  # the fast path is really taken


def test_lint_tokenizes_every_formula_calling_a_function_a_rule_looks_at():
    import importlib

    lint = importlib.import_module("attestory.core.lint")

    assert set(lint._APPROXIMATE) | set(lint.VOLATILE) <= lint._CALLED
    parsed = lint._Parsed()
    assert [name for name, _ in parsed.calls("=_xlfn.SUMIFS(B1:B9,A1:A9,1)+now()")] == ["SUMIFS", "NOW"]
    assert parsed.calls("=SUM(A1:A9)*2") == []  # nothing a rule looks at


def test_identical_sheets_align_to_the_identity(tmp_path, monkeypatch):
    """align_sheet skips the work for a sheet whose cells didn't change; the
    full alignment of such a sheet must be the identity (None) every time."""
    import test_js_parity

    from attestory.core import read_workbook
    from attestory.core.audit import _rows

    calls = iter(range(10**9))
    monkeypatch.setattr(align, "_contents", lambda rows: next(calls))  # never equal: full path
    files = {case[key] for case in test_js_parity._cases(tmp_path) for key in ("original", "edited") if case.get(key)}
    sheets = 0
    for file in sorted(files):
        try:
            snapshot = read_workbook(file)
        except Exception:  # noqa: BLE001, S112 - some cases are unreadable on purpose
            continue
        by_sheet: dict[str, list[dict]] = {}
        for record in _rows(snapshot):
            by_sheet.setdefault(record.get("sheet_name") or "", []).append(record)
        for rows in by_sheet.values():
            assert align.align_sheet(rows, [dict(r) for r in rows]) is None, file
            sheets += 1
    assert sheets > 100


def _brackets_in_order(formula: str) -> bool:
    depth = 0
    for char in formula:
        depth += {"(": 1, ")": -1}.get(char, 0)
        if depth < 0:
            return False
    return True


_CHAIN = re.compile(r"[A-Za-z0-9$]:\$?[A-Za-z]{1,3}\$?\d+:")


@pytest.mark.parametrize("seed", range(4))
def test_long_formula_checks_answer_as_the_simple_ones(seed):
    rng = random.Random(seed)
    for _ in range(3000):
        # Long enough (200+) for the bracket check's fast path; short ones too.
        text = "".join(rng.choice("()AB1$:x,é") for _ in range(rng.choice([rng.randint(0, 30), rng.randint(200, 400)])))
        assert formulas._parens_close_in_order(text) == _brackets_in_order(text), text
        assert formulas._has_range_chain(text) == bool(_CHAIN.search(text)), text


def test_a_text_cache_keeps_formulas_up_to_its_budget():
    cache = TextCache(budget=10)
    calls = []

    def compute(text):
        calls.append(text)
        return text.lower()

    assert cache.get("ABCD", compute) == "abcd"
    assert cache.get("EFGH", compute) == "efgh"
    assert cache.get("ABCD", compute) == "abcd"  # kept: computed once
    assert calls == ["ABCD", "EFGH"]
    cache.get("IJKL", compute)  # 12 characters: the least recently used (EFGH) goes
    assert cache.size == 8 and len(cache) == 2
    cache.get("EFGH", compute)
    assert calls == ["ABCD", "EFGH", "IJKL", "EFGH"]
    assert cache.get("A" * 11, compute) == "a" * 11  # longer than the budget: not kept
    assert cache.size <= 10
    assert cache.get(None, lambda value: "none") == "none"  # not text: computed, not kept


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_js_text_cache_keeps_formulas_up_to_its_budget(tmp_path):
    core = Path(__file__).resolve().parents[1] / "web" / "attestory-core.mjs"
    script = tmp_path / "cache.mjs"
    script.write_text(
        f'import {{TextCache}} from "{core.as_uri()}";\n'
        """const cache = new TextCache(10); const calls = [];
const compute = (text) => { calls.push(text); return text.toLowerCase(); };
const out = [cache.get("ABCD", compute), cache.get("EFGH", compute), cache.get("ABCD", compute)];
cache.get("IJKL", compute);
const afterEviction = [cache.size, cache.items.size];
cache.get("EFGH", compute);
out.push(cache.get("A".repeat(11), compute));
console.log(JSON.stringify({out, calls, afterEviction, size: cache.size, other: cache.get(null, () => "none")}));
""",
        encoding="utf-8",
    )
    run = subprocess.run(["node", str(script)], capture_output=True, text=True, check=True)
    result = json.loads(run.stdout)
    assert result["out"] == ["abcd", "efgh", "abcd", "a" * 11]
    assert result["calls"] == ["ABCD", "EFGH", "IJKL", "EFGH", "A" * 11]
    assert result["afterEviction"] == [8, 2]
    assert result["size"] <= 10 and result["other"] == "none"
