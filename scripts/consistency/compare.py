"""Compare like-for-like reports, then check the desktop user's active findings separately."""

import json
from collections import Counter

from attestory.core.receipt import no_formulas

CHANNELS = ("cli", "web", "desktop")


def shown_verdict(report):
    """The verdict the web page displays: a values-only pass is labelled
    No formulas to check instead of PASS."""
    return "NO FORMULAS TO CHECK" if no_formulas(report) else report["outcome"]


def indexed(items):
    return Counter(json.dumps(f, sort_keys=True, ensure_ascii=False) for f in items)


def identity(f):
    return f"{f.get('code') or f['kind']} {f['location']}"


def diff_findings(left, right):
    a, b = indexed(left), indexed(right)
    diff = []
    for side, delta in [("CLI", a - b), ("Other", b - a)]:
        for raw in delta.elements():
            f = json.loads(raw)
            diff.append(
                f"{side} · {identity(f)} · {f['severity']} · {f.get('explanation', '')}"
            )
    return diff


def analyze(row):
    issues, notes = [], []
    compare = row["mode"] == "compare"
    versions = row["versions"]
    expected = versions[-1]
    hashes = [v["sha256"] for v in versions]
    for k in CHANNELS:
        source = row[k]
        if "error" in source:
            issues.append(f"{k} could not finish · {source['error']}")
            continue
        r = source["report"]
        if [r.get("baseline_sha256"), r["candidate_sha256"]] != [
            hashes[0] if compare else None,
            hashes[-1],
        ]:
            issues.append(f"{k} checked different input bytes")
        if k == "cli" and source["exit"] != {"PASS": 0, "FAIL": 1, "INCOMPLETE": 3}.get(
            r["outcome"]
        ):
            issues.append("CLI exit code disagrees with verdict")
        if k == "web" and (
            source["visible"] != shown_verdict(r) or source["digests"] != hashes
        ):
            issues.append("Web displayed a different verdict or workbook hash")
        if r["outcome"] == "INCOMPLETE" or any(
            c["status"] == "incomplete" for c in r["checks"]
        ):
            issues.append(f"{k} did not finish all checks")
        if not compare:
            found = sorted(
                identity(f) for f in r["findings"] if f["severity"] == "blocking"
            )
            if found != sorted(expected["blocking"]):
                issues.append(
                    f"{k} blocking findings · expected {expected['blocking']}, got {found}"
                )
            if r["outcome"] != ("FAIL" if expected["blocking"] else "PASS"):
                issues.append(f"{k} unexpected lint verdict")
        elif expected["required"] and expected["required"] not in [
            f"{f['kind']} {f['location']}" for f in r["findings"]
        ]:
            issues.append(f"{k} missing comparison evidence · {expected['required']}")
        if compare:
            for level, wanted in expected["comparison"].items():
                got = sorted(
                    f"{f['kind']} {f['location']}"
                    for f in r["findings"]
                    if f["severity"] == level
                )
                if got != wanted:
                    issues.append(f"{k} {level} · expected {wanted}, got {got}")
            if r["outcome"] != (
                "FAIL" if expected["comparison"]["blocking"] else "PASS"
            ):
                issues.append(f"{k} unexpected comparison verdict")
        if k == "cli" or "error" in row["cli"]:
            continue
        a = row["cli"]["report"]
        combined = compare and k == "desktop"
        for field in [
            "outcome",
            "direct_edits",
            "headline",
            "calculated_results",
            "not_inspected",
        ]:
            if a.get(field) != r.get(field):
                if (
                    combined
                    and field == "not_inspected"
                    and set(a[field]) <= set(r[field])
                ):
                    notes.append(
                        "Desktop includes coverage limits from its additional lint pass."
                    )
                else:
                    issues.append(f"CLI and {k} differ on {field}")
        findings = r["findings"]
        if combined:
            # The desktop app adds a lint note to pre-existing errors.
            carried = set(versions[0]["blocking"]) & set(expected["blocking"])
            extras = [
                f
                for f in findings
                if f["severity"] == "info"
                and identity(f) in carried
                and f["explanation"].endswith(
                    "It was already there at the previous check."
                )
            ]
            if extras:
                notes.append("Desktop includes a note about a pre-existing error.")
                findings = [f for f in findings if f not in extras]
        delta = diff_findings(a["findings"], findings)
        if delta:
            issues.append(
                f"CLI and {k} have different findings or wording · " + " / ".join(delta)
            )
        ac, bc = indexed(a["checks"]), indexed(r["checks"])
        if ac != bc:
            if combined and not ac - bc:
                notes.append(
                    f"Desktop ran {sum((bc - ac).values())} additional checks."
                )
            else:
                issues.append(f"CLI and {k} disagree on check coverage or status")
    if "error" not in row["desktop"]:
        d = row["desktop"]
        items = d["items"]
        if set(d["sections"]) != {i["section"] for i in items}:
            issues.append("Desktop did not render every review section")
        # The desktop verdict is the saved workbook's state (as `attestory lint`
        # gives it) plus anything the save broke (as `attestory compare` gives
        # it); its comparison verdict alone is the full report's.
        broke = compare and bool(expected["comparison"]["blocking"])
        state = "FAIL" if expected["blocking"] or broke else "PASS"
        if d["status"]["outcome"] != state:
            issues.append(
                f"Desktop review shows {d['status']['outcome']}; the saved workbook and the save give {state}."
            )
        if d["status"].get("comparedOutcome", d["status"]["outcome"]) != d["report"]["outcome"]:
            issues.append(
                f"Desktop comparison shows {d['status'].get('comparedOutcome')} while the full report shows {d['report']['outcome']}."
            )
        if "report" in row["cli"]:

            def counts(values):
                return Counter(
                    (x["location"], x["severity"])
                    for x in values
                    if x.get("severity") in ("blocking", "review")
                )

            shown = counts([i for i in items if i["section"] in ("new", "existing")])
            reference = counts(row["cli"]["report"]["findings"])
            if shown != reference:
                fresh = counts([i for i in items if i["section"] == "new"])
                if compare and fresh == reference:
                    notes.append(
                        "Desktop also counts issues carried over from the previous save."
                    )
                else:
                    issues.append(
                        f"Active findings by cell differ · CLI {sum(reference.values())} · desktop {sum(shown.values())}"
                    )
        if compare:
            prior = set(versions[0]["blocking"])
            live = set(expected["blocking"])
            for f in live | prior:
                section = (
                    "resolved" if f not in live else "existing" if f in prior else "new"
                )
                if not any(i["section"] == section and identity(i) == f for i in items):
                    issues.append(f"Desktop expected {section} · {f}")
            if any(i["section"] == "resolved" for i in items):
                notes.append("Desktop lists resolved findings separately.")
        else:
            shown = sorted(
                identity(i) for i in items if i.get("severity") == "blocking"
            )
            if shown != sorted(expected["blocking"]):
                issues.append("Desktop active errors differ from the fixture")
    policy = any(
        not n.startswith(("Desktop ran ", "Desktop includes coverage")) for n in notes
    )
    return {
        "issues": issues,
        "notes": notes,
        "state": "difference" if issues else "policy" if policy else "match",
    }
