"""Check an edit through the public API, and read its findings."""

from attestory import compare_workbooks


def check_edit(original: bytes, edited: bytes, filename: str = "Model.xlsx") -> dict:
    """The report compare_workbooks gives for an edit."""
    return compare_workbooks(original, edited, filename=filename)


def findings(report: dict, kind: str) -> list[dict]:
    """The findings of one kind."""
    return [finding for finding in report["findings"] if finding["kind"] == kind]


def blocking(report: dict) -> set[tuple[str, str]]:
    """(kind, location) of every finding that fails the check."""
    return {
        (finding["kind"], finding["location"])
        for finding in report["findings"]
        if finding["severity"] == "blocking"
    }


# Blocking findings that mean a check couldn't run (INCOMPLETE), not a problem.
NOT_CHECKED = {"not_calculated", "no_baseline", "rule_not_checked"}


def problems(report: dict) -> set[tuple[str, str]]:
    """(kind, location) of the blocking findings that are problems in the workbook."""
    return {(kind, location) for kind, location in blocking(report) if kind not in NOT_CHECKED}
