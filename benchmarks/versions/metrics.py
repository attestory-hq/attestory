"""The benchmark's measures, each with its numerator and denominator.

A case's verdict is compare's outcome: FAIL counts as "detected", PASS as
"not detected". INCOMPLETE (compare couldn't check something) and CRASH are
never counted as detections: they are reported apart, and the "of all"
measures count them as not detected.

Ground truth per case: regression, legitimate (a control), warning (a latent
issue that should be flagged, not failed) or unverifiable (no formula
results saved: the right verdict is INCOMPLETE).
"""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict


def ratio(numerator: int, denominator: int, what: str) -> dict:
    return {
        "value": round(numerator / denominator, 4) if denominator else None,
        "numerator": numerator, "denominator": denominator, "definition": what,
    }


def _count(records, truth, outcome=None):
    return sum(1 for r in records if r["truth"] == truth and (outcome is None or r["outcome"] == outcome))


def summary(records: list[dict]) -> dict:
    tp = _count(records, "regression", "FAIL")
    fn = _count(records, "regression", "PASS")
    fp = _count(records, "legitimate", "FAIL")
    tn = _count(records, "legitimate", "PASS")
    regressions = _count(records, "regression")
    legitimate = _count(records, "legitimate")
    known = [r for r in records if r.get("affected_known")]
    blocking = [f for r in known for f in r["findings"] if f["severity"] == "blocking" and not f["incomplete"]]
    review = [f for r in known for f in r["findings"] if f["severity"] == "review"]
    warnings = [r for r in records if r["truth"] == "warning"]
    unverifiable = [r for r in records if r["truth"] == "unverifiable"]
    outcomes = Counter(r["outcome"] for r in records)
    return {
        "cases": len(records),
        "by_truth": dict(Counter(r["truth"] for r in records)),
        "outcomes": dict(outcomes),
        "precision": ratio(tp, tp + fp, "regressions that FAIL / all FAILs among regressions and controls"),
        "recall_decided": ratio(tp, tp + fn, "regressions that FAIL / regressions that FAIL or PASS"),
        "recall_all": ratio(tp, regressions, "regressions that FAIL / all regressions (INCOMPLETE and crashes count as missed)"),
        "false_positive_rate": ratio(fp, fp + tn, "controls that FAIL / controls that FAIL or PASS"),
        "false_negative_rate": ratio(fn, tp + fn, "regressions that PASS / regressions that FAIL or PASS"),
        "false_pass_rate": ratio(fn, regressions, "regressions that PASS / all regressions"),
        "false_fail_rate": ratio(fp, legitimate, "controls that FAIL / all controls"),
        "incomplete_rate": ratio(outcomes["INCOMPLETE"], len(records), "INCOMPLETE / all cases"),
        "incomplete_regressions": ratio(_count(records, "regression", "INCOMPLETE"), regressions, "regressions INCOMPLETE / all regressions"),
        "incomplete_controls": ratio(_count(records, "legitimate", "INCOMPLETE"), legitimate, "controls INCOMPLETE / all controls"),
        "crash_rate": ratio(outcomes["CRASH"], len(records), "crashes / all cases"),
        "error_precision": ratio(
            sum(f["on_target"] for f in blocking), len(blocking),
            "errors (blocking findings, less 'not checked' ones) covering a cell the edit changed or moved / "
            "all such errors; only cases whose edited cells are known (not the labelled corpus)",
        ),
        "error_precision_with_consequences": ratio(
            sum(f["on_consequence"] for f in blocking), len(blocking),
            "as error precision, also counting errors on cells whose formulas read an edited cell (a new #REF! "
            "downstream)",
        ),
        "warning_on_target": ratio(
            sum(f["on_consequence"] for f in review), len(review),
            "warnings on an edited cell or one reading it / all warnings, cases whose edited cells are known. "
            "On target is not confirmed correct: a reviewer's relevance needs labels",
        ),
        "warning_cases_flagged": ratio(
            sum(1 for r in warnings if r["outcome"] != "FAIL" and any(f["on_target"] for f in r["findings"])),
            len(warnings), "latent-issue cases with a finding on target and no FAIL / all latent-issue cases",
        ),
        "unverifiable_incomplete": ratio(
            sum(1 for r in unverifiable if r["outcome"] == "INCOMPLETE"), len(unverifiable),
            "cases without saved results that end INCOMPLETE / all such cases",
        ),
    }


def by_mutation(records: list[dict]) -> list[dict]:
    rows = defaultdict(list)
    for r in records:
        rows[(r["category"], r["mutation"], r["truth"], r["documented"])].append(r)
    out = []
    for (category, mutation, truth, documented), items in sorted(rows.items()):
        outcomes = Counter(r["outcome"] for r in items)
        on_target = sum(1 for r in items if any(f["on_target"] for f in r["findings"]))
        out.append({
            "category": category, "mutation": mutation, "truth": truth, "documented": documented,
            "cases": len(items), **{k: outcomes.get(k, 0) for k in ("FAIL", "PASS", "INCOMPLETE", "CRASH")},
            "flagged_on_target": on_target,
        })
    return out


def by_rule(records: list[dict]) -> list[dict]:
    """Which findings catch which edits: on-target findings by rule (code) or
    kind, and the mutations they were on."""
    hits = defaultdict(lambda: {"blocking": 0, "review": 0, "mutations": Counter()})
    for r in records:
        for f in r["findings"]:
            if not f["on_target"]:
                continue
            key = f["code"] or f["kind"]
            hits[key][f["severity"]] += 1
            hits[key]["mutations"][r["mutation"]] += 1
    return [
        {"rule": key, "blocking": v["blocking"], "review": v["review"], "mutations": dict(v["mutations"].most_common())}
        for key, v in sorted(hits.items(), key=lambda kv: -(kv[1]["blocking"] + kv[1]["review"]))
    ]


def runtime(records: list[dict]) -> dict:
    audit = sorted(r["audit_s"] for r in records if "audit_s" in r)
    read = sorted(r["read_s"] for r in records if "read_s" in r)
    peaks = sorted(r["peak_bytes"] for r in records if "peak_bytes" in r)

    def stats(xs):
        if not xs:
            return None
        return {"p50": statistics.median(xs), "p95": xs[max(0, int(0.95 * len(xs)) - 1)], "max": xs[-1], "total": round(sum(xs), 3)}

    return {"read_s": stats(read), "audit_s": stats(audit), "peak_traced_bytes": stats(peaks) if peaks else None}
