"""Running compare on every case, timed, and recording what it said."""

from __future__ import annotations

import time
import tracemalloc

# Kinds docs/JSON.md documents as making the outcome INCOMPLETE (what couldn't
# be checked), not as a mistake found.
INCOMPLETE_KINDS = {"not_calculated", "rule_not_checked", "no_baseline"}


def covered(finding: dict) -> set[str]:
    return {finding["location"], *(finding.get("locations") or [])}


def consequences(candidate: bytes, affected: set[str], limit: int = 20000) -> set[str]:
    """Cells whose formulas read an affected cell, directly or through other
    formulas, in the candidate."""
    from .mutations import Book, _boxes

    readers: dict[str, set[str]] = {}
    for ws, cell, sheet, (c1, r1, c2, r2) in _boxes(Book(candidate)):
        if (c2 - c1 + 1) * (r2 - r1 + 1) > limit:
            continue
        me = f"{ws.title}!{cell.coordinate}"
        for col in range(c1, c2 + 1):
            for row in range(r1, r2 + 1):
                readers.setdefault(f"{sheet}!{_letter(col)}{row}", set()).add(me)
    seen, todo = set(), list(affected)
    while todo:
        for reader in readers.get(todo.pop(), ()):
            if reader not in seen and reader not in affected:
                seen.add(reader)
                todo.append(reader)
    return seen


def _letter(col: int) -> str:
    from openpyxl.utils import get_column_letter

    return get_column_letter(col)


def run_case(case, memory: bool = False) -> dict:
    from attestory.core import audit, read_workbook

    record = {
        "id": case.id, "suite": case.suite, "family": case.family, "split": case.split,
        "mutation": case.mutation, "category": case.category, "truth": case.truth,
        "documented": case.documented, "affected": case.affected, "note": case.note,
        # Which cells an edit is about is known for generated mutations (and
        # given for real pairs), not for the labelled corpus.
        "affected_known": case.suite != "fixtures",
    }
    try:
        started = time.perf_counter()
        before, after = read_workbook(case.baseline), read_workbook(case.candidate)
        read = time.perf_counter()
        report = audit(before, after).to_dict()
        done = time.perf_counter()
        if memory:  # a second, traced run: tracing slows Python, so timings come from the first
            tracemalloc.start()
            audit(read_workbook(case.baseline), read_workbook(case.candidate))
            record["peak_bytes"] = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
    except Exception as error:  # noqa: BLE001 - a crash is a result
        if tracemalloc.is_tracing():
            tracemalloc.stop()
        record.update(outcome="CRASH", error=f"{type(error).__name__}: {error}"[:300], findings=[])
        return record
    affected = set(case.affected)
    following = consequences(case.candidate, affected) if affected else set()
    findings = []
    for f in report["findings"]:
        if f["severity"] == "info":
            continue
        cells = covered(f)
        findings.append({
            "kind": f["kind"], "code": f.get("code"), "severity": f["severity"], "location": f["location"],
            "cells": len(cells), "on_target": bool(cells & affected),
            "on_consequence": bool(cells & (affected | following)),
            "incomplete": f["kind"] in INCOMPLETE_KINDS,
        })
    record.update(
        outcome=report["outcome"], findings=findings,
        read_s=round(read - started, 4), audit_s=round(done - read, 4),
    )
    return record


def run_all(cases, memory: bool = False, progress=None) -> list[dict]:
    out = []
    for index, case in enumerate(cases):
        out.append(run_case(case, memory=memory))
        if progress and (index + 1) % 50 == 0:
            progress(index + 1, len(cases))
    return out
