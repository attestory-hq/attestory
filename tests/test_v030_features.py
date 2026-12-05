from pathlib import Path

import openpyxl
from typer.testing import CliRunner

from attestory.cli import app

runner = CliRunner()


def _write_html(
    path: Path, amount: int, customer_count: int, extra_script: bool = False
) -> None:
    additional_script = (
        '<script src="https://new-telemetry.example.org/collect.js"></script>'
        if extra_script
        else ""
    )
    path.write_text(
        f"""<!doctype html>
<html><body>
  <div class="kpi" data-kpi="ARR">${amount:,}</div>
  <table>
    <tr><th>Customer</th><th>ARR</th></tr>
    <tr><td>Acme</td><td>${customer_count:,}</td></tr>
  </table>
  <script src="https://analytics.example.net/track.js"></script>
  <img width="1" height="1" src="//pixel.example.org/view.gif">
  {additional_script}
</body></html>""",
        encoding="utf-8",
    )


def _write_workbook(path: Path, amount: int) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B4"] = amount
    workbook.save(path)


def test_demo_creates_warning_violation_and_receipt(tmp_path: Path):
    demo_dir = tmp_path / "demo"
    result = runner.invoke(app, ["demo", "--dir", str(demo_dir)])
    assert result.exit_code == 0, result.stdout
    assert "HARDCODE OVERRIDE" in result.stdout
    assert "Revenue!B4: =SUM(B2:B3) -> 412000" in result.stdout
    assert "Expected audit result: FAIL" in result.stdout
    assert "RULE VIOLATION" in result.stdout
    assert (demo_dir / ".attestory" / "rules.yaml").is_file()
    receipt_path = (
        demo_dir / ".attestory" / "reports" / "Q4_Forecast_v2_receipt.html"
    )
    assert receipt_path.is_file()
    receipt = receipt_path.read_text(encoding="utf-8")
    assert "FAIL" in receipt
    assert "Formula replaced by a typed value <span class=\"where\">• Revenue!B4</span>" in receipt
    assert "<span>Before</span><code>=SUM(B2:B3)</code>" in receipt
    assert "<span>After</span><code>412,000</code> (typed number)" in receipt
    assert "must_be_formula" in receipt
    assert "Rule broken: must_be_formula" in receipt and "Revenue!B4 must remain a formula." in receipt
    changelog = (demo_dir / ".attestory" / "changelog.md").read_text(encoding="utf-8")
    assert "HARDCODE OVERRIDE" in changelog
    assert "RULE VIOLATION" in changelog
    assert "412000" in changelog
    assert not list(demo_dir.rglob("*.pptx"))
    for output in (result.stdout, receipt, changelog):
        assert "Board_Deck" not in output
        assert "Slide 2 ARR" not in output
    assert "cross_file_check" not in receipt


