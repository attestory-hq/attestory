"""Check an edit through both public APIs."""

from attestory import ExcelEditResult, compare_workbooks, verify_excel_edit


def check_edit(original: bytes, edited: bytes, filename: str = "Model.xlsx") -> ExcelEditResult:
    """verify_excel_edit's result, once compare_workbooks agrees on the outcome."""
    result = verify_excel_edit(original, edited, filename=filename)
    outcome = compare_workbooks(original, edited, filename=filename)["outcome"]
    assert result.status == outcome, (result.status, outcome)
    return result
