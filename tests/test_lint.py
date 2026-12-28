"""attestory.core.lint: each rule finds its mistake, and stays quiet on the
look-alikes that are fine in a sound model."""

import io
import json
import time

import openpyxl
import pytest
from openpyxl.worksheet.formula import ArrayFormula
from typer.testing import CliRunner

from attestory.cli import app
from attestory.core import read_workbook
from attestory.core.lint import RULE_CODES, UnknownRuleError, lint, selected_rules


def _bytes(build) -> bytes:
    """The workbook a test builds, as .xlsx bytes. openpyxl saves no formula
    results; a build that needs them (rules reading what a formula shows)
    sets ``book.results = {"Model!B2": 0, ...}``, and they're written as
    Excel saves them: numbers as they are, text as t="str", errors as t="e"."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Model"
    build(book, sheet)
    buffer = io.BytesIO()
    book.save(buffer)
    results = getattr(book, "results", None)
    return _with_results(buffer.getvalue(), book.sheetnames, results) if results else buffer.getvalue()


def _with_results(data: bytes, sheets: list[str], results: dict) -> bytes:
    import re
    import zipfile
    from xml.sax.saxutils import escape

    by_part = {}
    for location, value in results.items():
        sheet, _, ref = location.rpartition("!")
        by_part.setdefault(f"xl/worksheets/sheet{sheets.index(sheet) + 1}.xml", {})[ref] = value
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            for ref, value in by_part.get(item.filename, {}).items():
                if isinstance(value, str) and value.startswith("#"):
                    kind, text = ' t="e"', value
                elif isinstance(value, str):
                    kind, text = ' t="str"', escape(value)
                else:
                    kind, text = "", repr(value)
                contents, found = re.subn(
                    rf'<c r="{ref}"([^>]*)>(<f>.*?</f>)(?:<v>.*?</v>|<v\s*/>)?</c>'.encode(),
                    lambda m, kind=kind, text=text, ref=ref: (
                        f'<c r="{ref}"'.encode() + re.sub(rb'\s*t="[^"]*"', b"", m.group(1))
                        + kind.encode() + b">" + m.group(2) + f"<v>{text}</v></c>".encode()
                    ),
                    contents,
                )
                assert found == 1, f"no formula at {ref} to give a result"
            target.writestr(item, contents)
    return out.getvalue()


def _snapshot(build):
    return read_workbook(_bytes(build))


def _found(build, code, **options):
    report = lint(_snapshot(build), select=[code], **options)
    return [(f.code, f.kind, f.location) for f in report.findings]


def _column(sheet, col, values, start=2):
    for i, value in enumerate(values):
        sheet[f"{col}{start + i}"] = value


# ------------------------------------------------------------------ selection


def test_default_rules_leave_out_the_noisy_ones():
    assert selected_rules() == [
        "ERR001", "ERR002", "ERR004", "ERR005", "ERR006", "ERR007", "ERR009", "STR001", "REF001", "CALC001",
    ]
    assert selected_rules(select=["ALL"]) == list(RULE_CODES)
    assert "STR002" in selected_rules(select=["STR002"])  # experimental: on when asked for
    assert selected_rules(select=["ERR"], ignore=["ERR003", "err006"]) == [
        "ERR001", "ERR002", "ERR004", "ERR005", "ERR007", "ERR008", "ERR009"
    ]
    assert selected_rules(ignore=["STR"]) == [
        "ERR001", "ERR002", "ERR004", "ERR005", "ERR006", "ERR007", "ERR009", "REF001", "CALC001"
    ]
    with pytest.raises(UnknownRuleError):
        selected_rules(select=["XYZ9"])


def test_a_sound_workbook_passes_every_rule():
    def build(book, s):
        s["A1"], s["B1"], s["C1"] = "Region", "Q1", "Q2"
        _column(s, "A", ["North", "South", "West"])
        _column(s, "B", [100, 200, 300])
        _column(s, "C", ["=B2*(1+Inputs!$B$1)", "=B3*(1+Inputs!$B$1)", "=B4*(1+Inputs!$B$1)"])
        s["B5"], s["C5"] = "=SUM(B2:B4)", "=SUM(C2:C4)"
        s["E2"] = '=SUMIFS(B2:B4,A2:A4,"North")'
        s["E3"] = "=INDEX(C2:C4,MATCH(\"West\",A2:A4,0))"
        s["E4"] = "=VLOOKUP(\"South\",A2:C4,2,FALSE)"
        inputs = book.create_sheet("Inputs")
        inputs["A1"], inputs["B1"] = "Growth", 0.05

    # openpyxl saves no results: CALC001 has its own tests.
    report = lint(_snapshot(build), select=["ALL"], ignore=["PERF001", "CALC001"])
    assert report.findings == []
    assert report.outcome == "PASS"
    assert report.headline == (
        "No finding reached the failure threshold across the 16 rules that ran; "
        "warnings or advisories may still appear."
    )
    assert report.baseline_sha256 is None


# ------------------------------------------------------------------ levels and coverage


def _levels(book, s):
    _column(s, "A", [2, 3, 4, 5])
    _column(s, "B", [20, 30, 40, 50])
    s["B6"], s["B7"] = "=SUM(B2:B5)", "=SUM(B2:B6)"  # ERR002: an error
    _column(s, "C", ["=B2*2", "=B3*2", "=B4*3", "=B5*2"])  # STR001: a warning
    s["D2"] = "=TODAY()"  # PERF001: an advisory


def test_reports_name_each_level_in_words_and_count_them(tmp_path):
    from attestory.core.receipt import receipt_body  # the HTML report's body

    path = tmp_path / "levels.xlsx"
    path.write_bytes(_bytes(_levels))
    result = CliRunner().invoke(app, ["lint", str(path), "--select", "ERR002,STR001,PERF001"])
    text = " ".join(result.output.split())
    assert "1 error, 1 warning, 1 advisory" in text
    assert "ERROR ERR002 Model!B7" in text and "WARNING STR001 Model!C4" in text
    assert "ADVISORY PERF001 Model!D2" in text
    assert "Checked: 1 sheet, 7 formulas, 3 rules. 7 formulas have no saved result." in text
    report = lint(_snapshot(_levels), select=["ERR002", "STR001", "PERF001"]).to_dict()
    html = receipt_body(report)
    for name in ("error", "warning"):
        assert f">{name}</span>" in html  # the level in words, not only colour
    assert "<b>1</b> advisory" in html and "Advisories (1)" in html


def test_coverage_is_counted_from_the_workbook_whatever_the_rules():
    snapshot = _snapshot(_levels)
    every = lint(snapshot, select=["ALL"]).coverage
    one = lint(snapshot, select=["REF001"]).coverage  # finds nothing here
    for key in ("sheets", "formulas", "formulas_without_saved_result"):
        assert every[key] == one[key]
    assert one == {"sheets": 1, "formulas": 7, "formulas_without_saved_result": 7,
                   "rules_run": ["REF001"], "rules_stopped": []}
    stopped = lint(snapshot, select=["ERR002", "REF001"], time_limit=0).coverage
    assert stopped["rules_stopped"] == ["ERR002", "REF001"] and stopped["rules_run"] == []


# ------------------------------------------------------------------ failure thresholds


def _warning_and_advisory(book, s):
    _column(s, "B", [20, 30, 40, 50])
    _column(s, "C", ["=B2*2", "=B3*2", "=B4*3", "=B5*2"])  # STR001: a warning
    s["D2"] = "=TODAY()"  # PERF001: an advisory


@pytest.mark.parametrize(("fail_on", "outcome", "exit_code"), [
    ("error", "PASS", 0), ("warning", "FAIL", 1), ("advisory", "FAIL", 1),
])
def test_fail_on_sets_the_lowest_level_that_fails(tmp_path, fail_on, outcome, exit_code):
    from attestory import lint_workbook

    path = tmp_path / "w.xlsx"
    path.write_bytes(_bytes(_warning_and_advisory))
    report = lint_workbook(path, select="STR001,PERF001", fail_on=fail_on)
    assert report["outcome"] == outcome
    result = runner.invoke(app, ["lint", str(path), "--select", "STR001,PERF001", "--fail-on", fail_on])
    assert result.exit_code == exit_code
    # Advisory alone fails only at the lowest threshold.
    alone = lint_workbook(path, select="PERF001", fail_on=fail_on)["outcome"]
    assert alone == ("FAIL" if fail_on == "advisory" else "PASS")


def test_an_error_fails_at_every_threshold():
    snapshot = _snapshot(_levels)
    for fail_on in ("error", "warning", "advisory"):
        assert lint(snapshot, select=["ERR002", "STR001"], fail_on=fail_on).outcome == "FAIL"


def test_no_threshold_turns_an_unfinished_check_into_a_pass():
    snapshot = _snapshot(_warning_and_advisory)
    # ERR002 is required whatever the threshold; STR001 counts from "warning" down.
    assert lint(snapshot, select=["ERR002"], time_limit=0).outcome == "INCOMPLETE"
    assert lint(snapshot, select=["STR001"], time_limit=0).outcome == "PASS"  # doesn't count at "error"
    for fail_on in ("warning", "advisory"):
        report = lint(snapshot, select=["STR001", "ERR002"], time_limit=0, fail_on=fail_on)
        assert report.outcome == "INCOMPLETE"
        assert all(c.required and c.status == "incomplete" for c in report.checks)


def test_fail_on_from_settings_and_the_command_line(tmp_path, monkeypatch):
    path = tmp_path / "w.xlsx"
    path.write_bytes(_bytes(_warning_and_advisory))
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".attestory.toml").write_text('[lint]\nselect = ["STR001"]\nfail_on = "warning"\n')
    assert runner.invoke(app, ["lint", str(path)]).exit_code == 1
    assert runner.invoke(app, ["lint", str(path), "--fail-on", "error"]).exit_code == 0  # the command line wins
    (tmp_path / ".attestory.toml").write_text('[lint]\nfail_on = "severe"\n')
    result = runner.invoke(app, ["lint", str(path)])
    assert result.exit_code == 2 and "fail_on" in result.output


def test_an_unknown_threshold_is_refused():
    from attestory import lint_workbook

    with pytest.raises(ValueError, match="fail_on"):
        lint(_snapshot(_levels), fail_on="severe")
    with pytest.raises(ValueError, match="fail_on"):
        lint_workbook(_bytes(_levels), fail_on="severe")
    result = runner.invoke(app, ["lint", "missing.xlsx", "--fail-on", "severe"])
    assert result.exit_code == 2


def test_coverage_findings_never_fail_at_any_threshold():
    def build(book, s):
        _column(s, "B", [1, 2, 3])
        s["B5"] = "=SUM(B1:B3)"  # openpyxl saves no result: CALC001

    snapshot = _snapshot(build)
    for fail_on in ("error", "warning", "advisory"):
        report = lint(snapshot, select=["CALC001"], fail_on=fail_on)
        assert [(f.code, f.severity) for f in report.findings] == [("CALC001", "info")]
        assert report.outcome == "PASS"
        assert report.coverage["formulas_without_saved_result"] == 1
        assert [(c.status, c.required) for c in report.checks] == [("passed", False)]


def test_advisory_rules_report_info():
    from attestory.core.lint import RULE_BY_CODE

    for code in ("ERR003", "STR004", "PERF001", "PERF002", "COMP001", "CALC001"):
        assert RULE_BY_CODE[code].severities == ("info",), code


# ------------------------------------------------------------------ ERR001


def test_index_match_identity_wrappers_and_position_adjustments():
    def build(book, s):
        _column(s, "A", ["North", "South", "East", "West"])
        _column(s, "B", [100, 250, 300, 400])
        s["B1"] = "Amount"
        match = 'MATCH("North",A2:A4,0)'
        for i, position in enumerate((f"({match})", f"(({match}))", f"+{match}", f"(+({match}))"), 2):
            s[f"E{i}"] = f"=INDEX(B3:B5,{position})"
        s["E6"] = f"=INDEX(B3:B5,{match}+(0))"
        s["E7"] = f"=INDEX(B1:B4,{match}+1)"
        s["E8"] = f"=INDEX(B2:B4,({match}))"
        s["E9"] = f"=INDEX(B1:B4,({match}+(1)))"
        s["E10"] = f"=INDEX(B1:B4,{match}+(1))"

    assert _found(build, "ERR001") == [("ERR001", "ranges_misaligned", f"Model!E{i}") for i in range(2, 7)]


def test_known_pairs_survive_dynamic_criteria():
    def build(book, s):
        _column(s, "A", ["North", "South", "East", "West"])
        _column(s, "B", [100, 250, 300, 400])
        _column(s, "C", [1, 1, 1])
        s["E2"] = '=SUMIFS(B3:B5,A2:A4,"North",OFFSET(C2,0,0,3,1),1)'
        s["E3"] = '=SUMIFS(B3:B5,OFFSET(C2,0,0,3,1),1,A2:A4,"North")'
        s["E4"] = '=SUMIFS(B2:B4,A2:A4,"North",OFFSET(C2,0,0,3,1),1)'
        s["E5"] = '=SUMIF(A2:A4,"North",OFFSET(B3,0,0,3,1))'
        s["E6"] = '=SUMIFS(OFFSET(B3,0,0,3,1),A2:A4,"North",C2:C4,1)'

    assert _found(build, "ERR001") == [("ERR001", "ranges_misaligned", f"Model!E{i}") for i in (2, 3)]


def test_err001_copies_of_one_misaligned_formula_are_one_finding():
    def build(book, s):
        _column(s, "A", ["a", "b", "c", "d"])
        for col in "BCDEF":
            _column(s, col, [1, 2, 3, 4])
            s[f"{col}8"] = f'=SUMIF($A$2:$A$5,"a",{col}3:{col}6)'  # copied across, one row off
        s["G8"] = '=SUMIF($A$2:$A$5,"a",G4:G7)'  # two rows off: another finding

    report = lint(_snapshot(build), select=["ERR001"])
    assert [(f.location, f.locations) for f in report.findings] == [
        ("Model!B8", ["Model!B8", "Model!C8", "Model!D8", "Model!E8", "Model!F8"]),
        ("Model!G8", None),
    ]
    assert report.findings[0].explanation.startswith(
        "5 formulas on the Model sheet (B8, C8, D8, E8, F8) are built the same way; B8 has the "
        'formula =SUMIF($A$2:$A$5,"a",B3:B6). SUMIF pairs'
    )


def test_err001_conditional_sum_ranges_that_start_on_different_rows():
    def build(book, s):
        _column(s, "A", ["a", "b", "c", "d"])
        _column(s, "B", [1, 2, 3, 4])
        s["D2"] = '=SUMIFS(B3:B5,A2:A4,"a")'  # same size, one row apart: wrong, silently
        s["D3"] = '=SUMIF(A2:A5,"a",B3:B6)'  # offset by a row
        s["D8"] = '=SUMIF(A2:A5,"a",B2:B4)'  # SUMIF resizes from B2: still lined up
        s["D4"] = '=COUNTIFS(A2:A5,"a",B2:B5,">1")'  # fine
        s["D5"] = '=SUMIFS(B2:B5,A2:A5,"a",A2:A5,"<>b")'  # fine
        s["D6"] = '=SUMIF(A2:A5,"a")'  # no sum range: fine
        s["D7"] = '=SUMIFS(Data,A2:A5,"a")'  # a name: can't tell, skipped

    found = _found(build, "ERR001")
    assert found == [("ERR001", "ranges_misaligned", "Model!D2"), ("ERR001", "ranges_misaligned", "Model!D3")]
    report = lint(_snapshot(build), select=["ERR001"])
    first = report.findings[0]
    assert first.function == "SUMIFS" and first.detail == "start 1 row apart"
    assert "B3:B5 with A2:A4" in first.explanation and report.outcome == "FAIL"


def test_err001_index_match_over_ranges_that_dont_line_up():
    def build(book, s):
        _column(s, "A", ["a", "b", "c"])
        _column(s, "B", [1, 2, 3])
        s["D2"] = '=INDEX(B3:B5,MATCH("a",A2:A4,0))'
        s["D3"] = '=INDEX(B2:B4,MATCH("a",A2:A4,0))'  # fine
        s["D4"] = '=INDEX(A2:B4,MATCH("a",A2:A4,0),2)'  # a table: fine
        s["D5"] = '=INDEX(B2:B4,MATCH("a",A2:A4,0)+1)'  # not exactly MATCH: skipped

    assert _found(build, "ERR001") == [("ERR001", "ranges_misaligned", "Model!D2")]


def _separate_blocks(formula, sheet="Model", at="D2", amounts_on=None, amounts_at=10, result=None):
    """The layout of #267-#271: regions in A2:A4, their amounts in a block of
    their own lower down (on another sheet when ``amounts_on``), and the
    formula's saved ``result`` if given."""

    def build(book, s):
        s.title = sheet
        _column(s, "A", ["North", "South", "East"])
        data = book.create_sheet(amounts_on) if amounts_on else s
        _column(data, "B", [100, 250, 300], start=amounts_at)
        s[at] = formula
        if result is not None:
            book.results = {f"{sheet}!{at}": result}

    return build


SEPARATE_BLOCKS = {
    "267_sumifs": _separate_blocks('=SUMIFS(B10:B12,A2:A4,"*")', sheet="Sheet"),
    "268_sumifs_other_sheet": _separate_blocks(
        '=SUMIFS(Data!B10:B12,A2:A4,"North")', sheet="Lookup", amounts_on="Data"
    ),
    "269_index_match": _separate_blocks('=INDEX(B10:B12,MATCH("North",A2:A4,0))', sheet="Sheet"),
    "270_averageifs": _separate_blocks('=AVERAGEIFS(B20:B22,A2:A4,"North")', "Main", "Z1", amounts_at=20),
    "271_countifs": _separate_blocks('=COUNTIFS(A2:A4,"North",B20:B22,">0")', "Main", "Z1", amounts_at=20),
}


@pytest.mark.parametrize("name", SEPARATE_BLOCKS)
def test_err001_leaves_ranges_on_separate_rows_alone(name):
    report = lint(_snapshot(SEPARATE_BLOCKS[name]))
    assert [f.code for f in report.findings if f.code == "ERR001"] == []
    assert report.outcome == "PASS"


def test_compare_passes_a_sum_rewritten_over_ranges_on_separate_rows():
    # #267: the same total, now by region. Nothing broke.
    import attestory

    before = _bytes(_separate_blocks("=SUM(B10:B12)", sheet="Sheet", result=650))
    after = _bytes(_separate_blocks('=SUMIFS(B10:B12,A2:A4,"*")', sheet="Sheet", result=650))
    report = attestory.compare_workbooks(before, after)
    assert not [f for f in report["findings"] if f["kind"] == "ranges_misaligned"]
    assert report["outcome"] == "PASS"


# Each formula goes in F2 of the same small sheet: criteria A2:A4 = 3, 1, 2 and
# amounts B2:B5 = 30, 10, 20, 40, and the same across rows 7 and 8. Expected:
# None, or the finding's (detail, direction), where the second range lies
# from the first.
ERR001_EXAMPLES = {
    "lowercase_anchor": ("=SUMIF(A2:A4,1,b3)", ("start 1 row apart", "below")),
    "lowercase": ("=SUMIFS(b3:b5,a2:a4,1)", ("start 1 row apart", "above")),
    "mixed_case": ("=SUMIFS(B3:b5,A2:A4,1)", ("start 1 row apart", "above")),
    "lowercase_absolute": ("=SUMIFS($b$3:$b$5,$a$2:$a$4,1)", ("start 1 row apart", "above")),
    "lowercase_sheet": ("=SUMIFS(Model!b3:b5,Model!a2:a4,1)", ("start 1 row apart", "above")),
    "lowercase_aligned": ("=SUMIFS(b2:b4,A2:A4,1)", None),
    # SUMIF and AVERAGEIF read their sum range from its top-left cell, as many
    # cells as the criteria range: B2 means B2:B4 (selects 10), B3 means B3:B5
    # (selects 20).
    "sumif_anchor_same_start": ("=SUMIF(A2:A4,1,B2)", None),
    "sumif_anchor_one_row_below": ("=SUMIF(A2:A4,1,B3)", ("start 1 row apart", "below")),
    "averageif_anchor_one_row_below": ("=AVERAGEIF(A2:A4,1,B3)", ("start 1 row apart", "below")),
    "sumif_anchor_across_same_start": ("=SUMIF(A7:C7,1,A8)", None),
    "sumif_anchor_across_one_column_right": ("=SUMIF(A7:C7,1,B8)", ("start 1 column apart", "right")),
    "sumif_block_sum_range_resized": ("=SUMIF(A2:A4,1,B3:C4)", ("start 1 row apart", "below")),
    "sumif_shorter_sum_range_same_start": ("=SUMIF(A2:A4,1,B2:B3)", None),
    "sumifs_single_cell_not_resized": ("=SUMIFS(B3,A2:A4,1)", None),  # SUMIFS shows #VALUE!
    "sumif_name_skipped": ("=SUMIF(A2:A4,1,Amounts)", None),
    # Parentheses around a plain reference change nothing.
    "sumifs_one_row_below": ("=SUMIFS(B3:B5,A2:A4,1)", ("start 1 row apart", "above")),
    "sumifs_parenthesized_one_row_below": ("=SUMIFS((B3:B5),A2:A4,1)", ("start 1 row apart", "above")),
    "sumifs_parenthesized_same_start": ("=SUMIFS((B2:B4),A2:A4,1)", None),
    "sumifs_doubly_parenthesized": ("=SUMIFS(((B3:B5)),A2:A4,1)", ("start 1 row apart", "above")),
    "sumifs_parenthesized_criteria_range": ("=SUMIFS(B3:B5,(A2:A4),1)", ("start 1 row apart", "above")),
    "sumif_parenthesized_anchor": ("=SUMIF(A2:A4,1,(B3))", ("start 1 row apart", "below")),
    "sumifs_parenthesized_quoted_sheet": (
        "=SUMIFS(('Q (1)'!B3:B5),'Q (1)'!A2:A4,1)", ("start 1 row apart", "above"),
    ),
    # ...but they don't make an expression, a union or a function call a range.
    "sumifs_arithmetic_skipped": ("=SUMIFS((B3:B5)*1,A2:A4,1)", None),
    "sumifs_two_groups_skipped": ("=SUMIFS((B3:B5)+(B3:B5),A2:A4,1)", None),
    "sumifs_union_skipped": ("=SUMIFS((B3:B5,C3:C5),A2:A4,1)", None),
    "sumifs_function_call_skipped": ("=SUMIFS((OFFSET(B2,1,0,3,1)),A2:A4,1)", None),
    # Only ranges that share a row are compared: ranges on separate rows are a
    # table laid out apart on purpose (#267-#271), not a slip.
    "sumifs_sharing_one_row": ("=SUMIFS(B4:B6,A2:A4,1)", ("start 2 rows apart", "above")),
    "sumifs_on_the_next_rows": ("=SUMIFS(B5:B7,A2:A4,1)", None),
    "sumifs_separate_rows": ("=SUMIFS(B10:B12,A2:A4,1)", None),
    "sumifs_separate_rows_above": ("=SUMIFS(B2:B4,A10:A12,1)", None),
    "averageifs_separate_rows": ("=AVERAGEIFS(B20:B22,A2:A4,1)", None),
    "countifs_separate_rows": ('=COUNTIFS(A2:A4,1,B20:B22,">0")', None),
    "index_match_separate_rows": ("=INDEX(B10:B12,MATCH(1,A2:A4,0))", None),
    "sumif_anchor_separate_rows": ("=SUMIF(A2:A4,1,B10)", None),
    "sumif_anchor_across_separate_columns": ("=SUMIF(A7:C7,1,E8)", None),
    "sumif_anchor_across_sharing_a_column": ("=SUMIF(A7:C7,1,C8)", ("start 2 columns apart", "right")),
    # ...but a sum range written at another size isn't a layout: SUMIF reads
    # it at the criteria's size, as a copy that went wrong does (B$2:D13 with
    # B8:B13).
    "sumif_separate_rows_written_longer": ("=SUMIF(A2:A4,1,B10:B13)", ("start 8 rows apart", "below")),
    # One criterion apart doesn't hide another that's a row out.
    "sumifs_one_out_one_apart": ("=SUMIFS(B3:B5,A2:A4,1,C20:C22,1)", ("start 1 row apart", "above")),
    # Another sheet's rows are compared by number, like this sheet's: a sheet
    # laid out like this one, read a row out, is still reported.
    "sumifs_other_sheet_one_row_below": ("=SUMIFS('Q (1)'!B3:B5,A2:A4,1)", ("start 1 row apart", "above")),
    "sumifs_other_sheet_separate_rows": ("=SUMIFS('Q (1)'!B10:B12,A2:A4,1)", None),
    # XLOOKUP returns the value on the row where it finds the key: its lookup
    # and return ranges line up row by row. The return range may be a table.
    # An offset is reported where one range is fixed with $ and the other
    # moved with a copy of the formula; both fixed alike, a label one row from
    # its value is as often meant as not.
    "xlookup_one_row_below": ("=_xlfn.XLOOKUP(1,$A$2:$A$4,B3:B5)", ("start 1 row apart", "below")),
    "xlookup_fixed_return_moved_lookup": ("=_xlfn.XLOOKUP(1,A3:A5,$B$2:$B$4)", ("start 1 row apart", "above")),
    "xlookup_one_row_below_both_free": ("=_xlfn.XLOOKUP(1,A2:A4,B3:B5)", None),
    "xlookup_one_row_below_both_fixed": ("=_xlfn.XLOOKUP(1,$A$2:$A$4,$B$3:$B$5)", None),
    "xlookup_columns_fixed_rows_free": ("=_xlfn.XLOOKUP(1,$A$2:$A$4,$B3:$B5)", ("start 1 row apart", "below")),
    "xlookup_aligned": ("=_xlfn.XLOOKUP(1,$A$2:$A$4,B2:B4)", None),
    "xlookup_table_one_row_below": ("=_xlfn.XLOOKUP(1,$A$2:$A$4,B3:C5)", ("start 1 row apart", "below")),
    "xlookup_table_aligned": ("=_xlfn.XLOOKUP(1,$A$2:$A$4,B2:C4)", None),
    "xlookup_across_one_column_right": ("=_xlfn.XLOOKUP(1,$A$7:$C$7,B8:D8)", ("start 1 column apart", "right")),
    "xlookup_other_sheet_one_row_below": (
        "=_xlfn.XLOOKUP(1,'Q (1)'!$A$2:$A$4,'Q (1)'!B3:B5)", ("start 1 row apart", "below"),
    ),
    "xlookup_separate_rows": ("=_xlfn.XLOOKUP(1,$A$2:$A$4,B10:B12)", None),
    "xlookup_table_separate_rows": ("=_xlfn.XLOOKUP(1,$A$2:$A$4,B10:C12)", None),
    "xlookup_other_length": ("=_xlfn.XLOOKUP(1,$A$2:$A$4,B3:B9)", None),  # Excel shows #VALUE!
    # FILTER keeps the rows of its array whose test is true: ranges the test
    # reads row by row line up with the array.
    "filter_test_one_row_below": ("=SUM(_xlfn._xlws.FILTER($B$2:$B$4,A3:A5=1))", ("start 1 row apart", "below")),
    "filter_test_one_row_below_both_free": ("=SUM(_xlfn._xlws.FILTER(B2:B4,A3:A5=1))", None),
    "filter_aligned": ("=SUM(_xlfn._xlws.FILTER($B$2:$B$4,A2:A4=1))", None),
    "filter_second_test_out": (
        "=SUM(_xlfn._xlws.FILTER($B$2:$B$4,($A$2:$A$4>0)*(C3:C5>10)))", ("start 1 row apart", "below"),
    ),
    "filter_table_test_one_row_above": (
        "=ROWS(_xlfn._xlws.FILTER(B3:C5,$A$2:$A$4=1))", ("start 1 row apart", "above"),
    ),
    # A column compared with its own next or previous row is deliberate, even
    # when the array is fixed and the test isn't: the rows that grew on the one
    # before, the row before an aligned lookup...
    "filter_previous_row_skipped": ("=SUM(_xlfn._xlws.FILTER($B$3:$B$5,B3:B5>B2:B4))", None),
    "xlookup_row_before_beside_aligned_skipped": (
        "=_xlfn.XLOOKUP(1,$A$3:$A$5,B2:B4)+VLOOKUP(1,A3:B5,2,0)", None,
    ),
    # ...but not when the cells read in line are fixed and the others moved.
    "filter_table_moved_test_fixed": ("=ROWS(_xlfn._xlws.FILTER(A3:B5,$A$2:$A$4=1))", ("start 1 row apart", "above")),
    "filter_test_in_cell_by_cell_functions": (
        '=SUM(_xlfn._xlws.FILTER($B$2:$B$4,ISNUMBER(SEARCH("1",A3:A5))))', ("start 1 row apart", "below"),
    ),
    "filter_across_one_column_right": (
        "=SUM(_xlfn._xlws.FILTER($A$8:$C$8,B7:D7>0))", ("start 1 column apart", "right"),
    ),
    "filter_separate_rows": ("=SUM(_xlfn._xlws.FILTER($B$10:$B$12,A2:A4=1))", None),
    "filter_other_length": ("=SUM(_xlfn._xlws.FILTER($B$2:$B$4,A3:A9=1))", None),  # Excel shows #VALUE!
    # A range given to MATCH or COUNTIF in the test may be a list to look in.
    "filter_match_list_skipped": ("=SUM(_xlfn._xlws.FILTER($B$2:$B$4,ISNUMBER(MATCH(A2:A4,B3:B5,0))))", None),
    "filter_countif_list_skipped": ("=SUM(_xlfn._xlws.FILTER($B$2:$B$4,COUNTIF(B3:B5,A2:A4)))", None),
    "filter_ranges_in_let": (
        "=SUM(_xlfn.LET(_xlpm.t,A3:A5,_xlfn._xlws.FILTER($B$2:$B$4,_xlpm.t=1)))", ("start 1 row apart", "below"),
    ),    # A LET that would write out past a few times its length is read as written,
    # so its variables' ranges aren't seen: here 2**20 copies of v0.
    "let_too_long_to_write_out": (
        "=_xlfn.LET(_xlpm.k,A2:A4,_xlpm.v0,1,_xlpm.v1,_xlpm.v0+_xlpm.v0,_xlpm.v2,_xlpm.v1+_xlpm.v1,_xlpm.v3,_xlpm.v2+_xlpm.v2,_xlpm.v4,_xlpm.v3+_xlpm.v3,_xlpm.v5,_xlpm.v4+_xlpm.v4,_xlpm.v6,_xlpm.v5+_xlpm.v5,_xlpm.v7,_xlpm.v6+_xlpm.v6,_xlpm.v8,_xlpm.v7+_xlpm.v7,_xlpm.v9,_xlpm.v8+_xlpm.v8,_xlpm.v10,_xlpm.v9+_xlpm.v9,_xlpm.v11,_xlpm.v10+_xlpm.v10,_xlpm.v12,_xlpm.v11+_xlpm.v11,_xlpm.v13,_xlpm.v12+_xlpm.v12,_xlpm.v14,_xlpm.v13+_xlpm.v13,_xlpm.v15,_xlpm.v14+_xlpm.v14,_xlpm.v16,_xlpm.v15+_xlpm.v15,_xlpm.v17,_xlpm.v16+_xlpm.v16,_xlpm.v18,_xlpm.v17+_xlpm.v17,_xlpm.v19,_xlpm.v18+_xlpm.v18,_xlpm.v20,_xlpm.v19+_xlpm.v19,SUMIF(_xlpm.k,1,B3:B5)+_xlpm.v20)", None,
    ),
}


def _err001_example(formula):
    def build(book, s):
        for sheet in (s, book.create_sheet("Q (1)")):
            _column(sheet, "A", [3, 1, 2])
            _column(sheet, "B", [30, 10, 20, 40])
        for col, key in zip("ABC", [3, 1, 2], strict=True):
            s[f"{col}7"] = key
        for col, amount in zip("ABCD", [30, 10, 20, 40], strict=True):
            s[f"{col}8"] = amount
        s["F2"] = formula

    return build


@pytest.mark.parametrize("name", ERR001_EXAMPLES)
def test_err001_examples(name):
    formula, expected = ERR001_EXAMPLES[name]
    findings = _err001(_err001_example(formula))
    assert [(f.code, f.location) for f in findings] == ([("ERR001", "Model!F2")] if expected else [])
    if expected:
        assert (findings[0].detail, findings[0].direction) == expected


def _err001(build) -> list:
    return lint(_snapshot(build), select=["ERR001"]).findings


def _regions(s, start=2, header="Region"):
    if header is not None:
        s[f"A{start - 1}"] = header
    _column(s, "A", ["North", "South", "North", "East", "North"], start=start)
    _column(s, "B", [10, 20, 30, 40, 50], start=start)


def test_err001_names_the_criteria_header_and_the_offset_above():
    def build(book, s):
        _regions(s)
        s["D2"] = '=SUMIFS(B3:B6,A2:A5,"North")'

    [finding] = _err001(build)
    assert (finding.header, finding.direction) == ("Region", "above")
    assert finding.explanation.endswith(
        "but the two start 1 row apart. Each value is matched with the Region one row above it. "
        "Check whether that offset is intentional."
    )
    assert finding.next_step == (
        "If it isn't intentional, make the ranges start and end on the same rows (or columns)."
    )
    [data] = lint(_snapshot(build), select=["ERR001"]).to_dict()["findings"]
    assert (data["header"], data["direction"], data["detail"]) == ("Region", "above", "start 1 row apart")


def test_err001_says_its_criteria_without_a_header():
    def build(book, s):
        _regions(s, start=1, header=None)  # data from row 1: nothing above it
        s["D2"] = '=SUMIFS(B2:B5,A1:A4,"North")'
        s["D3"] = '=SUMIFS(B2:B5,A1:A4,"North",B1:B4,">0")'

    findings = _err001(build)
    assert [f.header for f in findings] == [None, None]
    assert "Each value is matched with its criteria one row above it." in findings[0].explanation
    assert "header" not in lint(_snapshot(build), select=["ERR001"]).to_dict()["findings"][0]


def test_err001_doesnt_take_a_value_or_a_number_for_a_header():
    def build(book, s):
        # Above the criteria range: "North", which is also one of its values.
        _column(s, "A", ["North", "North", "South", "East"], start=2)
        _column(s, "B", [1, 2, 3, 4], start=2)
        s["D2"] = '=SUMIFS(B2:B4,A3:A5,"North")'
        # Above this one: a number.
        _column(s, "F", [2024, "x", "y", "z"], start=1)
        _column(s, "G", [1, 2, 3, 4], start=1)
        s["D3"] = '=SUMIFS(G1:G3,F2:F4,"x")'

    findings = _err001(build)
    assert [(f.location, f.header) for f in findings] == [("Model!D2", None), ("Model!D3", None)]


def test_err001_offset_below_and_several_rows():
    def build(book, s):
        _regions(s)
        s["D2"] = '=SUMIFS(B2:B4,A3:A5,"North")'  # criteria start lower: below
        s["D3"] = '=SUMIFS(B5:B8,A2:A5,"North")'  # three rows apart, above, sharing row 5

    below, several = _err001(build)
    assert (below.direction, below.header) == ("below", "Region")
    assert "Each value is matched with the Region one row below it." in below.explanation
    assert several.direction == "above" and several.detail == "start 3 rows apart"
    assert "Each value is matched with the Region 3 rows above it." in several.explanation


def test_err001_ranges_across_a_row_name_the_row_label_and_columns():
    def build(book, s):
        s["A1"], s["A2"] = "Quarter", "Sales"
        for col, (quarter, sales) in zip("BCDE", [("Q1", 1), ("Q2", 2), ("Q3", 3), ("Q4", 4)], strict=True):
            s[f"{col}1"], s[f"{col}2"] = quarter, sales
        s["A4"] = '=SUMIFS(C2:E2,B1:D1,"Q1")'  # criteria one column to the left
        s["A5"] = '=SUMIFS(B2:D2,D1:F1,"Q1")'  # two columns to the right, sharing column D

    left, right = _err001(build)
    assert (left.header, left.direction, left.detail) == ("Quarter", "left", "start 1 column apart")
    assert "Each value is matched with the Quarter one column to the left of it." in left.explanation
    assert (right.direction, right.detail) == ("right", "start 2 columns apart")
    assert "the Quarter 2 columns to the right of it." in right.explanation


def test_err001_xlookup_and_filter_say_how_their_ranges_pair():
    def build(book, s):
        _regions(s)
        s["B1"] = "Amount"
        s["D2"] = '=_xlfn.XLOOKUP("East",$A$2:$A$6,B3:B7)'  # returns from one row below
        s["D3"] = '=SUM(_xlfn._xlws.FILTER($B$2:$B$5,A3:A6="North"))'  # tests the row below
        s["D4"] = '=_xlfn.XLOOKUP("East",A3:A6,$B$2:$B$5)'  # returns from one row above

    lookup, kept, above = _err001(build)
    assert (lookup.function, lookup.header, lookup.direction) == ("XLOOKUP", "Amount", "below")
    assert lookup.title == "XLOOKUP ranges don't line up"
    assert (
        "XLOOKUP finds the key in $A$2:$A$6 and returns the value on the same row of B3:B7, but the two start "
        "1 row apart. Each Amount it returns is one row below the key it matched."
    ) in lookup.explanation
    assert (kept.function, kept.header, kept.direction) == ("FILTER", "Region", "below")
    assert (
        "FILTER keeps the rows of $B$2:$B$5 where its test on A3:A6 is true, but the two start 1 row apart. "
        "Each row is kept or left out by the Region one row below it."
    ) in kept.explanation
    assert above.direction == "above" and "Each Amount it returns is one row above the key it matched." \
        in above.explanation


def test_err001_index_match_says_which_value_it_returns():
    def build(book, s):
        _regions(s)
        s["D2"] = '=INDEX(B3:B6,MATCH("South",A2:A5,0))'  # returns the row below the key
        s["F1"] = 7  # a number, not a header
        _column(s, "F", ["a", "b", "c"])
        _column(s, "G", [1, 2, 3])
        s["D3"] = '=INDEX(G2:G4,MATCH("b",F3:F5,0))'  # returns the row above the key

    with_header, without = _err001(build)
    assert (with_header.header, with_header.direction) == ("Region", "above")
    assert "The value it returns is one row below the matching Region." in with_header.explanation
    assert without.header is None and without.direction == "below"
    assert "The value it returns is one row above the matching cell." in without.explanation
    assert without.explanation.endswith("Check whether that offset is intentional.")


def _err001_report(formulas: dict):
    def build(book, s):
        _column(s, "C", ["x", "y", "x", "z", "y", "x"], start=1)
        _column(s, "E", [10, 20, 30, 40, 50, 60], start=1)
        _column(s, "A", [1, 2, 3, 4, 5, 6, 7], start=1)
        for ref, formula in formulas.items():
            s[ref] = formula

    return lint(_snapshot(build), select=["ERR001"])


def _err001_findings(formulas: dict) -> list:
    return [
        (f.location, f.range, f.references, f.detail, f.locations)
        for f in _err001_report(formulas).findings
    ]


def test_err001_the_same_misaligned_call_twice_lists_the_cell_once():
    formula = {"D1": '=SUMIFS(E1:E4,C2:C5,"x")+SUMIFS(E1:E4,C2:C5,"y")'}
    assert _err001_findings(formula) == [("Model!D1", "E1:E4", ["C2:C5"], "start 1 row apart", None)]
    (finding,) = _err001_report(formula).findings
    # One cell, not "2 formulas on the Model sheet (D1, D1)".
    assert finding.explanation.startswith("Cell D1 on the Model sheet has the formula")


def test_err001_copies_with_the_same_call_twice_list_each_copy_once():
    found = _err001_findings({
        f"D{row}": f'=SUMIFS($E$1:$E$4,$C$2:$C$5,F{row})-SUMIFS($E$1:$E$4,$C$2:$C$5,G{row})'
        for row in (1, 2)
    })
    assert found == [("Model!D1", "$E$1:$E$4", ["$C$2:$C$5"], "start 1 row apart", ["Model!D1", "Model!D2"])]


# Every range out of line in a call is reported, one finding per offset: a
# second range further out isn't hidden behind the first.


def test_err001_every_range_out_of_line_in_a_call():
    found = _err001_findings({"D1": '=SUMIFS(E1:E4,C2:C5,"x",A4:A7,">2")'})
    assert found == [
        ("Model!D1", "E1:E4", ["C2:C5"], "start 1 row apart", None),
        ("Model!D1", "E1:E4", ["A4:A7"], "start 3 rows apart", None),
    ]


def test_err001_ranges_out_of_line_the_same_way_are_one_finding():
    # Both criteria start one row below the sum range: one offset, one finding.
    found = _err001_findings({"D1": '=SUMIFS(E1:E4,C2:C5,"x",A2:A5,">2")'})
    assert found == [("Model!D1", "E1:E4", ["C2:C5"], "start 1 row apart", None)]


def test_err001_findings_dont_depend_on_the_order_of_the_calls():
    one, three = 'SUMIFS(E1:E4,C2:C5,"x")', 'SUMIFS(E1:E4,A4:A7,">2")'
    forward = _err001_findings({"D1": f"={one}+{three}"})
    reverse = _err001_findings({"D1": f"={three}+{one}"})
    assert [f[2:4] for f in forward] == [f[2:4] for f in reverse] == [
        (["C2:C5"], "start 1 row apart"), (["A4:A7"], "start 3 rows apart"),
    ]


def test_err001_a_second_offset_is_reported_with_its_own_count():
    report = _err001_report({"D1": '=SUMIFS(E1:E4,C2:C5,"x",A4:A7,">2")'})
    assert report.outcome == "FAIL"
    assert [f.direction for f in report.findings] == ["below", "below"]
    assert [f.detail for f in report.findings] == ["start 1 row apart", "start 3 rows apart"]


# ------------------------------------------------------------------ ERR002


def test_contiguous_sum_arguments_and_zero_adjustments():
    def build(book, s):
        for column, formula in zip("BCDEFGHI", (
            "SUM(B2:B3,B4:B5)", "SUM(C2:C5)+0", "SUM(D4:D5,D2:D3)", "0+SUM(E2:E5)",
            "SUM(F2:F3,F5)", "SUM(G2:G4,G4:G5)", "SUM(H2:H5)+1", "SUM(I2:I5,I6)",
        ), strict=True):
            _column(s, column, [100, 250, 300, 400])
            s[f"{column}6"] = "=" + formula
            s[f"{column}7"] = f"=SUM({column}2:{column}6)"

    assert _found(build, "ERR002") == [
        *[("ERR002", "subtotal_counted_twice", f"Model!{c}7") for c in "BCDE"],
        ("ERR002", "cell_counted_twice", "Model!G6"),  # G4 is in both ranges
    ]


def test_half_weight_requires_exactly_two_copies():
    def build(book, s):
        _column(s, "B", [100, 250, 300, 400, "=SUM(B2:B5)"])
        _column(s, "C", [100, 250, 300, 400, "=ROUND(SUM(C2:C5),0)"])
        _column(s, "E", [
            "=SUM(B2:B6)*0.5", "=0.5*SUM(B2:B6)", "=SUM(B2:B6)/2",
            "=SUM(B3:B6)*0.5", "=SUM(B2:B6)*0.51", "=SUM(C2:C6)*0.5", "=SUM(B2:B6)/0.5",
        ])

    assert _found(build, "ERR002") == [("ERR002", "subtotal_counted_twice", f"Model!E{i}") for i in range(5, 9)]


def test_err002_total_that_adds_a_subtotal_twice():
    def build(book, s):
        _column(s, "B", [10, 20, "=SUM(B2:B3)", 30, 40, "=SUM(B5:B6)"])
        s["B8"] = "=SUM(B2:B7)"  # adds both subtotals and their items
        s["C8"] = "=B4+B7"  # fine
        s["D8"] = "=SUBTOTAL(9,B2:B7)"  # skips SUBTOTALs, but these are SUMs: counted twice
        _column(s, "F", [10, 20, "=SUBTOTAL(9,F2:F3)", 30])
        s["F8"] = "=SUBTOTAL(9,F2:F5)"  # SUBTOTAL over SUBTOTALs: fine

    assert _found(build, "ERR002") == [
        ("ERR002", "subtotal_counted_twice", "Model!B8"),
        ("ERR002", "subtotal_counted_twice", "Model!D8"),
    ]


# B2:B4 = 30, 10, 20 and the subtotal B5 (=SUM(B2:B4) unless given); the
# total in F2. Expected: None, or (cells counted twice, detail) for a finding
# at F2 about the subtotal B5.
ERR002_EXAMPLES = {
    "lowercase_sum": (None, "=SUM(b2:b5)", (["B2:B4"], None)),
    "lowercase_taken_out": (None, "=SUM(B2:B5)-b5", None),
    "grouped_terms": (None, "=((SUM(B2:B4))+B5)", (["B2:B4"], None)),
    "grouped_subtraction": (None, "=(SUM(B2:B5)-(SUM(B2:B4)))", None),
    "horizontal_block": ("=SUM(C5:E5)", "=SUM(C5:E5,B5)", (["C5:E5"], None)),
    "split_arguments": (None, "=SUM(B2:B4,B5)", (["B2:B4"], None)),
    "separate_terms": (None, "=SUM(B2:B4)+B5", (["B2:B4"], None)),
    "added_back_details": (None, "=SUM(B2:B5)-B5+SUM(B2:B4)", (["B2:B4"], None)),
    "subtract_details": (None, "=SUM(B2:B5)-SUM(B2:B4)", None),
    "subtract_separately": (None, "=SUM(B2:B5)-B2-B3-B4", None),
    "halved": (None, "=SUM(B2:B5)/2", None),
    "halved_partial": (None, "=SUM(B3:B5)/2", (["B3:B4"], None)),
    "wrong_divisor": (None, "=SUM(B2:B5)/3", (["B2:B4"], None)),
    "unrelated_subtraction": (None, "=SUM(B2:B5)-SUM(C2:C4)", (["B2:B4"], None)),
    "disjoint_terms": (None, "=SUM(C2:C4)+B5", None),
    "alternate_branches": (None, "=IF(A1,SUM(B2:B4),B5)", None),
    "net_once": (None, "=SUM(B2:B4,B5)-B5", None),
    "grouped_subtotal_and_range": ("=((SUM((B2:B4))))", "=SUM(((B2:B5)))", (["B2:B4"], None)),
    "grouped_range_cancelled": (None, "=SUM((B2:B5))-(B5)", None),
    "grouped_range_in_product": (None, "=SUM((B2:B5)*2)", None),
    "sum_over_items_and_subtotal": (None, "=SUM(B2:B5)", (["B2:B4"], None)),  # 120
    "subtotal_subtracted_once": (None, "=SUM(B2:B5)-B5", None),  # 60
    "subtotal_subtracted_then_a_constant": (None, "=SUM(B2:B5)-B5+2", None),  # 62
    "subtotal_subtracted_first": (None, "=-B5+SUM(B2:B5)", None),
    "subtotal_subtracted_with_its_sheet": (None, "=SUM(B2:B5)-Model!B5", None),
    "part_of_the_items": (None, "=SUM(B3:B5)", (["B3:B4"], None)),  # 90: B3, B4 twice
    "rounded_subtotal": ("=ROUND(SUM(B2:B4),0)", "=SUM(B2:B5)", (["B2:B4"], "rounded")),
    "rounded_subtotal_subtracted": ("=ROUND(SUM(B2:B4),0)", "=SUM(B2:B5)-B5", None),
    "subtotal_alone": (None, "=SUM(B5:B6)", None),  # 60
    "an_item_subtracted": (None, "=SUM(B2:B5)-B2", (["B2:B4"], None)),  # 90: B3, B4 twice
    "subtotal_added_back": (None, "=SUM(B2:B5)+B5-B5", (["B2:B4"], None)),
    "subtotal_summed_twice": (None, "=SUM(B2:B5,B5)-B5", (["B2:B4"], None)),
    "half_the_subtotal_subtracted": (None, "=SUM(B2:B5)-B5*0.5", (["B2:B4"], None)),
    "a_cell_spelled_alike_subtracted": (None, "=SUM(B2:B5)-B50", (["B2:B4"], None)),
    "subtotal_over_subtotal": ("=SUBTOTAL(9,B2:B4)", "=SUBTOTAL(9,B2:B5)", None),
    "subtotal_over_rounded_subtotal": ("=ROUND(SUBTOTAL(9,B2:B4),0)", "=SUBTOTAL(9,B2:B5)", None),
    # A subtotal written with "+": Excel adds its cells just as SUM does.
    "subtotal_written_as_additions": ("=B2+B3+B4", "=SUM(B2:B5)", (["B2:B4"], None)),
    "subtotal_written_as_a_sum_and_a_cell": ("=SUM(B2:B3)+B4", "=SUM(B2:B5)", (["B2:B4"], None)),
    "part_written_as_additions": ("=B3+B4", "=SUM(B2:B5)", (["B3:B4"], None)),
    "additions_taken_back_out": ("=B2+B3+B4", "=SUM(B2:B5)-B5", None),
    "a_difference_is_no_subtotal": ("=B2-B3", "=SUM(B2:B5)", None),
    "additions_with_a_gap": ("=B2+B4", "=SUM(B2:B5)", None),
    "additions_across_columns": ("=B2+C3", "=SUM(B2:B5)", None),
    # Taken back out in a form that provably cancels: still 60.
    "subtotal_subtracted_in_parentheses": (None, "=SUM(B2:B5)-(B5)", None),
    "subtotal_subtracted_in_double_parentheses": (None, "=SUM(B2:B5)-((B5))", None),
    "difference_in_parentheses": (None, "=(SUM(B2:B5)-B5)", None),
    "subtotal_subtracted_as_a_sum": (None, "=SUM(B2:B5)-SUM(B5)", None),
    "subtotal_subtracted_as_a_subtotal": (None, "=SUM(B2:B5)-SUBTOTAL(9,B5)", None),
    "difference_rounded": (None, "=ROUND(SUM(B2:B5)-B5,2)", None),
    "difference_negated": (None, "=-(SUM(B2:B5)-B5)", None),
    "difference_in_thousands": (None, "=(SUM(B2:B5)-B5)/1000", None),
    "difference_in_an_if_branch": (None, '=IF(A1="",SUM(B2:B5)-B5,0)', None),
    "difference_in_a_max": (None, "=MAX(SUM(B2:B5)-B5,0)", None),
    "difference_in_a_min_beside_another_sum": (None, "=MIN(SUM(B2:B5)-B5,SUM(C2:C4))", None),
    "rounded_difference_in_thousands": (None, "=ROUNDUP(SUM(B2:B5)-(B5),0)/1000", None),
    # Not proved to cancel: still counted twice.
    "sum_rounded": (None, "=ROUND(SUM(B2:B5),2)", (["B2:B4"], None)),
    "absolute_subtotal_subtracted": (None, "=SUM(B2:B5)-ABS(B5)", (["B2:B4"], None)),
    "max_over_items_and_subtotal": (None, "=MAX(SUM(B2:B5),0)", (["B2:B4"], None)),
    "subtotal_subtracted_on_a_condition": (None, "=SUM(B2:B5)-IF(A1,B5,0)", (["B2:B4"], None)),
    "difference_over_a_cell": (None, "=(SUM(B2:B5)-B5)/C1", (["B2:B4"], None)),
    "difference_or_the_sum": (None, '=IF(A1="",SUM(B2:B5)-B5,SUM(B2:B5))', (["B2:B4"], None)),
    "rounded_sum_then_subtotal_subtracted": (None, "=ROUND(SUM(B2:B5),2)-B5", (["B2:B4"], None)),
    "half_the_subtotal_in_parentheses": (None, "=SUM(B2:B5)-(B5)*0.5", (["B2:B4"], None)),
    # SUBTOTAL skips a SUBTOTAL, so nothing is taken back out.
    "subtotal_not_subtracted_by_subtotal": (
        "=SUBTOTAL(9,B2:B4)", "=SUM(B2:B5)-SUBTOTAL(9,B5)", (["B2:B4"], None)
    ),
    # Not a subtotal: the sum is only part of what B5 works out.
    "marked_up_sum": ("=SUM(B2:B4)*1.1", "=SUM(B2:B5)", None),
    "rounded_sum_plus_one": ("=ROUND(SUM(B2:B4),0)+1", "=SUM(B2:B5)", None),
}


def _err002_example(subtotal, total):
    def build(book, s):
        _column(s, "B", [30, 10, 20, subtotal or "=SUM(B2:B4)"])
        s["F2"] = total

    return build


@pytest.mark.parametrize("name", ERR002_EXAMPLES)
def test_err002_examples(name):
    subtotal, total, expected = ERR002_EXAMPLES[name]
    findings = lint(_snapshot(_err002_example(subtotal, total)), select=["ERR002"]).findings
    assert [(f.code, f.location, f.subtotal_locations) for f in findings] == (
        [("ERR002", "Model!F2", ["Model!B5"])] if expected else []
    )
    if expected:
        assert (findings[0].references, findings[0].detail) == expected


def test_err002_sums_that_add_a_cell_twice():
    def build(book, s):
        _column(s, "B", [10, 20, 30, 40, "=SUM(B2:B5)"])  # B6 a subtotal of B2:B5
        _column(s, "C", [5, 6, 7])
        s["D2"] = "=C2+C3+C4+C3"  # C3 twice
        s["D3"] = "=SUM(C2:C4,C3)"  # C3 in the range and again
        s["D4"] = "=B6+B3+B4"  # B3 and B4 are in the subtotal B6 too
        s["D5"] = "=-SUM(B2,B6)"  # B2 is in B6
        s["D6"] = "=B6+B7"  # fine: B7 is outside the subtotal
        s["D7"] = "=C2+C2"  # fine: doubling one cell is often meant
        s["D8"] = "=SUM(C2:C4)*2+C2"  # fine: more than an addition
        s["D9"] = "=B6+B2-B2"  # fine: takes it back out
        s["D10"] = "=E2+E3+E2"  # fine: E2 is empty
        s["D11"] = "=D10+$C$2"  # fine: a running series adds a step
        s["D12"] = "=D11+$C$2"
        s["D13"] = "=SUM(B2:B6)"  # a subtotal inside the range: already a blocking finding

    report = lint(_snapshot(build), select=["ERR002"])
    found = [(f.kind, f.severity, f.location, f.references, f.subtotal_locations) for f in report.findings]
    assert found == [
        ("subtotal_counted_twice", "blocking", "Model!D13", ["B2:B5"], ["Model!B6"]),
        ("cell_counted_twice", "review", "Model!D2", ["C3"], None),
        ("cell_counted_twice", "review", "Model!D3", ["C3"], None),
        ("cell_counted_twice", "review", "Model!D4", ["B3", "B4"], ["Model!B6"]),
        ("cell_counted_twice", "review", "Model!D5", ["B2"], ["Model!B6"]),
    ]
    by_location = {f.location: f for f in report.findings}
    assert by_location["Model!D2"].explanation == (
        "Cell D2 on the Model sheet has the formula =C2+C3+C4+C3. It adds C3 twice, so the result "
        "is off by that amount, unless it is meant to count double."
    )
    assert by_location["Model!D4"].explanation == (
        "Cell D4 on the Model sheet has the formula =B6+B3+B4. It adds B6 and also B3 and B4, which "
        "B6 already adds up, so the result counts those amounts twice."
    )
    assert by_location["Model!D4"].next_step == "Add either B6 or the cells it adds up, not both."


def test_err002_a_cell_added_twice_from_another_sheet():
    def build(book, s):
        other = book.create_sheet("Inputs")
        _column(other, "A", [1, 2, 3])
        s["B2"] = "=Inputs!A2+Inputs!A3+'Inputs'!A2"

    report = lint(_snapshot(build), select=["ERR002"])
    assert [(f.kind, f.references) for f in report.findings] == [("cell_counted_twice", ["Inputs!A2"])]


def test_err002_says_which_cells_are_counted_twice():
    def explanation(subtotal, total):
        return lint(_snapshot(_err002_example(subtotal, total)), select=["ERR002"]).findings[0].explanation

    assert explanation(None, "=SUM(B3:B5)") == (
        "Cell F2 on the Model sheet adds up B3:B5, which includes the subtotal in B5 as well as "
        "B3:B4, which it adds up too, so those amounts are counted twice. The total is off by "
        "those amounts: higher if they add up to more than 0, lower if less."
    )
    rounded = explanation("=ROUND(SUM(B2:B4),0)", "=SUM(B2:B5)")
    assert "includes the subtotal in B5 as well as B2:B4, which it adds up too" in rounded
    assert "B5 rounds its sum, so the amount counted twice can differ slightly" in rounded


# ------------------------------------------------------------------ ERR003


def test_err003_typed_assumptions_only_in_arithmetic():
    def build(book, s):
        s["B2"] = 100
        s["C2"] = "=B2*1.05"  # a growth rate typed into the formula
        s["C3"] = "=B2/1000"  # units: ordinary
        s["C4"] = "=ROUND(B2*12,2)"  # months and decimals: ordinary
        s["C5"] = '=VLOOKUP(B2,A1:D9,3,FALSE)'  # a column number, not an assumption
        s["C6"] = "=DATE(2026,1,1)"  # no cell reference
        s["C7"] = "=B2-0.21*B2"

    assert _found(build, "ERR003") == [
        ("ERR003", "number_in_formula", "Model!C2"),
        ("ERR003", "number_in_formula", "Model!C7"),
    ]
    assert "ERR003" not in selected_rules()


# ------------------------------------------------------------------ ERR004 and ERR006


def _with_errors(book, s):
    s["A1"] = "=B1/C1"
    s["A2"] = "=SORT(B2:B5)"
    s["A3"] = 5


def _cache(snapshot, values):
    """openpyxl saves no results; set them as Excel would have saved them."""
    from dataclasses import replace

    cells = dict(snapshot.cells)
    for location, value in values.items():
        cells[location] = replace(cells[location], value=value, value_type="error")
    return replace(snapshot, cells=cells)


def test_err004_spill_and_err006_other_errors_are_separate():
    def build(book, s):
        _with_errors(book, s)
        for row in (4, 5, 6):
            s[f"A{row}"] = f"=1/B{row}"
        s["A7"] = '=VLOOKUP("x",B1:C3,2,FALSE)'

    snapshot = _cache(
        _snapshot(build),
        {"Model!A1": "#DIV/0!", "Model!A2": "#SPILL!", "Model!A4": "#DIV/0!",
         "Model!A5": "#DIV/0!", "Model!A6": "#DIV/0!", "Model!A7": "#N/A"},
    )
    report = lint(snapshot, select=["ERR004", "ERR006"])
    assert [(f.code, f.kind, f.location, f.severity) for f in report.findings] == [
        ("ERR004", "spill_blocked", "Model!A2", "blocking"),
        ("ERR006", "error_shown", "Model!A1", "blocking"),
        ("ERR006", "error_shown", "Model!A7", "review"),  # #N/A: often a deliberate "not found"
    ]
    assert report.findings[0].title == "Dynamic array blocked (#SPILL!)"
    grouped = report.findings[1]
    assert grouped.title == "4 #DIV/0! errors"
    assert grouped.locations == ["Model!A1", "Model!A4", "Model!A5", "Model!A6"]
    assert grouped.explanation.startswith("4 cells on the Model sheet show #DIV/0! (A1, A4, A5, A6)")


def _error_causes_book():
    def build(book, s):
        s["A1"] = "=C3*2"  # uses C3, where the error starts
        s["B1"] = "=A1+1"
        s["C3"] = "=1/D3"  # D3 is empty
        s["A5"] = "=B5+#REF!"  # refers to deleted cells
        s["B6"] = "=A5*2"
        s["A6"] = "#REF!"  # typed or pasted, no formula
        other = book.create_sheet("Other")
        other["A1"] = "=Model!C3"
        book.results = {"Model!A1": "#DIV/0!", "Model!B1": "#DIV/0!", "Model!C3": "#DIV/0!",
                        "Model!A5": "#REF!", "Model!B6": "#REF!", "Other!A1": "#DIV/0!"}

    return _snapshot(build)


def test_err006_points_at_the_cell_where_the_error_starts():
    report = lint(_error_causes_book(), select=["ERR006"])
    found = {(f.location, f.title): f for f in report.findings}
    assert sorted(found) == [
        ("Model!A5", "3 #REF! errors"), ("Model!C3", "3 #DIV/0! errors"), ("Other!A1", "#DIV/0! error"),
    ]
    div = found[("Model!C3", "3 #DIV/0! errors")]
    assert div.locations == ["Model!A1", "Model!B1", "Model!C3"]  # every cell, in sheet order
    assert div.causes == {"carried": 2}
    assert "2 of them use cells that show an error" in div.explanation
    assert div.next_step == "Start with C3, then the cells that use it."
    ref = found[("Model!A5", "3 #REF! errors")]
    assert ref.causes == {"carried": 1, "lost_reference": 1, "pasted": 1}
    assert ("1 of them use cells that show an error; 1 refer to deleted cells; "
            "1 hold the error as a typed or pasted value, with no formula") in ref.explanation
    carried = found[("Other!A1", "#DIV/0! error")]  # the error starts on another sheet
    assert carried.causes == {"carried": 1}
    assert "it uses a cell that shows an error" in carried.explanation
    assert carried.next_step == "Fix the formula or the cells it refers to."


def test_err006_says_when_an_error_was_pasted_as_a_value():
    def build(book, s):
        s["A1"] = "#VALUE!"

    [finding] = lint(_snapshot(build), select=["ERR006"]).findings
    assert finding.causes == {"pasted": 1}
    assert finding.explanation.startswith(
        "Cell A1 on the Model sheet holds #VALUE! as a typed or pasted value, with no formula")
    assert finding.next_step == "Put back the formula or the value this cell should hold."


def test_err006_a_cell_that_only_uses_the_size_of_an_error_range_starts_its_own_error():
    def build(book, s):
        s["A1"] = "=1/B1"
        s["C1"] = "=1/(ROWS(A1:A1)-1)"  # ROWS reads A1's position, not its error
        book.results = {"Model!A1": "#DIV/0!", "Model!C1": "#DIV/0!"}

    [finding] = lint(_snapshot(build), select=["ERR006"]).findings
    assert finding.causes is None and finding.location == "Model!A1"


# ------------------------------------------------------------------ ERR005


def test_err005_approximate_lookup_only_flagged_on_unsorted_data():
    def build(book, s):
        # A sorted bracket table: approximate VLOOKUP is right here.
        _column(s, "A", [0, 10000, 40000, 90000])
        _column(s, "B", [0.1, 0.2, 0.3, 0.4])
        s["D2"] = "=VLOOKUP(55000,A2:B5,2)"
        s["D3"] = "=VLOOKUP(55000,A2:B5,2,TRUE)"
        # The same lookup on unsorted names: silently wrong.
        _column(s, "F", ["West", "North", "South"])
        _column(s, "G", [1, 2, 3])
        s["D4"] = '=VLOOKUP("North",F2:G4,2)'
        s["D5"] = '=VLOOKUP("North",F2:G4,2,FALSE)'  # exact: fine
        s["D6"] = '=MATCH("North",F2:F4)'
        s["D7"] = '=MATCH(1,G2:G4,-1)'  # descending expected; G is ascending
        s["D8"] = '=MATCH("North",F2:F4,0)'  # exact: fine
        s["D9"] = '=MATCH("North",F2:F4,)'  # an empty match type is 0: exact
        s["D10"] = '=VLOOKUP("North",F2:G4,2,)'  # likewise FALSE

    found = _found(build, "ERR005")
    assert found == [
        ("ERR005", "lookup_on_unsorted_data", "Model!D4"),
        ("ERR005", "lookup_on_unsorted_data", "Model!D6"),
        ("ERR005", "lookup_on_unsorted_data", "Model!D7"),
    ]
    report = lint(_snapshot(build), select=["ERR005"])
    assert "F2 comes before F3" in report.findings[0].explanation


def test_err005_reads_true_saved_as_a_function():
    # LibreOffice Calc saves a typed TRUE as TRUE(); Excel accepts both.
    def build(book, s):
        _column(s, "F", ["West", "North", "South"])
        _column(s, "G", [1, 2, 3])
        _column(s, "H", [30, 10, 20])
        _column(s, "I", [1, 2, 3])
        s["D2"] = '=VLOOKUP("North",F2:G4,2,TRUE())'
        s["D3"] = '=VLOOKUP("North",F2:G4,2,FALSE())'  # exact: fine
        s["D4"] = "=VLOOKUP(10,H2:I4,2,true ( ))"
        _column(s, "K", [30, 10, 20])
        _column(s, "L", [30, 10, 20])
        s["D5"] = "=MATCH(10,K2:K4,TRUE)"  # MATCH reads TRUE as 1: approximate
        s["D6"] = "=MATCH(10,L2:L4,FALSE())"  # and FALSE as 0: exact, fine

    assert _found(build, "ERR005") == [
        ("ERR005", "lookup_on_unsorted_data", "Model!D2"),
        ("ERR005", "lookup_on_unsorted_data", "Model!D4"),
        ("ERR005", "lookup_on_unsorted_data", "Model!D5"),
    ]


def test_err005_lookups_into_one_unsorted_table_are_one_finding():
    def build(book, s):
        _column(s, "F", ["West", "North", "South"])
        _column(s, "G", [1, 2, 3])
        _column(s, "H", [4, 5, 6])
        for row in range(2, 9):  # copied down, and across with another column number
            s[f"B{row}"] = f'=VLOOKUP($A{row},$F$2:$H$4,$J$1)'
            s[f"C{row}"] = f'=VLOOKUP($A{row},$F$2:$H$4,$K$1)'
        s["D2"] = '=MATCH("North",F2:F4)'  # another function on the same data: its own finding

    report = lint(_snapshot(build), select=["ERR005"])
    assert [(f.location, len(f.locations or [f.location])) for f in report.findings] == [
        ("Model!B2", 14), ("Model!D2", 1)
    ]
    grouped = report.findings[0]
    assert grouped.locations[:3] == ["Model!B2", "Model!C2", "Model!B3"]
    assert grouped.references == ["Model!F2", "Model!F3"]  # the cells out of order
    assert grouped.explanation.startswith(
        "14 formulas on the Model sheet (B2, C2, B3, C3, B4 and 9 more) look up the same data "
        "this way; B2 has the formula =VLOOKUP($A2,$F$2:$H$4,$J$1)."
    )
    assert "(F2 comes before F3)" in grouped.explanation
    assert report.findings[1].locations is None and report.findings[1].references == ["Model!F2", "Model!F3"]


def test_err005_a_heading_above_sorted_keys_is_a_warning():
    import datetime as dt

    def build(book, s):
        # A heading kept in the range, above dates that are in order: Excel's
        # order (numbers before text) is broken only by the heading.
        _column(s, "A", ["Date", dt.date(2027, 1, 1), dt.date(2027, 2, 1), dt.date(2027, 3, 1)], start=1)
        _column(s, "B", ["Rate", 1, 2, 3], start=1)
        s["D2"] = "=VLOOKUP(E2,$A$1:$B$4,2)"
        # The same heading above numbers out of order: an error.
        _column(s, "G", ["Units", 30, 10, 20], start=1)
        s["D3"] = "=VLOOKUP(E3,$G$1:$H$4,2)"

    report = lint(_snapshot(build), select=["ERR005"])
    assert [(f.location, f.severity, f.header) for f in report.findings] == [
        ("Model!D3", "blocking", None),
        ("Model!D2", "review", "Date"),
    ]
    heading = report.findings[1]
    assert heading.title == "Approximate lookup range includes a heading"
    assert 'except the heading "Date" in A1, above them' in heading.explanation
    assert heading.next_step.startswith("Start the range at A2, below the heading")


def test_err005_dates_sort_with_numbers():
    import datetime as dt

    def build(book, s):
        _column(s, "A", [dt.date(2026, 1, 1), 46100, dt.datetime(2026, 6, 1, 12, 0)])
        _column(s, "B", [dt.date(2026, 6, 1), dt.date(2026, 1, 1)])
        s["C2"] = "=MATCH(46000,A2:A4)"  # 46023, 46100, 46174.5: ascending
        s["C3"] = "=MATCH(46000,B2:B3)"  # descending dates: unsorted

    assert _found(build, "ERR005") == [("ERR005", "lookup_on_unsorted_data", "Model!C3")]


def test_err005_text_order_ignores_case_and_numbers_come_first():
    def build(book, s):
        _column(s, "A", [1, 5, "apple", "Banana", "cherry", True])
        s["C2"] = "=MATCH(3,A2:A7)"

    assert _found(build, "ERR005") == []


# Every approximate lookup in a formula is checked, not only the first one
# found wrong: a heading-only warning can't hide an error after it.


def _lookups(formulas: dict):
    def build(book, s):
        _column(s, "A", ["Rate", 1, 2, 3], start=1)  # only the heading out of order: warning
        _column(s, "B", [1, 3, 2], start=1)  # unsorted: error
        _column(s, "C", [4, 9, 6], start=1)  # unsorted: error
        _column(s, "F", [1, 2, 3], start=1)  # sorted: fine
        _column(s, "G", [10, 20, 30], start=1)
        for ref, formula in formulas.items():
            s[ref] = formula

    return build


def _lookup_findings(formulas: dict) -> tuple[str, list]:
    report = lint(_snapshot(_lookups(formulas)), select=["ERR005"])
    return report.outcome, [
        (f.location, f.severity, f.function, f.range, f.references, f.detail, f.header, f.locations)
        for f in report.findings
    ]


_HEADING = ("review", "MATCH", "A1:A4", ["Model!A1", "Model!A2"], "ascending", "Rate", None)
_UNSORTED = ("blocking", "MATCH", "B1:B3", ["Model!B2", "Model!B3"], "ascending", None, None)


def test_err005_a_warning_before_an_error_still_fails():
    outcome, found = _lookup_findings({"D1": "=MATCH(2,A1:A4,1)+MATCH(2,B1:B3,1)"})
    assert outcome == "FAIL"
    assert found == [("Model!D1", *_UNSORTED), ("Model!D1", *_HEADING)]


def test_err005_reversed_operands_give_the_same_findings():
    forward = _lookup_findings({"D1": "=MATCH(2,A1:A4,1)+MATCH(2,B1:B3,1)"})
    reverse = _lookup_findings({"D1": "=MATCH(2,B1:B3,1)+MATCH(2,A1:A4,1)"})
    assert forward == reverse
    assert reverse[0] == "FAIL" and len(reverse[1]) == 2


def test_err005_every_unsorted_lookup_in_a_formula_is_found():
    outcome, found = _lookup_findings({"D1": "=MATCH(2,B1:B3,1)+MATCH(5,C1:C3,1)"})
    assert outcome == "FAIL"
    assert [(f[0], f[1], f[3]) for f in found] == [
        ("Model!D1", "blocking", "B1:B3"), ("Model!D1", "blocking", "C1:C3"),
    ]


def test_err005_a_sound_lookup_then_an_unsorted_one():
    outcome, found = _lookup_findings({"D1": "=VLOOKUP(2,F1:G3,2)+MATCH(2,B1:B3,1)"})
    assert outcome == "FAIL"
    assert found == [("Model!D1", *_UNSORTED)]


def test_err005_nested_lookups_are_checked():
    outcome, found = _lookup_findings({
        "D1": "=INDEX(G1:G3,MATCH(2,A1:A4,1)+MATCH(2,B1:B3,1))",
        "D2": "=IFERROR(MATCH(2,A1:A4,1),MATCH(2,B1:B3,1))",
    })
    assert outcome == "FAIL"
    assert found == [
        ("Model!D1", *_UNSORTED[:-1], ["Model!D1", "Model!D2"]),
        ("Model!D1", *_HEADING[:-1], ["Model!D1", "Model!D2"]),
    ]


def test_err005_the_same_lookup_twice_is_one_finding():
    outcome, found = _lookup_findings({
        "D1": "=MATCH(2,B1:B3,1)+MATCH(2,B1:B3,1)",
        "D2": "=MATCH(2,B1:B3,1)*2+MATCH(3,B1:B3,1)",  # another key, the same data
    })
    assert outcome == "FAIL"
    assert found == [("Model!D1", *_UNSORTED[:-1], ["Model!D1", "Model!D2"])]


def test_err005_copies_of_a_formula_with_two_lookups_stay_grouped():
    outcome, found = _lookup_findings({
        f"D{row}": f"=MATCH(E{row},$A$1:$A$4,1)+MATCH(E{row},$B$1:$B$3,1)" for row in (1, 2, 3)
    })
    assert outcome == "FAIL"
    copies = ["Model!D1", "Model!D2", "Model!D3"]
    assert [(f[0], f[1], f[3], f[7]) for f in found] == [
        ("Model!D1", "blocking", "$B$1:$B$3", copies), ("Model!D1", "review", "$A$1:$A$4", copies),
    ]


# The order that counts is among the keys of the lookup value's own type: an
# approximate lookup skips keys of another type (the LOOKUP(9.99E+307, A:A)
# idiom relies on this). Those keys out of order: an error. In order, with
# text above them or other types among them: a warning. When the lookup
# value's type can't be told (an expression, an empty or uncalculated cell),
# the keys' own main type counts, and a tie is a warning.


def _keyed(keys, lookup, *, mode="1", extra=None, results=None):
    """MATCH(lookup, A1:A<n>, mode) in D1 over ``keys`` in column A."""

    def build(book, s):
        _column(s, "A", keys, start=1)
        for ref, value in (extra or {}).items():
            s[ref] = value
        s["D1"] = f"=MATCH({lookup},A1:A{len(keys)},{mode})"
        if results:
            book.results = results

    return build


def _err005_class(build) -> list:
    """(severity, key_type, header) of each ERR005 finding: the class."""
    return [(f.severity, f.key_type, f.header) for f in lint(_snapshot(build), select=["ERR005"]).findings]


_NO_FINDING: list = []


def test_err005_the_lookup_value_type_decides_which_order_counts():
    cases = [
        # (keys, lookup value, expected)
        (["Rate", 1, 2, 3], "2", [("review", "number", "Rate")]),
        ([1, "unknown", 2, 3], "2", [("review", "number", None)]),  # text the lookup skips
        (["Z", "A", 1, 2], "2", [("review", "number", "Z")]),  # text above sorted numbers
        (["Z", "A", 1, 2], '"M"', [("blocking", "text", None)]),  # the text keys are out of order
        (["Date", "Units", 1, 2, 3], "2", [("review", "number", "Date")]),  # two rows of text above
        (["Rate", 1, 4, 3], "2", [("blocking", "number", None)]),
        (["100", "200", 300, 400], "350", [("review", "number", None)]),  # numbers stored as text: no heading
        (["100", "200", 300, 400], '"150"', [("review", "text", None)]),
        ([1, 2, 2, 3], "2", _NO_FINDING),  # equal keys are in order
        ([3, 2, 1], "2", [("blocking", "number", None)]),
        ([1, 2, True, False], "2", [("review", "number", None)]),  # booleans the lookup skips
        ([True, False], "TRUE", [("blocking", "boolean", None)]),  # FALSE sorts before TRUE
    ]
    for keys, lookup, expected in cases:
        assert _err005_class(_keyed(keys, lookup)) == expected, (keys, lookup)


def test_err005_descending_mode_checks_descending_order():
    assert _err005_class(_keyed([3, 2, 1], "2", mode="-1")) == _NO_FINDING
    assert _err005_class(_keyed([1, 3, 2], "2", mode="-1")) == [("blocking", "number", None)]
    # TRUE/FALSE, text, then numbers when descending: the text above isn't out of
    # Excel's descending order at all.
    assert _err005_class(_keyed(["Rate", 3, 2, 1], "2", mode="-1")) == _NO_FINDING
    assert _err005_class(_keyed([3, "x", 2, 1], "2", mode="-1")) == [("review", "number", None)]


def test_err005_lookup_value_from_a_cell_or_an_expression():
    keys = [1, "unknown", 3, 2]  # numbers out of order, text among them
    assert _err005_class(_keyed(keys, "E1", extra={"E1": 2})) == [("blocking", "number", None)]
    assert _err005_class(_keyed(keys, "E1", extra={"E1": "unknown"})) == [("review", "text", None)]
    # An expression, or an empty cell: the keys' main type (numbers) counts.
    assert _err005_class(_keyed(keys, "E1*2", extra={"E1": 1})) == [("blocking", "number", None)]
    assert _err005_class(_keyed(keys, "E1")) == [("blocking", "number", None)]
    # As many text keys as numbers, and no way to tell which are looked up: a warning.
    assert _err005_class(_keyed(["b", "a", 1, 2], "E1*2", extra={"E1": 1})) == [("review", None, None)]


def test_err005_dates_and_blanks():
    import datetime as dt

    jan, feb, mar = dt.date(2027, 1, 1), dt.date(2027, 2, 1), dt.date(2027, 3, 1)
    assert _err005_class(_keyed(["When", jan, feb, mar], "E1", extra={"E1": feb})) == [
        ("review", "number", "When")
    ]
    assert _err005_class(_keyed([jan, mar, feb], "E1", extra={"E1": feb})) == [("blocking", "number", None)]
    # Blank cells are skipped: the keys around them still count.
    assert _err005_class(_keyed([1, None, 2, 3], "2")) == _NO_FINDING
    assert _err005_class(_keyed([1, None, 3, 2], "2")) == [("blocking", "number", None)]


def test_err005_keys_made_by_formulas():
    formulas = ["=10", "=30", "=20"]
    # With saved results, their values count like typed ones.
    saved = {"Model!A1": 10, "Model!A2": 30, "Model!A3": 20}
    assert _err005_class(_keyed(formulas, "25", results=saved)) == [("blocking", "number", None)]
    # Without saved results they can't be compared: never an error on their account.
    assert _err005_class(_keyed(formulas, "25")) == _NO_FINDING
    # Typed keys out of order around one without a saved result: still an error.
    assert _err005_class(_keyed([10, "=5+5", 30, 20], "25")) == [("blocking", "number", None)]


def test_err005_copies_whose_lookups_differ_in_type_are_separate_findings():
    def build(book, s):
        _column(s, "A", [1, "unknown", 3, 2], start=1)
        s["E1"], s["E2"] = 2, "unknown"
        s["D1"], s["D2"] = "=MATCH(E1,$A$1:$A$4,1)", "=MATCH(E2,$A$1:$A$4,1)"

    report = lint(_snapshot(build), select=["ERR005"])
    assert [(f.location, f.severity, f.key_type, f.locations) for f in report.findings] == [
        ("Model!D1", "blocking", "number", None), ("Model!D2", "review", "text", None),
    ]


def test_err005_warning_wording_says_what_is_known_and_no_more():
    (mixed,) = lint(_snapshot(_keyed([1, "unknown", 2, 3], "2")), select=["ERR005"]).findings
    assert mixed.title == "Approximate lookup range mixes types"
    assert "Its numbers are in order, with 1 text cell (A2) among them." in mixed.explanation
    assert "usually skips" in mixed.explanation and "wrong row" not in mixed.explanation
    (as_text,) = lint(_snapshot(_keyed(["100", "200", 300, 400], "350")), select=["ERR005"]).findings
    assert "look like numbers but are text" in as_text.explanation
    (two_rows,) = lint(_snapshot(_keyed(["Date", "Units", 1, 2, 3], "2")), select=["ERR005"]).findings
    assert two_rows.title == "Approximate lookup range includes text above its values"
    assert '2 text cells above them (A1:A2, "Date" first)' in two_rows.explanation
    (unsorted,) = lint(_snapshot(_keyed(["Rate", 1, 4, 3], "2")), select=["ERR005"]).findings
    assert "(A3 comes before A4)" in unsorted.explanation  # the numbers out of order, not the heading
    assert "can return a value from the wrong row" in unsorted.explanation


# ------------------------------------------------------------------ STR001


def test_str001_formula_that_breaks_its_row_pattern():
    def build(book, s):
        s["B1"] = 0.05
        s["B3"] = 100
        for col in "CDEFG":
            prev = chr(ord(col) - 1)
            s[f"{col}3"] = f"={prev}3*(1+$B$1)"
        s["E3"] = "=D3*1.05"  # the slip

    found = _found(build, "STR001")
    assert found == [("STR001", "inconsistent_with_neighbours", "Model!E3")]
    report = lint(_snapshot(build), select=["STR001"])
    assert report.findings[0].expected == "=D3*(1+$B$1)"
    # STR001 findings are always worth a look, never blocking, on their own.
    assert report.findings[0].severity == "review"


def _fees(c4, error=False):
    """Fees at the rate in F1, one of them a deliberate exception."""

    def build(book, s):
        s["E1"], s["F1"] = "Fee rate", 0.10
        for row in range(2, 7):
            s[f"B{row}"], s[f"C{row}"] = 100, f"=B{row}*$F$1"
        s["A4"], s["C4"] = "Contractually waived fee", c4
        if error:  # a genuine problem: H6 counts the subtotal H5 and its lines
            _column(s, "H", [1, 2, 3, "=SUM(H2:H4)"])
            s["H6"] = "=SUM(H2:H5)"

    return build


@pytest.mark.parametrize("c4, typed", [("=B4*0", "0"), ("=B4*0.05", "0.05")])
def test_str001_typed_exception_is_to_review_on_its_own(c4, typed):
    # A typed number where the neighbours use an input may be deliberate (a
    # waived fee, a fixed rate): lint can't tell, so it never fails on it.
    report = lint(_snapshot(_fees(c4)), ignore=["CALC001"])
    [finding] = report.findings
    assert (finding.code, finding.location, finding.severity) == ("STR001", "Model!C4", "review")
    assert finding.explanation.startswith(
        f"Cell C4 on the Model sheet has the formula {c4}, but its neighbours C2, C3, C5, C6 "
        f"follow a pattern that would read =B4*$F$1 here. It has the typed number {typed} "
        "where they use $F$1, so it won't follow that input."
    )
    assert finding.next_step == "Change it to =B4*$F$1, or confirm it should differ from its neighbours."
    check = next(c for c in report.checks if c.id == "STR001")
    assert (check.status, check.required, check.detail) == ("passed", False, "1 finding")
    assert (report.outcome, report.headline) == (
        "PASS",
        (
            "No finding reached the failure threshold; 1 thing worth a look; "
            "warnings or advisories may still appear."
        ),
    )


def test_str001_exception_beside_a_real_error_fails_on_the_error():
    report = lint(_snapshot(_fees("=B4*0", error=True)), ignore=["CALC001"])
    assert [(f.code, f.severity) for f in report.findings] == [
        ("ERR002", "blocking"), ("STR001", "review")
    ]
    assert report.outcome == "FAIL"
    assert report.headline == "1 problem found. Review it before sharing this workbook."
    assert [c.id for c in report.checks if c.status == "failed"] == ["ERR002"]


def test_cli_passes_a_typed_exception_and_fails_a_real_error(tmp_path):
    waived = _save_book(tmp_path / "Waived.xlsx", _fees("=B4*0"))
    result = runner.invoke(app, ["lint", str(waived), "--json", "--html-report", str(tmp_path / "w.html")])
    assert result.exit_code == 0
    (only,) = json.loads(result.output)["results"]
    assert (only["outcome"], only["passed"]) == ("PASS", True)
    assert only["headline"].startswith("No finding reached the failure threshold")
    str001 = [f for f in only["findings"] if f["code"] == "STR001"]
    assert [(f["location"], f["severity"]) for f in str001] == [("Model!C4", "review")]
    assert next(c for c in only["checks"] if c["id"] == "STR001")["status"] == "passed"
    page = (tmp_path / "w.html").read_text(encoding="utf-8")
    assert 'class="card blocking"' not in page and "problem found" not in page

    failing = _save_book(tmp_path / "Error.xlsx", _fees("=B4*0", error=True))
    result = runner.invoke(app, ["lint", str(failing), "--json"])
    assert result.exit_code == 1
    (only,) = json.loads(result.output)["results"]
    assert only["outcome"] == "FAIL"
    assert [(f["code"], f["severity"]) for f in only["findings"] if f["code"] in {"ERR002", "STR001"}] == [
        ("ERR002", "blocking"), ("STR001", "review")
    ]


def test_str001_quiet_on_totals_first_cells_and_table_columns():
    def build(book, s):
        _column(s, "B", [1, 2, 3])
        _column(s, "C", ["=B2*2", "=B3*2", "=B4*2"])
        s["C5"] = "=SUM(C2:C4)"  # a total under a column of formulas
        s["D2"] = "=C2"  # starts a new block
        # A table: two columns fetch fields, the next computes from them. Each
        # column is consistent top to bottom, so none is out of line.
        for row in (8, 9, 10):
            s[f"F{row}"] = f"=Data!A{row}"
            s[f"G{row}"] = f"=Data!B{row}"
            s[f"H{row}"] = f"=LEFT(G{row},1)"
        book.create_sheet("Data")

    assert _found(build, "STR001") == []


def test_str001_quiet_on_subtotals_under_their_block():
    def build(book, s):
        # Revenue = units * price, then two subtotals and their total under it.
        _column(s, "B", [10, 13, 16, 19, 22, 25])
        _column(s, "C", [4, 5, 6, 7, 8, 9])
        _column(s, "D", [f"=B{row}*C{row}" for row in range(2, 8)])
        s["D8"] = "=SUM(D2:D4)"  # doesn't reach D7, yet isn't a slip of =B8*C8
        s["D9"] = "=SUM(D5:D7)"
        s["D10"] = "=D8+D9"
        # The same across a row: months, then a quarter's subtotal.
        for col in "FGHI":
            s[f"{col}12"] = 5
            s[f"{col}13"] = f"={col}12*2"
        s["J13"] = "=SUM(F13:H13)"

    assert _found(build, "STR001") == []


def test_str001_still_reports_a_sum_inside_a_run():
    def build(book, s):
        _column(s, "B", [10, 13, 16, 19, 22])
        _column(s, "C", [4, 5, 6, 7, 8])
        _column(s, "D", [f"=B{row}*C{row}" for row in range(2, 7)])
        s["D5"] = "=SUM(D2:D3)"  # the rows after it carry on =B*C: a slip

    assert _found(build, "STR001") == [("STR001", "inconsistent_with_neighbours", "Model!D5")]


def test_str001_quiet_on_lines_that_alternate_two_formulas():
    def build(book, s):
        # Amount, change, amount, change...
        for col in "BCDEFGH":
            prev = chr(ord(col) - 1)
            s[f"{col}3"] = f"=SUM({col}5:{col}9)" if col in "BDFH" else f"={prev}3-{prev}2"
        # The same layout with a slip: E4 subtracts the wrong row.
        for col in "BCDEFGH":
            prev = chr(ord(col) - 1)
            s[f"{col}4"] = f"=SUM({col}5:{col}9)" if col in "BDFH" else f"={prev}4-{prev}2"
        s["E4"] = "=D4-D1"

    assert _found(build, "STR001") == [("STR001", "inconsistent_with_neighbours", "Model!E4")]


def test_str001_an_exception_every_fourth_row_is_not_alternation():
    def build(book, s):
        for row in range(2, 16):  # per day, except every fourth row divides by its own input
            s[f"C{row}"] = f"=B{row}/365" if (row - 4) % 4 else f"=B{row}/A{row}"

    found = lint(_snapshot(build), select=["STR001"]).findings
    assert [(f.location, f.locations) for f in found] == [
        ("Model!C4", ["Model!C4", "Model!C8", "Model!C12"])
    ]


def test_str001_numbers_typed_as_formulas_have_no_pattern():
    def build(book, s):
        # Quarterly amounts typed as formulas: none reads a cell.
        s["M15"], s["M16"], s["M17"], s["M18"] = "=-2050-2950", "=24000/4", "=0/4", "=0/4"
        # A typed amount where the neighbours calculate: still worth a look.
        for row in range(2, 7):
            s[f"B{row}"], s[f"C{row}"] = 100, f"=B{row}*$F$1"
        s["C4"] = "=-200000"

    assert _found(build, "STR001") == [("STR001", "inconsistent_with_neighbours", "Model!C4")]


def test_str001_links_to_another_workbook_copied_down():
    # Excel copies [1]Data!B2 down as [1]Data!B3, B4...: a column of such links
    # follows a pattern, and one that points at the wrong row breaks it.
    def build(book, s):
        for row in range(2, 8):
            s[f"B{row}"] = f"=[1]Data!B{row}"
            s[f"C{row}"] = f"=B{row}-'[2]Prior Year'!C{row}"
        s["B5"] = "=[1]Data!B9"  # the slip

    assert _found(build, "STR001") == [("STR001", "inconsistent_with_neighbours", "Model!B5")]


def test_str001_quiet_on_a_cell_that_matches_the_block_past_a_spacer():
    def build(book, s):
        # Two blocks of line items, the same formula in G, a blank row between.
        s["G5"] = "=C5*D5"
        s["E7"], s["F7"], s["G7"] = "=E$1", "=F$1", "=C7*D7"
        # The same, but a label between: not a spacer, so still reported.
        s["G9"], s["G10"] = "=C9*D9", "note"
        s["E11"], s["F11"], s["G11"] = "=E$1", "=F$1", "=C11*D11"
        # On the first row there is nothing above to look past.
        s["B1"], s["C1"], s["D1"] = "=Z$5", "=AA$5", "=C9*2"

    assert _found(build, "STR001") == [
        ("STR001", "inconsistent_with_neighbours", "Model!D1"),
        ("STR001", "inconsistent_with_neighbours", "Model!G11"),
    ]


def test_str001_quiet_where_a_run_of_a_new_formula_starts():
    def build(book, s):
        # Row 3: from E on, each month adds a fee line: a change of structure.
        for col in "BCDEFG":
            s[f"{col}3"] = f"={col}1+{col}2" if col in "BCD" else f"={col}1+{col}2+{col}5"
        # Row 7: two months with a fee, then two with a fee and a levy: two
        # changes of structure, neither a lone slip.
        for col in "BCDEFGH":
            s[f"{col}7"] = (f"={col}5+{col}6" if col in "BCD" else f"={col}5+{col}6+{col}8" if col in "EF"
                            else f"={col}5+{col}6+{col}8+{col}9")
        # Row 11: two cells with another formula, then the pattern comes back:
        # an island, still reported. (=SUM(E9:E10) would add the same cells.)
        for col in "BCDEFGH":
            s[f"{col}11"] = f"={col}9*{col}10" if col in "EF" else f"={col}9+{col}10"

    assert _found(build, "STR001") == [
        ("STR001", "inconsistent_with_neighbours", "Model!E11"),
    ]


def test_str001_quiet_on_the_first_cell_of_a_series():
    def build(book, s):
        # Row 3: a cost carried forward from its first year; the first year
        # comes from the inputs, so it can't read the cell before it (a total).
        s["B3"], s["C3"] = "=SUM(D3:H3)", "=$K$1*$K$2"
        for col in "DEFGH":
            s[f"{col}3"] = f"=+{chr(ord(col) - 1)}3"
        # Row 5: a running total starting from an opening balance in B5.
        s["B5"], s["C5"] = "=$K$3", "=B5+C4"
        for col in "DEFG":
            s[f"{col}5"] = f"={chr(ord(col) - 1)}5+{col}4"
        # Row 7: the series reads the cell before it, but the slip is inside
        # the series, not at its start: still reported.
        for col in "CDEFG":
            s[f"{col}7"] = f"={chr(ord(col) - 1)}7*1.1"
        s["E7"] = "=C7*1.1"

    assert _found(build, "STR001") == [("STR001", "inconsistent_with_neighbours", "Model!E7")]


def test_str001_quiet_on_dates_that_skip_days():
    def build(book, s):
        # Trading days: each date is the one before plus one, plus three
        # over a weekend.
        s["A2"] = 37000
        for row in range(3, 12):
            s[f"A{row}"] = f"=+A{row - 1}+{3 if row == 6 else 1}"
        # The same steps on amounts, not dates: still reported.
        s["D2"] = 100
        for row in range(3, 12):
            s[f"D{row}"] = f"=+D{row - 1}+{3 if row == 6 else 1}"
        for row in range(2, 12):
            s[f"A{row}"].number_format = "yyyy-mm-dd"
        book.results = {f"Model!{col}{row}": 37000 + row for col in "AD" for row in range(3, 12)}

    assert _found(build, "STR001") == [("STR001", "inconsistent_with_neighbours", "Model!D6")]


def test_str001_quiet_on_a_cell_in_line_with_the_block_past_a_gap():
    def build(book, s):
        # Totals of two blocks a blank column apart: E and F sum one row
        # more than G and I, which agree with each other.
        s["E10"], s["F10"], s["G10"], s["I10"] = "=SUM(E2:E9)", "=SUM(F2:F9)", "=SUM(G2:G8)", "=SUM(I2:I8)"
        # Without the second block past the gap: still reported.
        s["E14"], s["F14"], s["G14"] = "=SUM(E12:E13)", "=SUM(F12:F13)", "=SUM(G12:G12)"

    assert _found(build, "STR001") == [("STR001", "inconsistent_with_neighbours", "Model!G14")]


def test_str001_quiet_on_a_whole_line_that_differs_the_same_way():
    def build(book, s):
        # Rows 3-4 scale by the factors in row 1, row 5 by those in row 2:
        # a different kind of row, in every column.
        for col in "CDEF":
            for row in (3, 4):
                s[f"{col}{row}"] = f"=$B{row}*{col}$1"
            s[f"{col}5"] = f"=$B5*{col}$2"
        # The same block where only one cell of row 9 reads row 2: a slip.
        for col in "CDEF":
            for row in (7, 8, 9):
                s[f"{col}{row}"] = f"=$B{row}*{col}$1"
        s["E9"] = "=$B9*E$2"

    assert _found(build, "STR001") == [("STR001", "inconsistent_with_neighbours", "Model!E9")]


# ------------------------------------------------------------------ STR002


def test_str002_long_runs_of_spaces_are_read_quickly():
    # Text padded with spaces before "(4 Characters)" made the number pattern
    # try every way of splitting the spaces: 71 took 4 s, a full cell forever.
    def build(book, s):
        _column(s, "B", [1, 2, 3, " " * 32000 + "(4 Characters)", " " * 71 + "(4 Characters)", "  ( $ 1,250 %)  ", 4])

    started = time.perf_counter()
    report = lint(_snapshot(build), select=["STR002"])
    assert time.perf_counter() - started < 2
    assert [(f.location, f.locations) for f in report.findings] == [("Model!B7", ["Model!B7"])]


def test_str002_numbers_stored_as_text_in_a_column_of_numbers():
    def build(book, s):
        _column(s, "B", [100, 200, "300", 400, "1,250", 500, 600])
        _column(s, "C", ["00123", "00456", 7, 8, 9])  # identifiers with leading zeros
        _column(s, "D", ["12", "13", 1, 2])  # mostly text: not a column of numbers
        s["E2"] = '=TEXT(B2,"0")'  # a formula's text result isn't typed

    report = lint(_snapshot(build), select=["STR002"])
    assert [(f.kind, f.location, f.locations) for f in report.findings] == [
        ("numbers_stored_as_text", "Model!B4", ["Model!B4", "Model!B6"])
    ]
    assert report.findings[0].explanation.startswith("On the Model sheet, B4, B6 hold text")
    assert report.outcome == "PASS"  # worth a look, not a failure


def test_str002_headings_and_notes_outside_the_block_of_numbers():
    def build(book, s):
        s["B1"] = "2024"  # a year typed as the column's heading, a blank row below it
        s["B2"] = "Plan"
        _column(s, "B", [100, 200, 300, "400", 500, 600, 700], start=4)  # B7: inside the block
        s["B12"] = "(4)"  # a footnote marker under the block, after a blank row
        s["C3"] = "2025"  # a heading right above the first number: still reported
        _column(s, "C", [10, 20, 30], start=4)
        _column(s, "D", [1, 2, 3], start=2)  # two tables in one column,
        s["D6"] = "1999"  # a heading between them, apart from both
        _column(s, "D", [4, 5, 6], start=8)

    report = lint(_snapshot(build), select=["STR002"])
    assert [(f.location, f.locations) for f in report.findings] == [
        ("Model!C3", ["Model!C3"]),
        ("Model!B7", ["Model!B7"]),
    ]


# STR002 is off by default: headings typed as text that read as numbers, right
# against a column of numbers, look like amounts left out of it. These layouts
# are what it can't yet tell apart. Each must stay quiet by default and in
# edit checks; selected, the rule still reports them (strict xfail: once it
# stops, the case passes and this list says the rule may be ready again).


def _year_above_a_forecast_heading(book, s):
    s["B2"], s["C2"], s["C3"] = "Volume", "2031", "Forecast"
    _column(s, "C", [120, 135, 150, 160, 175], start=4)
    _column(s, "B", [100, 110, 115, 125, 130], start=4)


def _years_beside_an_assumptions_heading(book, s):
    s["B2"], s["C2"], s["D2"] = "Assumptions", "2032", "2033"
    _column(s, "C", [0.05, 0.04, 0.03, 0.03], start=3)
    _column(s, "D", [0.06, 0.05, 0.04, 0.04], start=3)


def _year_among_descriptive_headings(book, s):
    s["A1"], s["A2"], s["A3"] = "Company", "Balance sheet", "Year ending"
    s["D3"], s["D4"] = "2034", "Actual"
    _column(s, "D", [5200, 3100, 900, 9200], start=5)


def _footnote_marker_beside_a_heading(book, s):
    s["B2"], s["C2"] = "Emissions", "(7)"
    _column(s, "C", [42, 38, 35, 31, 29], start=3)


def _account_code_in_the_header_block(book, s):
    s["A1"], s["A2"], s["D1"], s["D2"] = "Account", "Cost centre", "Ledger", "554433"
    _column(s, "D", [1200, 1350, 990, 1410], start=3)


def _year_beneath_a_total_heading(book, s):
    s["B2"], s["C2"], s["B3"], s["C3"] = "TOTAL", "Q1", "2035", "2035"
    _column(s, "B", [800, 820, 845, 870], start=4)
    _column(s, "C", [200, 205, 210, 215], start=4)


def _the_same_year_heading_repeated(book, s):
    for col, year in (("D", "2036"), ("H", "2037")):
        s[f"{col}2"], s[f"{col}3"] = "Plan", year
        _column(s, col, [310, 320, 330, 340], start=4)


HEADINGS_STR002_MISTAKES_FOR_AMOUNTS = [
    _year_above_a_forecast_heading,
    _years_beside_an_assumptions_heading,
    _year_among_descriptive_headings,
    _footnote_marker_beside_a_heading,
    _account_code_in_the_header_block,
    _year_beneath_a_total_heading,
    _the_same_year_heading_repeated,
]


@pytest.mark.parametrize("build", HEADINGS_STR002_MISTAKES_FOR_AMOUNTS, ids=lambda b: b.__name__[1:])
def test_str002_headings_are_not_reported_by_default(build):
    snapshot = _snapshot(build)
    report = lint(snapshot)
    assert "STR002" not in {check.id for check in report.checks}
    assert not report.findings
    assert report.outcome == "PASS"
    from attestory.core import audit

    edit = audit(snapshot, snapshot)  # compare, with nothing changed
    assert not [f for f in edit.findings if f.kind == "numbers_stored_as_text"]


@pytest.mark.xfail(strict=True, reason="STR002 can't yet tell these headings from amounts")
@pytest.mark.parametrize("build", HEADINGS_STR002_MISTAKES_FOR_AMOUNTS, ids=lambda b: b.__name__[1:])
def test_str002_selected_tells_headings_from_amounts(build):
    assert lint(_snapshot(build), select=["STR002"]).findings == []


def test_turning_str002_off_leaves_the_other_rules_alone():
    def build(book, s):
        _year_beneath_a_total_heading(book, s)
        _column(s, "F", [100, 200, "300", 400, 500])  # a real text amount inside a block
        s["F7"] = "=SUM(F2:F6)"
        s["G7"] = "=SUM(F2:F7)"  # ERR002
        s["H2"] = "=1/0"  # CALC001: no saved result

    snapshot = _snapshot(build)
    default = lint(snapshot)
    everything = lint(snapshot, select=["ALL"])
    others = [c for c in RULE_CODES if c != "STR002"]
    assert [(f.code, f.location) for f in default.findings] == [
        (f.code, f.location) for f in lint(snapshot, select=others).findings if f.code in
        {c.id for c in default.checks}
    ]
    assert [(f.code, f.location) for f in everything.findings if f.code != "STR002"] == [
        (f.code, f.location) for f in lint(snapshot, select=others).findings
    ]
    assert ("STR002", "Model!F4") in {(f.code, f.location) for f in everything.findings}


# ------------------------------------------------------------------ ERR008


def test_err008_formulas_that_refer_to_deleted_cells_behind_a_result():
    def build(book, s):
        for col in "BCDE":  # a flag copied across: always 0 now, one finding
            s[f"{col}2"] = '=IF(ISNUMBER(#REF!),"Y","N")'
        s["B4"] = "=IFERROR(VLOOKUP(A4,#REF!,2,FALSE),0)"  # a lookup on a deleted table
        s["B5"] = "=IFERROR(SUM(Data!#REF!),0)"  # a deleted range on another sheet
        s["B6"] = "=B5+#REF!"  # shows the error: ERR006's
        s["B7"] = '="#REF!"&A1'  # text, not a reference
        s["B8"] = "=IF(A1,#REF!,0)"  # no saved result: CALC001's
        book.results = {
            "Model!B2": "N", "Model!C2": "N", "Model!D2": "N", "Model!E2": "N",
            "Model!B4": 0, "Model!B5": 0, "Model!B6": "#REF!", "Model!B7": "#REF!x",
        }

    report = lint(_snapshot(build), select=["ERR008"])
    assert [(f.location, f.locations) for f in report.findings] == [
        ("Model!B2", ["Model!B2", "Model!C2", "Model!D2", "Model!E2"]),
        ("Model!B4", None),
        ("Model!B5", None),
    ]
    assert report.findings[0].explanation.startswith(
        "4 formulas on the Model sheet (B2, C2, D2, E2) are built the same way; B2 has the formula "
        '=IF(ISNUMBER(#REF!),"Y","N"), which refers to #REF!: a cell, range or sheet it used was deleted.'
    )
    assert report.findings[1].title == "Formula refers to deleted cells"
    assert report.outcome == "FAIL"
    assert "ERR008" not in selected_rules()  # experimental: off by default


# ------------------------------------------------------------------ STR003


def test_str003_totals_that_leave_out_the_numbers_right_above_them():
    def build(book, s):
        for col in "CEGHJLNP":
            _column(s, col, [10, 20, 30, 40, 50, 60], start=5)  # rows 5-10
        s["C11"], s["C12"], s["C13"] = 70, 480, "=SUM(C5:C11)"  # C12 left out
        s["E11"], s["E12"], s["E13"] = 70, 480, "=SUM(E5:E12)"  # all in
        for col in "GH":  # a row of totals all stopping at row 11: the layout
            s[f"{col}11"], s[f"{col}12"], s[f"{col}13"] = 70, 0, f"=SUM({col}5:{col}11)"
        s["J11"], s["J12"], s["J13"], s["J14"] = 70, 1, 2, 3
        s["J15"] = "=SUM(J5:J11)"  # three rows between: a separate block
        s["L11"], s["L12"], s["L13"] = 70, 9, "=SUM(L5:L11)"
        s["L14"] = "=SUM(L12,L2)"  # L12 is added up elsewhere
        s["N11"], s["N12"], s["N13"] = 70, 0, "=SUM(N5:N11)"  # only a 0 left out
        s["P11"], s["P12"], s["P13"] = 5, 7, "=SUM(P5:P10)"  # two rows left out
        _column(s, "R", [10, 20, 30, 40, 50, 60], start=5)
        s["R11"], s["R12"], s["R13"] = 70, "=SUM(R10:R11)", "=SUM(R5:R11)"  # a subtotal between
        book.results = {"Model!R12": 120}

    report = lint(_snapshot(build), select=["STR003"])
    assert [(f.location, f.references, f.severity) for f in report.findings] == [
        ("Model!C13", ["Model!C12"], "review"),
        ("Model!P13", ["Model!P11", "Model!P12"], "review"),
        ("Model!N13", ["Model!N12"], "info"),  # the report lists review findings first
    ]
    first, last = report.findings[0], report.findings[1]
    assert first.explanation == (
        "Cell C13 on the Model sheet adds up C5:C11, but C12, right above it, holds 480 and isn't "
        "included. Excel doesn't extend a total's range to a row added right above the total."
    )
    assert first.next_step == "If C12 belongs in the total, extend the range to C12."
    assert "but P11:P12, right above it, hold 5 and 7 and aren't included" in last.explanation
    assert report.outcome == "PASS"  # worth a look, never a failure
    assert "STR003" not in selected_rules()  # experimental: off by default


def test_str003_formula_rows_built_like_the_rows_summed():
    def build(book, s):
        _column(s, "B", [10, 13, 16, 19, 22, 25, 28, 31, 34])  # rows 2-10
        _column(s, "C", [4, 5, 6, 7, 8, 9, 10, 11, 12])
        results = {}
        for col in "DFHK":
            for row in range(2, 11):
                s[f"{col}{row}"] = f"=B{row}*C{row}"
                results[f"Model!{col}{row}"] = s[f"B{row}"].value * s[f"C{row}"].value
        s["D11"] = "=SUM(D2:D9)"  # D10 is a revenue line like the others: left out
        s["F11"] = "=SUM(F2:F8)"  # F9 and F10 left out
        s["H11"] = "=SUM(H2:H10)"  # all in
        s["K11"] = "=SUM(K2:K9)"
        s["K12"] = "=SUM(K10,K2)"  # K10 is added up elsewhere
        _column(s, "M", [10, 20, 30, 40, 50, 60], start=2)
        s["M8"], s["M9"] = "=SUM(M6:M7)", "=SUM(M2:M7)"  # a subtotal between: another kind of line
        results["Model!M8"] = 110
        book.results = results

    report = lint(_snapshot(build), select=["STR003"])
    assert [(f.location, f.references) for f in report.findings] == [
        ("Model!D11", ["Model!D10"]),
        ("Model!F11", ["Model!F9", "Model!F10"]),
    ]
    assert "but D10, right above it, holds 408 and isn't included" in report.findings[0].explanation


def test_str003_quiet_when_the_cell_left_out_is_a_total_of_the_rows_above():
    # A part-period subtotal under a total line: E10 holds 360, the sum of
    # E2:E9 typed as a value, and E11 (the last three months) leaves it out as
    # written: adding it would count those rows twice. H10 is an ordinary
    # amount, left out.
    def build(book, s):
        for col in "BEH":
            _column(s, col, [10, 20, 30, 40, 50, 60, 70, 80], start=2)  # rows 2-9
        s["B10"], s["E10"], s["H10"] = "=SUM(B2:B9)", 360, 90  # B10: the full-period total
        s["B11"], s["E11"], s["H11"] = "=SUM(B7:B9)", "=SUM(E7:E9)", "=SUM(H7:H9)"
        book.results = {"Model!B10": 360, "Model!B11": 210, "Model!E11": 210, "Model!H11": 210}

    report = lint(_snapshot(build), select=["STR003"])
    assert [(f.location, f.references) for f in report.findings] == [("Model!H11", ["Model!H10"])]


# ------------------------------------------------------------------ STR004


def test_str004_a_number_typed_into_many_different_formulas():
    def build(book, s):
        _column(s, "B", [100, 200, 300, 400, 500, 600])
        s["C2"] = "=B2*0.0725"  # a tax rate typed into three different formulas
        s["D5"] = "=ROUND(B5*0.0725,0)"
        s["E7"] = "=0.0725*B7+B6"
        for row in range(2, 8):  # copied down: one formula, built one way
            s[f"F{row}"] = f"=B{row}*0.045"
        s["G2"] = "=0.0725*2"  # no cell reference: not counted

    report = lint(_snapshot(build), select=["STR004"])
    assert [(f.location, f.locations, f.constants, f.severity) for f in report.findings] == [
        ("Model!C2", ["Model!C2", "Model!D5", "Model!E7"], ["0.0725"], "info"),  # an advisory
    ]
    assert report.findings[0].explanation == (
        "On the Model sheet, the number 0.0725 is typed into 3 formulas, built 3 different ways "
        "(C2, D5, E7). It may be a fixed constant. If it's an assumption, such as a rate, changing "
        "it means finding every copy, and a copy that's missed keeps the old value without an error."
    )
    assert report.outcome == "PASS"  # worth a look, never a failure
    assert "STR004" not in selected_rules() and "ERR003" not in selected_rules()


def test_str004_quiet_on_units_calendar_numbers_and_positions():
    # Each number below is typed into three differently built formulas, and is
    # a unit, a calendar number or a position, not an assumption.
    def build(book, s):
        _column(s, "B", [100, 200, 300, 400])
        s["C2"], s["C3"], s["C4"] = "=B2/365.25", "=(B3-B2)/365.25", "=365.25*B4+1"  # days a year
        s["D2"], s["D3"], s["D4"] = "=B2*24", "=(B3+B2)*24", "=24/B4"  # hours
        s["E2"], s["E3"], s["E4"] = "=B2*0.0001", "=(B3-B2)/0.0001", "=0.0001+B4"  # basis points
        s["F2"] = "=VLOOKUP(A2,$H$1:$Z$9,17,FALSE)"  # a lookup's column number
        s["F3"] = "=VLOOKUP(A3,$H$1:$Z$9,17,FALSE)*2"
        s["F4"] = "=HLOOKUP(A4,$H$1:$Z$30,17,FALSE)+B4"
        s["G2"], s["G3"] = '=IF(MONTH(B2)=11,B2,0)', '=IF(MONTH(B3)=11,B3*2,0)'  # a month number
        s["G4"] = "=IF(MONTH(B4)=11,1,B4)"
        s["H2"], s["H3"], s["H4"] = "=ROUND(B2*C2,13)", "=ROUND(B3/C3,13)", "=ROUND(B4+C4,13)"  # digits
        s["I2"], s["I3"], s["I4"] = "=IF(YEAR(B2)=2025,B2,0)", "=B3*(2025-A3)", "=2025+B4"  # a year

    assert _found(build, "STR004") == []


# ------------------------------------------------------------------ PERF001


def test_perf001_volatile_functions_grouped_per_sheet():
    def build(book, s):
        s["A1"] = '=INDIRECT("B"&2)'
        s["A2"] = "=OFFSET(B1,1,0)"
        s["A3"] = '=INDIRECT("B"&3)'
        s["A4"] = "=TODAY()"
        s["A5"] = "=SUM(B1:B4)"

    report = lint(_snapshot(build), select=["PERF001"])
    assert [(f.function, f.locations, f.severity) for f in report.findings] == [
        ("INDIRECT", ["Model!A1", "Model!A3"], "info"),  # advisories, all of them
        ("OFFSET", ["Model!A2"], "info"),
        ("TODAY", ["Model!A4"], "info"),
    ]
    assert report.outcome == "PASS"


# ------------------------------------------------------------------ time limit


def test_rules_past_the_time_limit_stop_and_say_so():
    def build(book, s):
        _column(s, "B", [100, 200, 300])
        s["B5"] = "=SUM(B2:B4)"

    snapshot = _snapshot(build)
    assert lint(snapshot).outcome == "PASS"  # no limit by default
    report = lint(snapshot, time_limit=0)  # every rule that looks at a formula stops
    statuses = {c.id: c.status for c in report.checks}
    assert statuses["ERR001"] == statuses["STR001"] == "incomplete"
    assert statuses["ERR006"] == "passed"  # reads only the values shown
    # CALC001 reads stored results only: B5 was saved without one.
    assert [f.code for f in report.findings] == ["CALC001"]
    assert report.outcome == "INCOMPLETE"
    assert report.headline.startswith("No finding reached the failure threshold by the rules that finished")  # CALC001: coverage
    assert "stopped at the time limit." in report.headline
    stopped = next(c for c in report.checks if c.id == "ERR001")
    assert stopped.detail == "Stopped after 0 s: the workbook is too large to finish this rule in time."
    assert any(line.startswith("rules that stopped at the time limit: ERR001") for line in report.not_inspected)


def test_a_problem_found_still_fails_when_other_rules_stop():
    def build(book, s):
        _column(s, "B", [100, 200, 300])
        s["B5"] = "=SUM(B2:B4)"
        s["C1"] = "#DIV/0!"  # a cell showing an error

    snapshot = _snapshot(build)
    report = lint(snapshot, time_limit=0)
    assert report.outcome == "FAIL"  # ERR006 looks at the values, not the formulas
    # ERR006 and CALC001 (a formula saved without a result) only read stored values.
    assert [f.code for f in report.findings] == ["ERR006", "CALC001"]


# ------------------------------------------------------------------ report


def test_report_has_a_check_per_rule_and_plain_language():
    def build(book, s):
        _column(s, "B", [10, 20, "=SUM(B2:B3)"])
        s["B5"] = "=SUM(B2:B4)"
        s["C2"] = ArrayFormula("C2:C3", "=B2:B3*2")

    report = lint(_snapshot(build))
    assert [c.id for c in report.checks] == selected_rules()
    failed = [c for c in report.checks if c.status == "failed"]
    assert [c.id for c in failed] == ["ERR002"] and failed[0].detail == "1 finding"
    assert report.headline == "1 problem found. Review it before sharing this workbook."
    data = report.to_dict()
    assert data["findings"][0]["code"] == "ERR002"
    assert "only the rules listed ran" in data["not_inspected"][-1]


# ------------------------------------------------------------------ attestory lint

runner = CliRunner()


def _save_book(path, build):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Model"
    build(book, sheet)
    book.save(path)
    return path


def _double_count(book, s):
    _column(s, "B", [10, 20, "=SUM(B2:B3)"])
    s["B5"] = "=SUM(B2:B4)"
    s["C2"] = "=B2*1.05"


def _clean(book, s):
    _column(s, "B", [10, 20, "=SUM(B2:B3)"])


def test_cli_exit_codes_text_and_json(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bad = _save_book(tmp_path / "Bad.xlsx", _double_count)
    good = _save_book(tmp_path / "Good.xlsx", _clean)

    result = runner.invoke(app, ["lint", str(good)])
    assert result.exit_code == 0 and "PASS" in result.output

    result = runner.invoke(app, ["lint", str(bad), str(good)])
    assert result.exit_code == 1
    assert "ERR002 Model!B5" in result.output and "Subtotal counted twice" in result.output

    result = runner.invoke(app, ["lint", str(bad), "--json", "--select", "ERR003"])
    assert result.exit_code == 0  # a typed number is worth a look, never a failure
    data = json.loads(result.output)
    (only,) = data["results"]
    assert only["outcome"] == "PASS"
    assert [(f["code"], f["location"]) for f in only["findings"]] == [("ERR003", "Model!C2")]

    result = runner.invoke(app, ["lint", str(bad), "--ignore", "ERR002"])
    assert result.exit_code == 0

    result = runner.invoke(app, ["lint", str(bad), "--select", "NOPE"])
    assert result.exit_code == 2 and "No rule matches 'NOPE'" in result.output

    (tmp_path / "broken.xlsx").write_bytes(b"not a workbook")
    result = runner.invoke(app, ["lint", str(tmp_path / "broken.xlsx")])
    assert result.exit_code == 2 and "couldn't read the workbook" in result.output


def test_cli_reads_settings_from_the_nearest_file(tmp_path, monkeypatch):
    bad = _save_book(tmp_path / "Bad.xlsx", _double_count)
    project = tmp_path / "project" / "sub"
    project.mkdir(parents=True)
    (tmp_path / "project" / "pyproject.toml").write_text(
        '[tool.attestory.lint]\nignore = ["ERR002"]\n', encoding="utf-8"
    )
    monkeypatch.chdir(project)
    result = runner.invoke(app, ["lint", str(bad), "--json"])
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert data["settings"].endswith("pyproject.toml")
    assert "ERR002" not in [c["id"] for c in data["results"][0]["checks"]]

    # .attestory.toml in the same folder wins, and the command line wins over both.
    (tmp_path / "project" / ".attestory.toml").write_text('[lint]\nselect = ["ERR003"]\n', encoding="utf-8")
    data = json.loads(runner.invoke(app, ["lint", str(bad), "--json"]).output)
    assert [c["id"] for c in data["results"][0]["checks"]] == ["ERR003"]
    assert runner.invoke(app, ["lint", str(bad), "--select", "ERR002"]).exit_code == 1

    (tmp_path / "project" / ".attestory.toml").write_text("[lint]\nselect = 3\n", encoding="utf-8")
    result = runner.invoke(app, ["lint", str(bad)])
    assert result.exit_code == 2 and "must be a list of rule codes" in " ".join(result.output.split())


def test_cli_html_receipt_stands_alone(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bad = _save_book(tmp_path / "Bad.xlsx", _double_count)
    good = _save_book(tmp_path / "Good.xlsx", _clean)
    receipt = tmp_path / "receipt.html"
    # The workbooks come from openpyxl, which saves no results (CALC001).
    command = ["lint", str(bad), "--ignore", "CALC001", "--html-report", str(receipt)]
    assert runner.invoke(app, command).exit_code == 1
    html = receipt.read_text(encoding="utf-8")
    # The one report, as compare and the browser make it.
    assert "<h1>Workbook check report</h1>" in html and "FAIL • 1 issue found" in html
    assert "Subtotal counted twice <span class=\"where\">• ERR002 • Model!B5</span>" in html
    assert "Compared with nothing (checked on its own)" in html
    assert "default-src 'none'" in html and "http" not in html.replace("http-equiv", "")

    folder = tmp_path / "receipts"
    runner.invoke(app, ["lint", str(bad), str(good), "--html-report", str(folder)])
    assert sorted(p.name for p in folder.iterdir()) == ["Bad_lint.html", "Good_lint.html"]


def test_python_api_lints_a_file(tmp_path):
    from attestory.core import lint_file

    path = _save_book(tmp_path / "Bad.xlsx", _double_count)
    report = lint_file(path, select=["ERR002"])
    assert report.outcome == "FAIL" and report.findings[0].code == "ERR002"
    assert lint_file(path.read_bytes(), ignore=["ERR"]).outcome == "PASS"


# ------------------------------------------------------------------ in the audit


def _pair(before, after):
    return _snapshot(before), _snapshot(after)


def _sales(book, s):
    _column(s, "A", ["North", "South", "North", "West"])
    _column(s, "B", [10, 20, 30, 40])
    s["D2"] = '=SUMIFS(B2:B5,A2:A5,"North")'


def test_audit_fails_an_edit_that_introduces_a_lint_problem():
    from attestory.core import audit

    def broken(book, s):
        _sales(book, s)
        s["D2"] = '=SUMIFS(B3:B6,A2:A5,"North")'

    report = audit(*_pair(_sales, broken))
    mistakes = [f for f in report.findings if f.code]
    assert [(f.code, f.kind, f.severity) for f in mistakes] == [("ERR001", "ranges_misaligned", "blocking")]
    check = next(c for c in report.checks if c.id == "no_new_formula_mistakes")
    assert check.status == "failed" and check.detail == "1 formula has a mistake the original didn't."
    assert report.outcome == "FAIL"


def test_audit_lists_lint_problems_the_original_had_without_failing():
    from attestory.core import audit

    def broken(book, s):
        _sales(book, s)
        s["D2"] = '=SUMIFS(B3:B6,A2:A5,"North")'

    def broken_and_edited(book, s):
        broken(book, s)
        s["B2"] = 15  # an ordinary edit elsewhere

    report = audit(*_pair(broken, broken_and_edited))
    (mistake,) = [f for f in report.findings if f.code]
    assert mistake.severity == "info" and mistake.explanation.endswith("The original workbook already had this.")
    assert next(c for c in report.checks if c.id == "no_new_formula_mistakes").status == "passed"
    assert report.outcome == "PASS"


def test_audit_matches_problems_with_the_original_after_inserted_rows():
    from attestory.core import audit

    def broken(book, s):
        s["A1"] = "Region"
        _sales(book, s)
        s["D2"] = '=SUMIFS(B3:B6,A2:A5,"North")'

    def row_inserted(book, s):
        # A row inserted above the data: everything moved down one row.
        s["A1"] = "Region"
        _column(s, "A", ["North", "South", "North", "West"], start=3)
        _column(s, "B", [10, 20, 30, 40], start=3)
        s["D3"] = '=SUMIFS(B4:B7,A3:A6,"North")'

    report = audit(*_pair(broken, row_inserted))
    mistakes = [f for f in report.findings if f.code]
    assert [(f.location, f.severity) for f in mistakes] == [("Model!D3", "info")]


def test_compare_reports_the_new_lint_problem(tmp_path):
    from edit_check import check_edit

    original = _save_book(tmp_path / "Sales.xlsx", _sales).read_bytes()

    def broken(book, s):
        _sales(book, s)
        s["D2"] = '=SUMIFS(B3:B6,A2:A5,"North")'

    edited = _save_book(tmp_path / "Sales (edited).xlsx", broken).read_bytes()
    report = check_edit(original, edited, "Sales.xlsx")
    finding = next(f for f in report["findings"] if f.get("code") == "ERR001")
    assert finding["kind"] == "ranges_misaligned" and finding["location"] == "Model!D2"
    assert finding["severity"] == "blocking"
    assert finding["after"]["formula"] == '=SUMIFS(B3:B6,A2:A5,"North")'
    assert report["outcome"] == "FAIL"


def test_audit_doesnt_list_a_number_replaced_by_text_twice():
    from attestory.core import audit

    def numbers(book, s):
        _column(s, "B", [1, 2, 3, 4, 5, 6])

    def one_as_text(book, s):
        _column(s, "B", [1, 2, "3", 4, 5, 6])

    report = audit(*_pair(numbers, one_as_text))
    kinds = [f.kind for f in report.findings if f.location == "Model!B4"]
    assert kinds == ["number_stored_as_text"]


# A finding the original had at the same place is old only when it is no worse
# than it was: same rule, no higher severity, nothing out of order or out of
# line that the original didn't already have. Each pair: the original, the
# edit, and the compare outcome with the lint findings it must list.


def _rates(keys, result, *, top=1, sheet="Model", note="Notes"):
    """Approximate MATCH on the keys in column A, with its saved result."""

    def build(book, s):
        s.title = sheet
        _column(s, "A", keys, start=top)
        s[f"F{top}"] = note
        s[f"D{top}"] = f"=MATCH(7,A{top}:A{top + len(keys) - 1},1)"
        book.results = {f"{sheet}!D{top}": result}

    return build


_HEADED_KEYS = ["Rate", 2, 5, 8, 11, 14]  # only the heading is out of order: WARNING
_UNSORTED_KEYS = ["Rate", 2, 9, 8, 11, 14]  # 9 before 8: ERROR
_WORSE_KEYS = ["Rate", 2, 9, 8, 11, 10]  # and 11 before 10 too


def _sums_by_region(formulas, results, *, note="Notes"):
    """SUMIFS over regions in A and amounts in B, with their saved results."""

    def build(book, s):
        _column(s, "A", ["East", "West", "East", "North", "East", "West", "East"])
        _column(s, "B", [12, 23, 34, 45, 56, 67, 78])
        _column(s, "C", ["East", "West"])
        s["F1"] = note
        for ref, formula in formulas.items():
            s[ref] = formula
        book.results = {f"Model!{ref}": value for ref, value in results.items()}

    return build


def _two_tables(a_keys, b_keys, *, note="Notes"):
    """One formula looking up two tables, A and B, with its saved result."""

    def build(book, s):
        _column(s, "A", a_keys, start=1)
        _column(s, "B", b_keys, start=1)
        s["F1"] = note
        s["D1"] = "=MATCH(7,A1:A6,1)+MATCH(7,B1:B6,1)"
        book.results = {"Model!D1": 4}

    return build


_OFF_BY_ONE = '=SUMIFS(B3:B6,A2:A5,"East")'
# The criteria start one row above the sum range, and one row below it.
_TWO_OFFSETS = '=SUMIFS(B3:B6,A2:A5,"East",A4:A7,"East")'
_COPIED = "=SUMIFS($B$3:$B$6,$A$2:$A$5,C{row})"  # copied down: one finding for the copies

EVIDENCE_PAIRS = {
    # WARNING -> ERROR at the same place: the edit made the keys unsorted.
    "lookup_heading_to_unsorted": (
        _rates(_HEADED_KEYS, 3), _rates(_UNSORTED_KEYS, 2),
        "FAIL", [("ERR005", "Model!D1", "blocking")],
    ),
    # ERROR -> ERROR, the same keys out of order; an unrelated edit elsewhere.
    "lookup_unsorted_unchanged": (
        _rates(_UNSORTED_KEYS, 2), _rates(_UNSORTED_KEYS, 2, note="Checked"),
        "PASS", [("ERR005", "Model!D1", "info")],
    ),
    # ERROR -> WARNING: the edit sorted the keys; only the heading is left.
    "lookup_unsorted_to_heading": (
        _rates(_UNSORTED_KEYS, 2), _rates(_HEADED_KEYS, 3),
        "PASS", [("ERR005", "Model!D1", "info")],
    ),
    # ERROR -> another ERROR at the same place: more keys out of order.
    "lookup_unsorted_worse": (
        _rates(_UNSORTED_KEYS, 2), _rates(_WORSE_KEYS, 2),
        "FAIL", [("ERR005", "Model!D1", "blocking")],
    ),
    # The same unsorted keys, moved down by two inserted rows.
    "lookup_unsorted_rows_inserted": (
        _rates(_UNSORTED_KEYS, 2), _rates(_UNSORTED_KEYS, 2, top=3),
        "PASS", [("ERR005", "Model!D3", "info")],
    ),
    # The same unsorted keys on a renamed sheet.
    "lookup_unsorted_sheet_renamed": (
        _rates(_UNSORTED_KEYS, 2), _rates(_UNSORTED_KEYS, 2, sheet="Rates"),
        "PASS", [("ERR005", "Rates!D1", "info")],
    ),
    # ERR001: ranges 1 row apart, then 3 rows apart, in the same formula.
    "ranges_one_to_three_rows": (
        _sums_by_region({"D2": _OFF_BY_ONE}, {"D2": 68}),
        _sums_by_region({"D2": '=SUMIFS(B5:B8,A2:A5,"East")'}, {"D2": 112}),
        "FAIL", [("ERR001", "Model!D2", "blocking")],
    ),
    # ERROR -> ERROR, unchanged, with an unrelated edit.
    "ranges_unchanged": (
        _sums_by_region({"D2": _OFF_BY_ONE}, {"D2": 68}),
        _sums_by_region({"D2": _OFF_BY_ONE}, {"D2": 68}, note="Checked"),
        "PASS", [("ERR001", "Model!D2", "info")],
    ),
    # Two copies out of line; the edit fixes the first. The second, where the
    # finding now starts, was already there.
    "ranges_first_copy_fixed": (
        _sums_by_region({"D2": _COPIED.format(row=2), "D3": _COPIED.format(row=3)}, {"D2": 68, "D3": 34}),
        _sums_by_region({"D2": "=SUMIFS($B$2:$B$5,$A$2:$A$5,C2)", "D3": _COPIED.format(row=3)}, {"D2": 46, "D3": 34}),
        "PASS", [("ERR001", "Model!D3", "info")],
    ),
    # One copy out of line, copied to a new cell: a new copy of the mistake.
    "ranges_copied_to_new_cell": (
        _sums_by_region({"D2": _COPIED.format(row=2)}, {"D2": 68}),
        _sums_by_region({"D2": _COPIED.format(row=2), "D3": _COPIED.format(row=3)}, {"D2": 68, "D3": 34}),
        "FAIL", [("ERR001", "Model!D2", "blocking")],
    ),
    # One cell, two findings of one rule (two tables looked up, two offsets):
    # each is matched with the original's finding for the same table or offset.
    "lookups_two_tables_unchanged": (
        _two_tables(_UNSORTED_KEYS, _HEADED_KEYS), _two_tables(_UNSORTED_KEYS, _HEADED_KEYS, note="Checked"),
        "PASS", [("ERR005", "Model!D1", "info"), ("ERR005", "Model!D1", "info")],
    ),
    "lookups_two_tables_one_worse": (
        _two_tables(_UNSORTED_KEYS, _HEADED_KEYS), _two_tables(_UNSORTED_KEYS, _UNSORTED_KEYS),
        "FAIL", [("ERR005", "Model!D1", "blocking"), ("ERR005", "Model!D1", "info")],
    ),
    "ranges_two_offsets_unchanged": (
        _sums_by_region({"D2": _TWO_OFFSETS}, {"D2": 68}),
        _sums_by_region({"D2": _TWO_OFFSETS}, {"D2": 68}, note="Checked"),
        "PASS", [("ERR001", "Model!D2", "info"), ("ERR001", "Model!D2", "info")],
    ),
    "ranges_second_offset_added": (
        _sums_by_region({"D2": _OFF_BY_ONE}, {"D2": 68}),
        _sums_by_region({"D2": _TWO_OFFSETS}, {"D2": 68}),
        "FAIL", [("ERR001", "Model!D2", "blocking"), ("ERR001", "Model!D2", "info")],
    ),
}


def test_each_finding_in_a_shared_cell_is_matched_with_its_own():
    from attestory.core import audit

    def shown(name):
        before, after, _, _ = EVIDENCE_PAIRS[name]
        return [(f.severity, f.range, f.direction) for f in audit(*_pair(before, after)).findings if f.code]

    # B's keys went out of order; A's were already.
    assert shown("lookups_two_tables_one_worse") == [("blocking", "B1:B6", None), ("info", "A1:A6", None)]
    # The criteria range one row below the sum range is new; the one above was there.
    assert shown("ranges_second_offset_added") == [("blocking", "B3:B6", "below"), ("info", "B3:B6", "above")]


@pytest.mark.parametrize("name", sorted(EVIDENCE_PAIRS))
def test_audit_compares_lint_findings_by_what_they_show(name):
    from attestory.core import audit

    before, after, outcome, expected = EVIDENCE_PAIRS[name]
    report = audit(*_pair(before, after))
    assert [(f.code, f.location, f.severity) for f in report.findings if f.code] == expected
    assert report.outcome == outcome


def test_a_finding_that_got_milder_is_still_the_originals():
    from attestory.core import audit

    report = audit(*_pair(_rates(_UNSORTED_KEYS, 2), _rates(_HEADED_KEYS, 3)))
    (finding,) = [f for f in report.findings if f.code]
    assert finding.severity == "info"
    assert finding.explanation.endswith("The original workbook already had this.")
    assert next(c for c in report.checks if c.id == "no_new_formula_mistakes").status == "passed"


def test_what_findings_show_stays_out_of_the_json():
    from attestory.core import audit

    before, after, _, _ = EVIDENCE_PAIRS["lookup_unsorted_unchanged"]
    finding = next(f for f in audit(*_pair(before, after)).to_dict()["findings"] if f.get("code"))
    assert set(finding) <= {
        "kind", "location", "severity", "title", "explanation", "next_step", "after", "range",
        "references", "code", "function", "detail", "header", "direction", "count", "locations",
        "key_type",  # documented in docs/JSON.md: the type of keys whose order was checked
    }


# ------------------------------------------------------------------ ERR007


def test_circular_references_are_found_once_per_loop():
    def build(book, s):
        s["A1"], s["B1"], s["C1"] = "=B1+1", "=C1*2", "=A1"  # a loop of three
        s["D1"] = "=A1"  # uses the loop, isn't part of it
        _column(s, "F", [10, 20, 30])
        s["F5"] = "=SUM(F2:F5)"  # a total that includes itself
        other = book.create_sheet("Other")
        other["A1"] = "=Model!G1"
        s["G1"] = "=Other!A1*2"  # across sheets

    report = lint(_snapshot(build), select=["ERR007"])
    found = [(f.severity, f.title, f.locations) for f in report.findings]
    assert found == [
        ("blocking", "Circular reference", ["Model!A1", "Model!B1", "Model!C1"]),
        ("blocking", "Circular reference", ["Model!G1", "Other!A1"]),
        ("blocking", "Formula uses its own result", ["Model!F5"]),
    ]
    assert report.outcome == "FAIL"
    assert "3 cells on the Model sheet depend on each other in a loop (A1, B1, C1)" in report.findings[0].explanation
    assert "2 cells depend on each other in a loop (Model!G1, Other!A1)" in report.findings[1].explanation
    assert report.findings[2].explanation.startswith("Cell F5 on the Model sheet has the formula =SUM(F2:F5)")


def test_position_only_references_are_not_loops():
    def build(book, s):
        # Running counters and positions: Excel doesn't call these circular.
        _column(s, "A", [f"=ROWS($A$2:A{row})" for row in range(2, 6)])
        s["B2"], s["C2"], s["D2"] = "=ROW(B2)", "=COLUMNS($A2:C2)", "=CELL(\"address\",D2)"
        s["E2"] = "=IF(ISREF(E2),1,0)"

    assert _found(build, "ERR007") == []


def test_dynamic_endpoint_anchor_is_not_a_circular_input():
    def build(book, s):
        s["B9"] = "=SUM(B5:OFFSET(B9,-1,))"
        s["C9"] = "=SUM(C5:C9)"

    assert _found(build, "ERR007") == [("ERR007", "circular_reference", "Model!C9")]


def test_a_let_formula_can_be_part_of_a_loop():
    def build(book, s):
        # Excel saves LET's variables as _xlpm.name. They hold values, not cells,
        # so they don't hide the cells the formula reads.
        s["A1"] = "=_xlfn.LET(_xlpm.rate,0.1,A1*_xlpm.rate)"  # reads itself
        s["C1"] = "=_xlfn.LET(_xlpm.other,D1,_xlpm.other+1)"
        s["D1"] = "=C1*2"
        s["F1"] = "=_xlfn.LET(_xlpm.x,B1,_xlpm.x*2)"  # no loop

    assert _found(build, "ERR007") == [
        ("ERR007", "circular_reference", "Model!A1"), ("ERR007", "circular_reference", "Model!C1"),
    ]


def test_a_lookup_over_its_own_column_is_a_loop():
    def build(book, s):
        _column(s, "A", ["x", "y", "z"])
        s["B2"] = "=INDEX(B:B,3)"  # Excel reads the whole of B: B2 included

    assert _found(build, "ERR007") == [("ERR007", "circular_reference", "Model!B2")]


def test_the_same_loop_copied_down_is_one_finding():
    def build(book, s):
        for row in range(5, 10):  # D needs E and E needs D, on every row
            s[f"D{row}"] = f"=E{row}*0.1+B{row}"
            s[f"E{row}"] = f"=D{row}+C{row}"
        s["M2"], s["N2"] = "=N2+1", "=M2*2"  # another loop, of another shape

    report = lint(_snapshot(build), select=["ERR007"])
    assert [(f.location, len(f.locations)) for f in report.findings] == [("Model!M2", 2), ("Model!D5", 10)]
    repeated = report.findings[1]
    assert repeated.locations[:4] == ["Model!D5", "Model!E5", "Model!D6", "Model!E6"]
    assert repeated.explanation.startswith(
        "The same loop repeats 5 times on the Model sheet: D5 and E5 depend on each other, as do "
        "D6 and E6, D7 and E7 and 2 more. Each result needs the others first."
    )
    assert repeated.severity == "blocking"


def test_a_loop_only_through_if_results_is_a_warning():
    def build(book, s):
        s["A1"], s["B1"] = "=IF($E$1,B1,0)+1", "=A1*2"  # only through an IF's result
        s["A3"], s["B3"] = "=B3+1", "=A3*2"  # a loop whichever way conditions go
        s["A5"], s["B5"] = "=IF(B5>0,1,0)", "=A5+1"  # through an IF's condition: always evaluated

    report = lint(_snapshot(build), select=["ERR007"])
    assert [(f.location, f.severity) for f in report.findings] == [
        ("Model!A3", "blocking"), ("Model!A5", "blocking"), ("Model!A1", "review"),
    ]
    assert "runs only through the results of IF functions" in report.findings[2].explanation
    assert "Excel still reports a circular reference" in report.findings[2].explanation


def test_formulas_using_their_own_result_are_grouped_per_sheet_and_deliberate_with_iteration():
    def build(book, s):
        book.calculation.iterate = True
        _column(s, "A", ["x", "y", "z"])
        # A timestamp that keeps its first value: needs iterative calculation.
        _column(s, "B", [f'=IF(A{r}="","",IF(B{r}="",NOW(),B{r}))' for r in range(2, 5)])

    report = lint(_snapshot(build), select=["ERR007"])
    [finding] = report.findings
    assert (finding.severity, finding.title, finding.locations) == (
        "review", "3 formulas use their own result", ["Model!B2", "Model!B3", "Model!B4"]
    )
    assert "Iterative calculation is on in this workbook" in finding.explanation
    assert report.outcome == "PASS"


# A loop's severity is its own: formulas that each use their own result are
# grouped only with others of the same kind (through IF results or not), so an
# unrelated formula never changes how another loop is classed.


def _own_results(formulas: dict, *, iterate=False):
    def build(book, s):
        book.calculation.iterate = iterate
        s["C1"] = False
        for ref, formula in formulas.items():
            s[ref] = formula

    return build


_IF_ONLY = {"A1": "=IF(C1,A1,0)"}  # uses itself only through an IF result: warning
_FIRM = {"B2": "=B2+1"}  # uses itself whatever happens: error


def _err007(build) -> tuple[str, list]:
    report = lint(_snapshot(build), select=["ERR007"])
    return report.outcome, [(f.severity, f.locations) for f in report.findings]


def test_err007_an_unrelated_error_doesnt_escalate_a_warning():
    assert _err007(_own_results(_IF_ONLY)) == ("PASS", [("review", ["Model!A1"])])
    assert _err007(_own_results({**_IF_ONLY, **_FIRM})) == (
        "FAIL", [("blocking", ["Model!B2"]), ("review", ["Model!A1"])],
    )


def test_err007_an_unrelated_warning_doesnt_downgrade_an_error():
    assert _err007(_own_results(_FIRM)) == ("FAIL", [("blocking", ["Model!B2"])])
    assert _err007(_own_results({**_FIRM, **_IF_ONLY})) == (
        "FAIL", [("blocking", ["Model!B2"]), ("review", ["Model!A1"])],
    )


def test_err007_each_finding_describes_only_its_own_formulas():
    report = lint(_snapshot(_own_results({**_IF_ONLY, **_FIRM})), select=["ERR007"])
    firm, if_only = report.findings
    assert firm.explanation.startswith("Cell B2 on the Model sheet has the formula =B2+1")
    assert "Excel can't calculate" in firm.explanation and "IF" not in firm.explanation
    assert if_only.explanation.startswith("Cell A1 on the Model sheet has the formula =IF(C1,A1,0)")
    assert "runs only through the results of IF functions" in if_only.explanation
    assert "can't calculate" not in if_only.explanation  # not claimed active without evidence


def test_err007_grouping_keeps_every_cell_of_each_kind():
    report = lint(_snapshot(_own_results({
        "A1": "=IF(C1,A1,0)", "A3": "=IF(C1,A3*2,1)",  # through IF results
        "B2": "=B2+1", "B4": "=B4*2",  # whatever happens
    })), select=["ERR007"])
    assert [(f.severity, f.title, f.locations) for f in report.findings] == [
        ("blocking", "2 formulas use their own result", ["Model!B2", "Model!B4"]),
        ("review", "2 formulas use their own result", ["Model!A1", "Model!A3"]),
    ]
    assert report.findings[1].explanation.startswith(
        "2 formulas on the Model sheet each use their own result (A1, A3), as A1 does with =IF(C1,A1,0)."
    )


def test_err007_with_iteration_on_both_kinds_stay_apart():
    report = lint(_snapshot(_own_results({**_IF_ONLY, **_FIRM}, iterate=True)), select=["ERR007"])
    assert [(f.severity, f.locations) for f in report.findings] == [
        ("review", ["Model!A1"]), ("review", ["Model!B2"]),
    ]
    for finding in report.findings:
        assert "Iterative calculation is on in this workbook" in finding.explanation
    if_only, firm = report.findings
    assert "runs only through the results of IF functions" in if_only.explanation
    assert "IF functions" not in firm.explanation
    assert report.outcome == "PASS"


# Conditionality (a loop only through IF results) and iterative calculation
# are independent: each is said, and kept in the JSON, whatever the other.

_IF_SENTENCE = (
    "The loop runs only through the results of IF functions, so it matters only when the "
    "conditions pick those results."
)
_ITERATIVE_SENTENCE = (
    "Iterative calculation is on in this workbook, so the loop may be deliberate (interest on "
    "an average balance, for example): Excel repeats the calculation up to its iteration limit, "
    "and the results may not settle."
)
_UNCALCULABLE = "Excel can't calculate it"
_EXCEL_WARNS = "Excel still reports a circular reference"


@pytest.mark.parametrize(
    ("formulas", "iterate", "severity", "said", "not_said"),
    [
        (_FIRM, False, "blocking", [_UNCALCULABLE], [_IF_SENTENCE, _ITERATIVE_SENTENCE]),
        (_IF_ONLY, False, "review", [_IF_SENTENCE, _EXCEL_WARNS], [_ITERATIVE_SENTENCE, _UNCALCULABLE]),
        (_FIRM, True, "review", [_ITERATIVE_SENTENCE], [_IF_SENTENCE, _UNCALCULABLE]),
        # With iteration on Excel doesn't warn: it iterates, so that sentence goes.
        (_IF_ONLY, True, "review", [_IF_SENTENCE, _ITERATIVE_SENTENCE], [_UNCALCULABLE, _EXCEL_WARNS]),
    ],
    ids=["unconditional", "conditional", "unconditional-iterative", "conditional-iterative"],
)
def test_err007_conditional_and_iterative_are_both_said(formulas, iterate, severity, said, not_said):
    (finding,) = lint(_snapshot(_own_results(formulas, iterate=iterate)), select=["ERR007"]).findings
    assert finding.severity == severity
    for sentence in said:
        assert sentence in finding.explanation
    for sentence in not_said:
        assert sentence not in finding.explanation
    assert "until the results settle" not in finding.explanation  # no promise it converges
    if formulas is _IF_ONLY and iterate:
        assert finding.explanation.index(_IF_SENTENCE) < finding.explanation.index(_ITERATIVE_SENTENCE)
        assert finding.next_step == (
            "Check whether the conditions can pick those results together; if they can, check "
            "the loop is intended and its results settle."
        )


def test_err007_conditional_and_iterative_are_in_the_json():
    found = {}
    for name, formulas in (("conditional", _IF_ONLY), ("unconditional", _FIRM)):
        for iterate in (False, True):
            report = lint(_snapshot(_own_results(formulas, iterate=iterate)), select=["ERR007"])
            (finding,) = report.to_dict()["findings"]
            found[(name, iterate)] = (finding["through_if"], finding["iterative"])
    assert found == {
        ("conditional", False): (True, False), ("conditional", True): (True, True),
        ("unconditional", False): (False, False), ("unconditional", True): (False, True),
    }


def test_err007_a_connected_loop_stays_one_finding():
    # D1 and E1 need each other whatever happens; F1 joins the loop only
    # through an IF result. One loop: one finding, an error.
    build = _own_results({"D1": "=E1+F1", "E1": "=D1*2", "F1": "=IF(C1,D1,0)"})
    assert _err007(build) == ("FAIL", [("blocking", ["Model!D1", "Model!E1", "Model!F1"])])


def test_err007_copied_loops_through_if_and_not_are_separate_findings():
    formulas = {}
    for row in (1, 2, 3):  # D needs E through an IF result; G and H need each other
        formulas[f"D{row}"], formulas[f"E{row}"] = f"=IF($C$1,E{row},0)", f"=D{row}+1"
        formulas[f"G{row}"], formulas[f"H{row}"] = f"=H{row}+1", f"=G{row}*2"
    report = lint(_snapshot(_own_results(formulas)), select=["ERR007"])
    assert [(f.severity, f.location, len(f.locations)) for f in report.findings] == [
        ("blocking", "Model!G1", 6), ("review", "Model!D1", 6),
    ]


def test_err007_cli_json_and_html_class_each_formula_the_same(tmp_path):
    from attestory.core.receipt import receipt_body

    path = tmp_path / "loops.xlsx"
    path.write_bytes(_bytes(_own_results({**_IF_ONLY, **_FIRM})))
    text = " ".join(CliRunner().invoke(app, ["lint", str(path), "--select", "ERR007"]).output.split())
    assert "FAIL" in text and "1 error, 1 warning" in text
    assert "ERROR ERR007 Model!B2" in text and "WARNING ERR007 Model!A1" in text
    data = json.loads(CliRunner().invoke(app, ["lint", str(path), "--select", "ERR007", "--json"]).output)
    result = data["results"][0]
    assert result["outcome"] == "FAIL"
    assert [(f["severity"], f["locations"]) for f in result["findings"]] == [
        ("blocking", ["Model!B2"]), ("review", ["Model!A1"]),
    ]
    html = receipt_body(result)
    assert ">error</span>" in html and ">warning</span>" in html
    assert html.index("=B2+1") < html.index("=IF(C1,A1,0)")  # the error first, then the warning


# ------------------------------------------------------------------ CALC001


def test_formulas_without_saved_results_are_worth_a_look():
    def build(book, s):
        _column(s, "A", [1, 2, 3])
        _column(s, "B", ["=A2*2", "=A3*2", "=A4*2"])  # openpyxl saves no results
        book.create_sheet("Notes")["A1"] = "text only"

    report = lint(_snapshot(build), select=["CALC001"])
    [finding] = report.findings
    assert (finding.severity, finding.title, finding.locations) == (
        "info", "3 formulas without saved results", ["Model!B2", "Model!B3", "Model!B4"]
    )
    assert "previews, other apps and code that read the file see them as empty" in finding.explanation
    assert report.outcome == "PASS"


# ------------------------------------------------------------------ REF001


def test_sheet_names_typed_in_indirect_are_worth_a_look():
    def build(book, s):
        s.title = "Front"
        book.create_sheet("Data")["A1"] = 1
        book.create_sheet("Q1 Plan")["B1"] = 2
        s["A3"] = 1
        s["B2"] = '=INDIRECT("Data!A"&ROW())'
        s["B3"] = "=INDIRECT(\"'Q1 Plan'!B\"&A3)"
        s["B4"] = '=INDIRECT(A4&"!B2")'  # the name comes from a cell: fine
        s["B5"] = '=INDIRECT("Old!A1")'  # no such sheet: already #REF!, ERR006's job
        s["B6"] = '=INDIRECT("[Book.xlsx]Data!A1")'  # another workbook
        s["B7"] = '="Data!A1"'  # text, but not read through INDIRECT

    report = lint(_snapshot(build), select=["REF001"])
    [finding] = report.findings
    assert (finding.severity, finding.locations, finding.references) == (
        "review", ["Front!B2", "Front!B3"], ["Data", "Q1 Plan"]
    )
    assert finding.explanation.startswith(
        "2 formulas on the Front sheet read the Data and Q1 Plan sheets through INDIRECT"
    )
    assert report.outcome == "PASS"


# ------------------------------------------------------------------ PERF002


def test_whole_columns_in_array_calculations_are_reported_off_by_default():
    def build(book, s):
        _column(s, "A", ["x", "y"])
        _column(s, "C", [1, 2])
        s["E1"] = '=SUMPRODUCT((A:A="x")*C:C)'
        s["E2"] = "=SUMPRODUCT(A2:A3,C2:C3)"  # bounded ranges: fine
        s["E3"] = '=SUMIFS(C:C,A:A,"x")+VLOOKUP("x",A:C,3,FALSE)'  # these stop at the used rows
        s["E4"] = ArrayFormula("E4", '=SUM(IF(A:A="x",$3:$3))')
        # Whole lines given to INDEX, lookups and ROW in an array formula are cheap.
        s["E5"] = ArrayFormula("E5", '=INDEX(C:C,SMALL(IF(A2:A3="x",ROW($1:$10)),1))')
        s["E6"] = ArrayFormula("E6", '=SUM(VLOOKUP(A2:A3,A:C,3,FALSE))')

    assert "PERF002" not in selected_rules()
    report = lint(_snapshot(build), select=["PERF002"])
    [finding] = report.findings
    assert (finding.severity, finding.locations, finding.references) == (
        "info", ["Model!E1", "Model!E4"], ["A:A", "C:C", "$3:$3"]
    )
    assert "Excel works through every row of a whole column" in finding.explanation


# ------------------------------------------------------------------ COMP001


def test_functions_older_excel_lacks_are_reported_off_by_default():
    def build(book, s):
        _column(s, "A", [1, 2])
        s["B1"] = "=_xlfn.XLOOKUP(1,A2:A3,A2:A3)"
        s["B2"] = "=_xlfn.LET(x,1,_xlfn.VSTACK(x,2))"
        s["B3"] = "=IFERROR(VLOOKUP(1,A2:A3,1,FALSE),0)"  # in every Excel
        book.create_sheet("Other")["A1"] = "=_xlfn._xlws.FILTER(Model!A2:A3,Model!A2:A3>1)"

    assert "COMP001" not in selected_rules()
    report = lint(_snapshot(build), select=["COMP001"])
    found = [(f.location, f.references, f.explanation.split(". ")[0]) for f in report.findings]
    assert found == [
        ("Model!B1", ["XLOOKUP", "VSTACK", "LET"], (
            "2 formulas on the Model sheet use XLOOKUP, VSTACK and LET (B1, B2), which need Excel 2024 "
            "or Microsoft 365"
        )),
        ("Other!A1", ["FILTER"], (
            "Cell A1 on the Other sheet uses FILTER (=_xlfn._xlws.FILTER(Model!A2:A3,Model!A2:A3>1)), "
            "which needs Excel 2021 or Microsoft 365"
        )),
    ]


# ------------------------------------------------------------------ ERR009


def test_err009_dates_typed_as_text_depend_on_regional_settings():
    def build(book, s):
        s["A1"] = 100
        s["B1"] = '="03/01/2026"-"02/01/2026"'  # 1 Mar - 1 Feb, or 3 Jan - 2 Jan
        s["B2"] = '=A1-"1-2-26"'
        s["B3"] = '=SUMIFS(A1:A9,A1:A9,">=04/05/2026")'  # inside a criterion
        s["B4"] = '=A1-"2026-02-01"'  # ISO: one reading
        s["B5"] = '=A1-"13/02/2026"'  # 13 can't be a month: one reading
        s["B6"] = '=A1-"05/05/2026"'  # the same day either way
        s["B7"] = '=A1-DATE(2026,2,1)'
        s["B8"] = '="Due 01/02/2026"'  # text with a date in it, not a date
        s["B9"] = '="01/02/2026"'  # shown as typed: nothing reads it as a date
        other = book.create_sheet("Other")
        other["C2"] = '=YEAR("7/4/09")'

    report = lint(_snapshot(build), select=["ERR009"])
    found = {f.location: f for f in report.findings}
    assert sorted(found) == ["Model!B1", "Other!C2"]
    model = found["Model!B1"]
    assert (model.severity, model.locations, model.references) == (
        "review", ["Model!B1", "Model!B2", "Model!B3"], ["03/01/2026", "02/01/2026", "1-2-26", "04/05/2026"]
    )
    assert model.title == "3 formulas with dates typed as text"
    assert model.explanation.startswith(
        '3 formulas on the Model sheet (B1, B2, B3) have dates typed as text: "03/01/2026", "02/01/2026" '
        'and 2 more. Excel reads such text by the computer\'s regional settings: "03/01/2026" is '
        "1 March 2026 in the United States and 3 January 2026 in most other countries"
    )
    assert model.next_step == "Use DATE(year, month, day), or a cell holding the date, instead."
    single = found["Other!C2"]
    assert single.title == "Date typed as text"
    assert single.explanation.startswith(
        'Cell C2 on the Other sheet has the formula =YEAR("7/4/09"), with the date typed as text "7/4/09". '
        "Excel reads such text by the computer's regional settings: it is 4 July 2009 in the United States "
        "and 7 April 2009 in most other countries"
    )
    assert report.outcome == "PASS"  # worth a look: it works where it was written


# ------------------------------------------------------------------ STR001 look-alikes


def test_formulas_spelled_differently_follow_the_pattern():
    def build(book, s):
        _column(s, "A", [1, "=+A2+1", "=A3+1", "=+A4+1", "=+A5+1"])  # =A3+1 is =+A3+1
        s["C2"], s["D2"], s["E2"], s["F2"] = "=A2*2", "=B2*2", "=(C2*2)", "=D2*2"  # =(C2*2) is =C2*2

    assert _found(build, "STR001") == []


def test_a_cell_reading_the_cells_that_set_the_pattern_is_not_a_break():
    def build(book, s):
        for col in "BC":
            _column(s, col, [10, 20, 30])
            s[f"{col}5"] = f"=SUM({col}2:{col}4)"
        s["D5"] = "=C5-B5"  # a variance of the two totals beside it
        s["B1"] = 0.05
        s["D8"] = 100
        for col, previous in zip("EFGH", "DEFG"):
            s[f"{col}8"] = f"={previous}8*(1+$B$1)"
        s["G8"] = "=F8*1.05"  # reads only the cell before it: still a break

    assert _found(build, "STR001") == [("STR001", "inconsistent_with_neighbours", "Model!G8")]


def test_cells_that_break_their_pattern_the_same_way_are_one_finding():
    def build(book, s):
        for row in range(2, 12):
            s[f"A{row}"] = row * 100
            for col in "BCD":
                s[f"{col}{row}"] = f"=$A{row}/31"
        for row in (3, 6, 9):
            s[f"C{row}"] = f"=$A{row}/30"  # the same break three times
        s["D11"] = "=$A11/28"  # another break

    report = lint(_snapshot(build), select=["STR001"])
    found = [(f.title, f.location, f.locations) for f in report.findings]
    assert found == [
        ("3 formulas differ from their neighbours", "Model!C3", ["Model!C3", "Model!C6", "Model!C9"]),
        ("Formula differs from its neighbours", "Model!D11", None),
    ]
    assert report.findings[0].explanation.startswith(
        "3 cells on the Model sheet (C3, C6, C9) break the pattern of their neighbours the same way: "
        "C3 has the formula =$A3/30, but its neighbours B3, D3 follow a pattern that would read =$A3/31 there."
    )


def test_lowercase_self_reference():
    def build(book, sheet):
        sheet["D2"] = "=d2+1"
        sheet["D3"] = "=ROW(d3)"
        sheet["D4"] = '="d4"'

    assert [f.location for f in lint(_snapshot(build), select=["ERR007"]).findings] == ["Model!D2"]


# ------------------------------------------------------------------ LET

# Excel saves LET as _xlfn.LET and its variables as _xlpm.name.
def _let(*pairs_and_body):
    return "=_xlfn.LET(" + ",".join(pairs_and_body) + ")"


def test_rules_read_a_let_variable_as_what_it_holds():
    def found(code, formulas, **values):
        def build(book, s):
            _column(s, "A", ["x", "y"] * 5)
            _column(s, "B", list(range(10, 110, 10)))
            for ref, value in {**values, **formulas}.items():
                s[ref] = value

        return [location for _, _, location in _found(build, code)]

    # The ranges a SUMIF lines up, held in variables.
    assert found("ERR001", {"E2": _let("_xlpm.k", "A2:A10", "_xlpm.v", "B3:B11", 'SUMIF(_xlpm.k,"x",_xlpm.v)')}) \
        == ["Model!E2"]
    # One cell, held in a variable, added twice.
    assert found("ERR002", {"E2": _let("_xlpm.a", "B3", "B2+_xlpm.a+B4+_xlpm.a")}) == ["Model!E2"]
    # An approximate lookup on a table that isn't sorted.
    unsorted = {"C2": 5, "C3": 1, "C4": 9, "C5": 3}
    assert found("ERR005", {"E2": _let("_xlpm.t", "C2:D5", "VLOOKUP(4,_xlpm.t,2,TRUE)")}, **unsorted) == ["Model!E2"]
    # A total that stops short of the number above it.
    assert found("STR003", {"B12": _let("_xlpm.r", "B2:B10", "SUM(_xlpm.r)")}) == ["Model!B12"]
    assert found("PERF002", {"E2": _let("_xlpm.a", "A:A", "SUMPRODUCT((_xlpm.a=\"x\")*B:B)")}) == ["Model!E2"]
    assert found("REF001", {"E2": _let("_xlpm.s", '"Model!B2"', "INDIRECT(_xlpm.s)")}) == ["Model!E2"]
    # LET itself still needs Excel 2021.
    assert found("COMP001", {"E2": _let("_xlpm.v", "B2", "_xlpm.v*2")}) == ["Model!E2"]
    # A number given a name by LET is no longer typed beside a reference.
    assert found("ERR003", {"E2": _let("_xlpm.rate", "1.2", "B2*_xlpm.rate")}) == []


def test_let_variables_stay_inside_their_own_let():
    def build(book, s):
        _column(s, "A", ["x", "y"] * 5)
        _column(s, "B", list(range(10, 110, 10)))
        # The inner k is A3:A11: it doesn't line up with B2:B10.
        s["E2"] = _let("_xlpm.k", "A2:A10", _let("_xlpm.k", "A3:A11", 'SUMIF(_xlpm.k,"x",B2:B10)'))
        # A LAMBDA's own parameter k is not the outer LET's k.
        s["E3"] = _let("_xlpm.k", "A3:A11", '_xlfn.LAMBDA(_xlpm.k,SUMIF(_xlpm.k,"x",B2:B10))(A2:A10)')

    assert _found(build, "ERR001") == [("ERR001", "ranges_misaligned", "Model!E2")]


def _pattern_book(pattern, exception, row=5, inputs=(1, 2, 3)):
    def build(book, sheet):
        book.create_sheet("Other")
        for r in range(row - 3, row + 4):
            for col, value in enumerate(inputs, 1):
                sheet.cell(r, col, value)
            sheet[f"D{r}"] = exception if r == row else pattern.format(r)
    return build


def _check_pattern(pattern, exception, flagged, row=5, **kwargs):
    snapshot = _snapshot(_pattern_book(pattern, exception, row, **kwargs))
    hits = [(f.location, f.severity) for f in lint(snapshot, select=["STR001"]).findings]
    assert hits == ([(f"Model!D{row}", "review")] if flagged else []), exception


def test_pattern_same_references():
    _check_pattern("=A{0}+B{0}+C{0}", "=$A5+B5+C5", False)
    for formula in ("=Model!A5+B5", "='Model'!$A$5+B5"):
        _check_pattern("=A{0}+B{0}", formula, False)


def test_pattern_different_references():
    _check_pattern("=I{0}-$F$30", "=I28-$K$30", True, row=28)
    for formula in ("=A5+C5", "=Other!A5+B5", "='[Book.xlsx]Model'!A5+B5"):
        _check_pattern("=A{0}+B{0}", formula, True)
    _check_pattern('=A{0}&"$!"', '=A5&"!"', True)


def test_compare_same_references():
    from edit_check import check_edit, findings

    pattern = "=A{0}+B{0}"
    before = _bytes(_pattern_book(pattern, "=A5+B5"))
    for formula, flagged in [("=$A5+B5", False), ("=Model!A5+B5", False), ("=A5*B5", True)]:
        report = check_edit(before, _bytes(_pattern_book(pattern, formula)))
        assert bool(findings(report, "inconsistent_with_neighbours")) == flagged
    repointed = check_edit(before, _bytes(_pattern_book(pattern, "=A5+C5")))
    assert findings(repointed, "reference_repointed")


def test_pattern_equivalent_additions():
    _check_pattern("=A{0}+B{0}", "=SUM(A5:B5)", False)
    _check_pattern("=SUM(A{0}:B{0})", "=A5+B5", False)
    _check_pattern("=A{0}+B{0}", "=SUM(A5:B5)", False, inputs=(None, 2))
    _check_pattern("=A{0}+B{0}+A{0}", "=SUM(A5:B5,A5)", False)


def test_pattern_unsafe_additions():
    for formula in ("=SUM(A5:C5)", "=SUM(A5:B5)+10", "=A5-B5", "=SUM(A5:B5,A5)"):
        _check_pattern("=A{0}+B{0}", formula, True)
    for value in ("20", True, False, "#VALUE!", "=1"):
        _check_pattern("=A{0}+B{0}", "=SUM(A5:B5)", True, inputs=(value, 2))
    _check_pattern("=SUM(A{0}:B{0})", "=A5+B5", True, inputs=("text", 2))
    _check_pattern("=SUM(F{0}:ZZ{0})", "=SUM(F5:G5,H5:ZZ5)", True)


def test_compare_equivalent_additions():
    from edit_check import check_edit, findings

    for value, flagged in [(1, False), ("text", True)]:
        def book(formula, value=value):
            return _bytes(_pattern_book("=A{0}+B{0}", formula, inputs=(value, 2)))

        report = check_edit(book("=A5+B5"), book("=SUM(A5:B5)"))
        assert bool(findings(report, "inconsistent_with_neighbours")) == flagged


def _check_blocks(total, flagged, **changes):
    def build(book, sheet):
        for i, value in enumerate((10, 20, "=SUM(B2:B3)", 5, 6, "=SUM(B5:B6)"), 2):
            sheet[f"B{i}"] = value
        for ref, value in changes.items():
            sheet[ref] = value
        sheet["B12"] = total

    hits = lint(_snapshot(build), select=["ERR002"]).findings
    assert any(f.location == "Model!B12" and f.severity == "blocking" for f in hits) == flagged, total


def test_halved_disjoint_blocks():
    _check_blocks("=SUM(B2:B7)/2", False)
    _check_blocks("=SUM($B$2:$B$7)*0.5", False, B4="=SUM($B$2:$B$3)")
    _check_blocks("=0.5*SUM(B2:B11)", False, B9=8, B10=3, B11="=SUM(B9:B10)")
    # The range may run on to blank rows after the last block.
    _check_blocks("=SUM(B2:B9)/2", False)


def test_unsafe_halved_blocks():
    _check_blocks("=SUM(B2:B7)", True)
    _check_blocks("=SUM(B2:B8)/2", True, B8=1)
    _check_blocks("=SUM(B2:B9)/2", True, B9=1)
    _check_blocks("=SUM(B2:B7)/2", True, B7="=SUM(B5:B5)")
    _check_blocks("=SUM(B3:B7)/2", True)
    _check_blocks("=SUM(B2:B8)/2", True, B8="=SUM(B4,B7)")
    _check_blocks("=SUM(B2:B8)/2", True, B8="=SUM(B2:B7)")
    _check_blocks("=SUM(B2:B7)/3", True)
    _check_blocks("=SUM(B2:B7)/2", True, B7="=SUM(B3:B6)")
    _check_blocks("=SUM(B2:B11)/2", True, B8="=1", B9=8, B10=3, B11="=SUM(B9:B10)")


def _short_run(values):
    def build(book, sheet):
        book.create_sheet("Budget")
        for address, formula in values.items():
            sheet[address] = formula
    return build


def _pattern_hits(values):
    return {f.location for f in lint(_snapshot(_short_run(values)), select=["STR001"]).findings}


def test_str001_keep_planted_edits():
    cases = [
        ("D5", {"B5": "=A5*Budget!$B$2", "C5": "=B5*Budget!$B$2", "D5": "=C5*300"}),
        ("E5", {**{c+"5": f"=Budget!{c}19" for c in "BCDEFG"}, "E5": "=Budget!E20"}),
        ("I50", {"I49": "=A1", "I50": "=H50-H49-6404660", "I51": "=H51-H50", "I52": "=H52-H51"}),
        ("I227", {**{f"I{r}": f"=H{r}-H{r-1}" for r in range(220, 231)}, "I227": "=(H227-H226-14911810)*-1"}),
        ("O7", {**{f"O{r}": f"=SUM(C{r}:N{r})" for r in range(3, 11)}, "O7": "=SUM(C7:M7)"}),
    ]
    for formula in ("=Budget!N20", "=Budget!N19+1500"):
        cases.append(("N5", {**{c+"5": f"=Budget!{c}19" for c in "BCDEFGHIJKLM"}, "N5": formula}))
    for target, values in cases:
        assert "Model!" + target in _pattern_hits(values), target


def test_str001_keeps_lone_slips_beside_two_neighbours():
    product = {"C2": "=A2*B2", "C3": "=A3*B3"}
    totals = {"D2": "=A2+B2+C2", "D3": "=A3+B3+C3"}
    links = {"C2": "=Budget!E7", "C3": "=Budget!E8"}
    cases = [
        ("C4", {**product, "C4": "=B4"}),  # multiplier dropped
        ("D4", {**totals, "D4": "=+A4"}),  # terms dropped
        ("C4", {"C2": "=A2*B2*Rate", "C3": "=A3*B3*Rate", "C4": "=200*Rate"}),  # inputs typed over
        ("C4", {**links, "C4": "=Budget!E9-48250"}),  # large typed adjustment
        ("C4", {**links, "C4": "=Budget!E10"}),  # one row off
        ("C4", {**links, "C4": "=Budget!D9"}),  # one column off
        ("C4", {"C2": "=B5", "C3": "=B6", "C4": "=A7"}),  # one column off, same sheet
    ]
    for target, values in cases:
        assert "Model!" + target in _pattern_hits(values), values[target]


def test_str001_short_run_still_quiet_for_distant_links_and_small_plugs():
    links = {"C2": "=Budget!E7", "C3": "=Budget!E8"}
    for formula in ("=Budget!E12", "=Budget!E9+50", "=Other!E9"):
        assert not _pattern_hits({**links, "C4": formula}), formula


def test_str001_dropped_operand_and_pasted_sum_at_long_edge():
    run = {f"C{r}": f"=A{r}*B{r}" for r in range(2, 9)}
    for edit in ("=A9", "=SUM(D9:G9)"):
        assert _pattern_hits({**run, "C9": edit}) == {"Model!C9"}


def test_str001_short_run_controls():
    # The existing same-cell exception applies even when the anchors differ.
    assert not _pattern_hits({"C17": "=B17/$B$19", "C18": "=B18/$B$19", "C19": "=B19/B19"})
    assert not _pattern_hits({"B6": "=Budget!O19", "B7": "=Budget!O30", "B8": "=Budget!O31", "B9": "=Budget!B10"})
    assert not _pattern_hits({"B26": "=A26", "B27": "=-(B10)", "B28": "=IRR(B26:G26)", "B29": "=IRR(B27:G27)"})
    for formula in ("=C6", "=N6", "=0", "=NA()", "=TRUE()", "=FALSE()"):
        assert not _pattern_hits({"M6": "=M2*M3", "N6": "=N2*N3", "O6": formula})
    assert _pattern_hits({"M6": "=M2*M3", "N6": "=N2*N3", "O6": "=12500"}) == {"Model!O6"}


def test_compare_keeps_short_link_evidence():
    from edit_check import check_edit, findings

    links = {"B7": "=Budget!O30", "B8": "=Budget!O31"}
    before = _bytes(_short_run(links))
    after = _bytes(_short_run({**links, "B9": "=Budget!B10"}))
    assert findings(check_edit(before, after), "inconsistent_with_neighbours")


def test_err006_unknown_text_is_one_file_warning():
    def build(book, sheet):
        other = book.create_sheet("Other")
        for s, text in [(sheet, "HYPERLINK is not implemented. linkLocation=example"), (other, "Unsupported link")]:
            s["A1"] = text
            s["A1"].data_type = "e"
        sheet["B1"] = "#REF!"
        other["B1"] = "#CALC!"
        other["B1"].data_type = "e"

    report = lint(_snapshot(build), select=["ERR006"])
    warnings = [f for f in report.findings if f.severity == "review"]
    assert len(warnings) == 1 and warnings[0].locations == ["Model!A1", "Other!A1"]
    assert "Excel" in warnings[0].next_step and "recalculate" in warnings[0].next_step
    assert {f.location for f in report.findings if f.severity == "blocking"} == {"Model!B1", "Other!B1"}


def test_no_formulas_readable_only(tmp_path):
    path = _save_book(tmp_path / "Values.xlsx", lambda book, s: s.append([1, 2, 3]))
    html = tmp_path / "values.html"
    result = runner.invoke(app, ["lint", str(path), "--html-report", str(html)])
    assert result.exit_code == 0
    assert "No formulas to check" in result.output and "PASS" not in result.output
    assert "No formulas to check" in html.read_text(encoding="utf-8")
    data = runner.invoke(app, ["lint", str(path), "--json"])
    assert json.loads(data.output)["results"][0]["outcome"] == "PASS"


def test_err008_hidden_ratio_is_experimental():
    def build(book, s):
        s["Q85"] = 12
        s["R85"] = '=IFERROR(Q85/#REF!-1,"N/A")'
        book.results = {"Model!R85": "N/A"}

    snapshot = _snapshot(build)
    assert not lint(snapshot).findings
    assert [(f.code, f.location) for f in lint(snapshot, select=["ERR008"]).findings] == [
        ("ERR008", "Model!R85"),
    ]


def _err002_schedule(total, subtotal="=SUM(B2:B5)"):
    def build(book, s):
        _column(s, "B", [5, 6, 7, 8, subtotal, 2, total])
        s["C1"], s["C2"] = 10, 2

    return [f.severity for f in lint(_snapshot(build), select=["ERR002"]).findings if f.location == "Model!B8"]


def test_err002_single_input_copy():
    assert not _err002_schedule("=SUM(B2:B6)", "=B5")
    for formula in ("=SUM(B5)", "=SUM($B5)", "=+SUM(B5)"):
        assert _err002_schedule("=SUM(B2:B6)", formula) == ["review"], formula


def test_err002_scaled_cancellation():
    for formula in ("=SUM(B2:B7)-B6", "=MAX((SUM(B2:B7)-B6),C1)", "=(SUM(B2:B7)-B6)*C2",
                    "=MAX((SUM(B2:B7)-B6),C1)*C2", "=C2*(SUM(B2:B7)-B6)"):
        assert not _err002_schedule(formula), formula


def test_err002_unsafe_scaling():
    for formula in ("=SUM(B2:B7)", "=SUM(B2:B7)-B5", "=MAX(SUM(B2:B7),C1)-B6",
                    "=(SUM(B2:B7)-B5)*C2", "=SUM(B2:B7)*C2-B6", "=(SUM(B2:B7)-B6)/C2",
                    "=(SUM(B2:B7)-B6)*B6"):
        assert _err002_schedule(formula) == ["blocking"], formula


def test_err002_payment_column_and_horizontal_blocks():
    def build(book, s):
        _column(s, "B", [10] * 12 + ["=SUM(B2:B13)", "=SUM(B2:B14)"])
        s["M6"], s["R6"], s["T6"] = "=SUM(H6:L6)", "=SUM(N6:Q6)", "=SUM(M6:S6)"

    hits = lint(_snapshot(build), select=["ERR002"]).findings
    assert {f.location: f.subtotal_locations for f in hits if f.severity == "blocking"} == {
        "Model!B15": ["Model!B14"], "Model!T6": ["Model!R6"],
    }
