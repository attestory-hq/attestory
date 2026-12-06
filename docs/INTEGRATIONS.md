# Integrations and configuration

For how Attestory fits with AI tools that edit inside Excel (Claude for
Excel, Copilot, ChatGPT for Excel), see [Using Attestory with AI
tools](AI_TOOLS.md). This page covers the Python API and rules.

Attestory keeps nothing between runs: each check reads the two workbooks it
is given and reports. Keep a copy of the workbook before the edit to compare
with.

## Compare two workbooks in Python

```python
import attestory

report = attestory.compare_workbooks(
    "Forecast - original.xlsx",
    "Forecast - edited.xlsx",
    rules="rules.yaml",            # optional: a path or a dict
    change_list="requests.yaml",   # optional: a path or a dict
)
print(report["outcome"], report["headline"])
print(report["edit_summary"])      # "7 cells edited directly; 13 values changed as a result."
if report["change_list"]:          # present when a change list was found or given
    print(report["change_list"]["summary"])
```

`compare_workbooks` takes paths or bytes and returns the same report as
`attestory compare --json`, described field by field in [JSON output](JSON.md).
With bytes, pass `filename=` to name the edited workbook for rules that have
a `file:` key. A missing file raises `FileNotFoundError`; a file that isn't a
readable `.xlsx` or `.xlsm` workbook, or invalid rules or change list, raises
`ValueError`.

The checks themselves are in `attestory.core`, which needs only openpyxl:

```python
from attestory.core import audit_files, lint_file

report = audit_files("Forecast - original.xlsx", "Forecast - edited.xlsx")
print(report.outcome, report.headline)
print(lint_file("Forecast.xlsx").outcome)
```

## Edit-and-verify workflow for assistants

Assistant integrations can pass XLSX bytes directly and keep the original
bytes untouched:

```python
import attestory

prepared = attestory.prepare_excel_edit(original_bytes, filename="forecast.xlsx")
# Pass prepared.working_copy_bytes to the spreadsheet editor.
result = attestory.verify_excel_edit(
    prepared,
    candidate_bytes,
    filename="forecast.xlsx",
)
print(result.to_dict())
```

The original SHA-256 and an independent working copy are captured before
editing. Verification audits the exact candidate bytes and returns a
structured `PASS`, `FAIL`, or `INCOMPLETE` outcome, cell-level findings, and
an HTML report bound to the candidate and original hashes (the
`receipt_html` field; `receipt` holds it with its SHA-256). Only `PASS` sets
`verified=True`. Without the original, the result is never `PASS`, but
problems in the candidate itself, such as new Excel errors, still `FAIL`.
`audit_excel_edit` and `edit_and_verify_excel` are the same function under
other names.

## Rules

Rules add checks of your own. Write them in a YAML file and pass it with
`attestory compare --rules rules.yaml`, or as `rules=` in Python. A complete
example is in [`docs/examples/rules.yaml`](examples/rules.yaml).

```yaml
must_be_formula:
  - Revenue!B4
  - location: "'Q4 Plan'!$C$10"
    file: Q4_Forecast.xlsx
assertions:
  - location: Revenue!B4
    min_value: 100000          # also: max_value, equals (with tolerance)
    description: Revenue total must stay above the approved floor.
```

- `must_be_formula`: cells that must still hold a formula.
- `assertions` (or `numeric_assertions`): cells whose value must be a number
  within limits. Text that looks like a number doesn't count.

Cell locations accept Excel-style references (`'Q4 Plan'!$B$4`, `revenue!b4`)
and defined names that refer to one cell. A name scoped to one sheet can be
written `'Q4 Plan'!Total`, or just `Total` when only one sheet defines it.

Add `file:` to a rule to apply it to one workbook only: it's matched against
the edited workbook's name (or path). A rule without `file:` applies to every
workbook.

A broken rule fails the check. A rule that can't be checked, because the
cell or name doesn't exist, the name refers to several cells, or the formula
has no saved result, makes it `INCOMPLETE`. `cross_file_checks` from earlier
versions can't run on one comparison and also make it `INCOMPLETE`; `version`
and `business_rules` are accepted and ignored. Any other key is an error, so a
misspelled rule isn't silently skipped.
