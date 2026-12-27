"""Score the labelled Sales!E2 cases independently of the lint engines."""

from __future__ import annotations

import json
from pathlib import Path

KINDS = {"ERR001": "ranges_misaligned", "ERR002": "subtotal_counted_twice"}
AMOUNTS = (100, 250, 300, 400)
TARGET = "Sales!E2"


def cases():
    return json.loads(Path(__file__).with_name("lint_cases.json").read_text(encoding="utf-8"))


def workbook(case):
    """The sales task requests North. The total task requests all four sales once."""
    cells = {"A1": "Region", "B1": "Amount", "C1": "Active", "E1": "Result", "E2": case["formula"]}
    for row, (region, amount) in enumerate(zip(("North", "South", "East", "West"), AMOUNTS, strict=True), 2):
        cells.update({f"A{row}": region, f"B{row}": amount, f"C{row}": 1})
    results = {TARGET: case["value"]}
    if "second_subtotal" in case:
        cells.update(B4=case["subtotal"], B5=AMOUNTS[2], B6=AMOUNTS[3], B7=case["second_subtotal"])
        results.update({"Sales!B4": sum(AMOUNTS[:2]), "Sales!B7": sum(AMOUNTS[2:])})
    elif "subtotal" in case:
        cells.update(A6="Total", B6=case["subtotal"])
        results["Sales!B6"] = sum(AMOUNTS)
    return {"Sales": cells}, results


def score(case, outcome, findings, error=None):
    rule = case["rule"]
    intended = sum(AMOUNTS) if "subtotal" in case else AMOUNTS[0]
    broken = case["value"] != intended
    on_target = (rule, KINDS[rule], "blocking") in findings.get(TARGET, ())
    if error or outcome not in {"FAIL", "PASS"}:
        status = "incomplete" if outcome == "INCOMPLETE" and not error else "error"
    elif broken:
        status = "miss" if outcome == "PASS" else ("hit" if on_target else "off-target")
    else:
        status = "false alarm" if outcome == "FAIL" else "clean"
    return {
        **case, "intended": intended, "broken": broken, "outcome": outcome, "status": status, "error": error,
        "findings": {loc: sorted(entries) for loc, entries in sorted(findings.items())},
    }


def measures(rows):
    hits = sum(r["status"] == "hit" for r in rows)
    regressions = sum(r["broken"] for r in rows)
    alarms = sum(r["status"] == "false alarm" for r in rows)
    return {
        "Correct": (hits + sum(r["status"] == "clean" for r in rows), len(rows)),
        "Recall": (hits, regressions),
        "Precision": (hits, sum(r["outcome"] == "FAIL" for r in rows)),
        "False alarm rate": (alarms, len(rows) - regressions),
        "Undecided": (sum(r["status"] in {"error", "incomplete"} for r in rows), len(rows)),
    }


def ratio(n, d):
    return f"{n / d:.1%} ({n}/{d})" if d else "—"


def scorecard(results, revision):
    lines = [
        "# Standalone lint benchmark", "",
        (f"Engine revision `{revision}`. Default lint rules on synthetic Sales workbooks. "
        "These cases measure known regressions and controls, not general accuracy."), "",
        "| Engine | Rule | " + " | ".join(measures([])) + " |",
        "|---|---|" + "---|" * len(measures([])),
    ]
    for engine, rows in results.items():
        for rule in ("All", *KINDS):
            group = [r for r in rows if rule == "All" or r["rule"] == rule]
            values = " | ".join(ratio(*pair) for pair in measures(group).values())
            lines.append(f"| {engine} | {rule} | {values} |")
    lines.extend(["", "## Incorrect or undecided cases", ""])
    issues = {}
    for engine, rows in results.items():
        for row in rows:
            if row["status"] not in {"hit", "clean"}:
                issues.setdefault((row["id"], row["status"]), []).append(engine)
    for (name, status), engines in issues.items():
        lines.append(f"- `{name}` — {status} ({', '.join(engines)})")
    if not issues:
        lines.append("None.")
    return "\n".join(lines) + "\n"
