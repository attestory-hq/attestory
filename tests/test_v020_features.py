from pathlib import Path

import openpyxl
from typer.testing import CliRunner

runner = CliRunner()


def _build_workbook(path: Path, formula: bool = True) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = 250
    sheet["B4"] = "=SUM(B2:B3)" if formula else 428
    workbook.save(path)


