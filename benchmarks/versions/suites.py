"""The benchmark's cases, by suite, each with its family and split.

- synthetic: generated planning models (generate.py), each mutated.
- fixtures:  the labelled corpus (tests/fixtures/corpus/cases.yaml), as labelled.
- injected:  the corpus's workbooks, each mutated.
- real:      pairs given in a file, with independently confirmed labels
             (private; never in the repository).

A family is one base workbook: every pair made from it lands in the same
split, so near-duplicates can't sit on both sides. Fixtures are all "dev":
they were written while developing the checks.
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import generate, recalc
from .mutations import MUTATIONS, Book

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
import corpus_workbooks

CORPUS = ROOT / "tests" / "fixtures" / "corpus" / "cases.yaml"
HELD_OUT_SHARE = 3  # in 10
# Mutations dropped because, recalculated, they changed no result they were
# meant to (counted per mutation, reported in results.json).
NO_EFFECT: dict[str, int] = {}


def _changed(baseline: bytes, candidate: bytes, check) -> bool:
    before, after = Book(baseline).values, Book(candidate).values

    def value(book, location):
        sheet, _, ref = location.rpartition("!")
        return book[sheet][ref].value if sheet in book.sheetnames else None

    return any(value(before, old) != value(after, new) for old, new in check)


@dataclass
class Case:
    id: str
    suite: str
    family: str
    split: str
    mutation: str
    category: str
    truth: str
    documented: str
    baseline: bytes = field(repr=False)
    candidate: bytes = field(repr=False)
    affected: list[str] = field(default_factory=list)
    note: str = ""


def split_of(suite: str, family: str) -> str:
    digest = int(hashlib.sha256(f"{suite}:{family}".encode()).hexdigest(), 16)
    return "heldout" if digest % 10 < HELD_OUT_SHARE else "dev"


def _mutated(suite: str, family: str, base: bytes, recalculate: bool) -> list[Case]:
    """Every mutation applied to one base. The base goes through the same
    round trip as the candidate (openpyxl, then the app's recalculation), so
    the mutation is the only difference."""
    plain = Book(base).save()
    made = []
    for mutation in MUTATIONS:
        pair = mutation.apply(base, random.Random(f"{suite}:{family}:{mutation.name}"))
        if pair is None:
            continue
        baseline = plain if pair.baseline is base else pair.baseline
        made.append((mutation, pair, baseline))
    if recalculate:
        sides = recalc.recalculate([b for _, _, b in made] + [p.candidate for _, p, _ in made if p.recalculate_candidate])
        baselines, candidates = sides[: len(made)], iter(sides[len(made):])
    cases = []
    for index, (mutation, pair, baseline) in enumerate(made):
        candidate = pair.candidate
        if recalculate:
            baseline = baselines[index]
            if pair.recalculate_candidate:
                candidate = next(candidates)
        if pair.check and recalculate and not _changed(baseline, candidate, pair.check):
            NO_EFFECT[mutation.name] = NO_EFFECT.get(mutation.name, 0) + 1
            continue
        cases.append(Case(
            id=f"{suite}/{family}/{mutation.name}", suite=suite, family=family, split=split_of(suite, family),
            mutation=mutation.name, category=mutation.category, truth=mutation.truth,
            documented=mutation.documented, baseline=baseline, candidate=candidate,
            affected=sorted(pair.affected), note=pair.note,
        ))
    return cases


def synthetic(seeds, recalculate: bool = True) -> list[Case]:
    cases = []
    for seed in seeds:
        base = generate.model(seed)
        if recalculate:
            base = recalc.recalculate([base])[0]
        cases += _mutated("synthetic", f"model-{seed}", base, recalculate)
    return cases


def fixtures() -> list[Case]:
    corpus = yaml.safe_load(CORPUS.read_text(encoding="utf-8"))
    cases = []
    for case in corpus["cases"]:
        family = case["baseline"] if isinstance(case["baseline"], str) else case["id"]
        cases.append(Case(
            id=f"fixtures/{case['id']}", suite="fixtures", family=family, split="dev",
            mutation=case["id"], category="Labelled corpus: " + case["label"],
            truth="regression" if case["label"] == "must-fail" else "legitimate",
            documented=case["expected_outcome"].lower(),
            baseline=corpus_workbooks.build(case["baseline"], corpus["workbooks"]),
            candidate=corpus_workbooks.build(case["candidate"], corpus["workbooks"]),
            note=("known issue: " + case["known_issue"]) if case.get("known_issue") else "",
        ))
    return cases


def injected(recalculate: bool = True) -> list[Case]:
    corpus = yaml.safe_load(CORPUS.read_text(encoding="utf-8"))
    cases = []
    for name in corpus["workbooks"]:
        base = corpus_workbooks.build(name, corpus["workbooks"])
        if recalculate:
            base = recalc.recalculate([base])[0]
        cases += _mutated("injected", name, base, recalculate)
    return cases


def real(path: Path) -> list[Case]:
    """Pairs listed in a JSON-lines file: {"baseline": path, "candidate": path,
    "truth": regression|legitimate|warning|unverifiable, "category": ...,
    "family": ..., "id": ...}. Only pairs whose label was confirmed
    independently of Attestory belong here."""
    cases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        cases.append(Case(
            id=f"real/{item['id']}", suite="real", family=item["family"], split=split_of("real", item["family"]),
            mutation=item.get("category", "real"), category=item.get("category", "real"), truth=item["truth"],
            documented="unknown", baseline=Path(item["baseline"]).read_bytes(),
            candidate=Path(item["candidate"]).read_bytes(), affected=item.get("affected", []),
        ))
    return cases
