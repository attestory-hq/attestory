"""The Claude for Excel skill writes change lists the checker reads (#126)."""

import importlib.util
import re
from pathlib import Path

from attestory.core import audit_files
from attestory.core.changelist import COLUMNS, MARKER

ROOT = Path(__file__).resolve().parents[1]
SKILL = (ROOT / "skills" / "claude-excel" / "SKILL.md").read_text(encoding="utf-8")
EXAMPLES = ROOT / "docs" / "examples" / "change-list"


def _examples_module():
    path = ROOT / "scripts" / "make_change_list_examples.py"
    spec = importlib.util.spec_from_file_location("make_change_list_examples", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _example_rows() -> list[list[object]]:
    """The rows of the change list table in the skill's example."""
    section = SKILL.split("## Example", 1)[1]
    lines = [line for line in section.splitlines() if line.startswith("| ")]
    header = [cell.strip() for cell in lines[0].strip("|").split("|")]
    assert header == ["ID", "Batch", "Request", "Covers", "Check", "Check cell",
                      "Expected", "Status", "Note"]
    rows = []
    for line in lines[1:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        rows.append([_value(cell) for cell in cells])
    return rows


def _value(text: str) -> object:
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return text
    return int(number) if number.is_integer() else number


def test_skill_has_frontmatter():
    match = re.match(r"^---\nname: ([a-z0-9-]+)\ndescription: (.+?)\n---\n", SKILL)
    assert match, "SKILL.md needs name and description frontmatter"
    assert len(match.group(2)) <= 1024


def test_skill_layout_matches_the_reader():
    assert "A1: `change-list v1`" in SKILL
    assert MARKER.match("change-list v1")
    headers = re.search(r"Row 2, from A2 to I2: (.+)", SKILL).group(1)
    names = re.findall(r"`([^`]+)`", headers)
    assert [name.casefold() for name in names] == list(COLUMNS)


def test_skill_names_only_known_checks():
    from attestory.core.changelist import CHECKS

    table = SKILL.split("### Choosing a check", 1)[1].split("To give one item", 1)[0]
    named = re.findall(r"^\| `([^`]+)` \|", table, re.MULTILINE)
    assert set(named) == CHECKS


def test_skill_example_is_read_and_passes(tmp_path):
    examples = _examples_module()
    book, results = examples._model(growth=0.06, tax=0.25, ebitda={}, change_list=False)
    sheet = book.create_sheet("AI change list")
    sheet["A1"] = "change-list v1"
    sheet["B1"] = "Lists the changes requested from an AI tool and what it says it did."
    for col, header in enumerate(COLUMNS, start=1):
        sheet.cell(row=2, column=col, value=header.title())
    for row, values in enumerate(_example_rows(), start=3):
        for col, value in enumerate(values, start=1):
            sheet.cell(row=row, column=col, value=value)
    edited = tmp_path / "edited.xlsx"
    edited.write_bytes(examples._with_results(book, results))

    report = audit_files(EXAMPLES / "Forecast - original.xlsx", edited)
    change_list = report.change_list
    assert [r["result"] for r in change_list["requests"]] == ["done", "done"]
    assert change_list["unrequested"] == []
    assert report.outcome == "PASS"


def test_skill_followed_on_the_example_forecast(tmp_path):
    """A three-item request done as the skill says passes all its checks."""
    import io
    import re as regex
    import zipfile

    import openpyxl

    book = openpyxl.load_workbook(EXAMPLES / "Forecast - original.xlsx")
    sheet = book.create_sheet("AI change list")
    sheet["A1"] = "change-list v1"
    for col, header in enumerate(COLUMNS, start=1):
        sheet.cell(row=2, column=col, value=header.title())
    batch = "2026-12-03 15:10"
    rows = [
        [1, batch, "Raise 2027 growth to 6%", "Inputs!B4", "equals", "Inputs!B4", 0.06],
        [2, batch, "Make EBITDA a formula for every year", "Model!C8:G8", "is formula",
         "Model!C8:G8", None],
        [2, batch, None, None, "formula contains", "Model!C8", "Inputs!$B$6"],
        [3, batch, "Include Other income in Total income", "Model!C12:G12",
         "formula contains", "Model!C12:G12", "C11"],
    ]
    for row, values in enumerate(rows, start=3):
        for col, value in enumerate(values, start=1):
            sheet.cell(row=row, column=col, value=value)
    book["Inputs"]["B4"] = 0.06
    results, revenue = {}, 0.0
    for index, col in enumerate("CDEFG"):
        book["Model"][f"{col}8"] = f"={col}5*Inputs!$B$6"
        book["Model"][f"{col}12"] = f"={col}8+{col}11"
        revenue = 1_000_000 if index == 0 else revenue * 1.06
        total = revenue * 0.2 + 25_000
        results |= {f"{col}5": revenue, f"{col}8": revenue * 0.2, f"{col}12": total,
                    f"{col}13": total * 0.25}
    for row in (3, 4, 6):
        sheet.cell(row=row, column=8, value="done")

    buffer = io.BytesIO()
    book.save(buffer)
    part = f"xl/worksheets/sheet{book.sheetnames.index('Model') + 1}.xml"
    source = zipfile.ZipFile(io.BytesIO(buffer.getvalue()))
    edited = tmp_path / "edited.xlsx"
    with zipfile.ZipFile(edited, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == part:
                text = contents.decode()
                for ref, value in results.items():
                    text = regex.sub(
                        rf'<c r="{ref}"([^>]*)>(<f>.*?</f>)(<v>.*?</v>|<v\s*/>)?</c>',
                        rf'<c r="{ref}"\1>\2<v>{value!r}</v></c>',
                        text,
                    )
                contents = text.encode()
            target.writestr(item, contents)

    report = audit_files(EXAMPLES / "Forecast - original.xlsx", edited)
    assert report.change_list["summary"] == "3 of 3 requests done."
    assert report.change_list["unrequested"] == []
    assert report.outcome == "PASS"
