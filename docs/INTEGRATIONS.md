# Integrations and configuration

For how Attestory fits with AI tools that edit inside Excel (Claude for
Excel, Copilot, ChatGPT for Excel), see [Using Attestory with AI
tools](AI_TOOLS.md). This page covers the Python API and rules.

Attestory keeps nothing between runs: each check reads the two workbooks it
is given and reports. Keep a copy of the workbook before the edit to compare
with.

## Python

The Python API is the two commands as functions. Each takes paths or bytes
and returns the report its command prints with `--json`, as a dictionary
([JSON output](JSON.md)); the commands are built on them.

```python
import attestory

# Like `attestory lint`: one workbook on its own.
report = attestory.lint_workbook("Forecast.xlsx")
print(report["outcome"], report["headline"])
for finding in report["findings"]:
    print(finding.get("code"), finding["location"], finding["title"])

# Like `attestory compare`: an edit, from the workbook before it and after it.
report = attestory.compare_workbooks(
    "Forecast - original.xlsx",
    "Forecast - edited.xlsx",
    rules="rules.yaml",            # optional: a path or a dict
    change_list="requests.yaml",   # optional: a path or a dict
    html_report="report.html",     # optional: also write the HTML report
)
print(report["outcome"], report["edit_summary"])
```

`lint_workbook(workbook, *, select=None, ignore=None, html_report=None,
time_limit=10.0)` runs the default lint rules, or the ones you choose:
`select` and `ignore` take rule codes or prefixes, as text (`"ERR001,STR"`)
or a list (`["ERR", "STR"]`), and `select="ALL"` runs every rule.
`time_limit` is the seconds each rule may take (`None` for no limit; see
[Time limit](LINT.md#time-limit)). Unlike the command, it doesn't read
`.attestory.toml` or `pyproject.toml`.

`compare_workbooks(before, after, *, rules=None, change_list=None,
filename=None, html_report=None)` checks the edit, with your
[rules](#rules) and a [change list](CHANGE_LIST.md) if you give them.
`filename` names the edited workbook for rules that have a `file:` key, and
for the HTML report; it defaults to the name of `after`, so pass it when you
give bytes.

The only file either function writes is `html_report`.

### An agent that edits a workbook in memory

An agent can edit with openpyxl and check the result before saving anything:

```python
import io

import openpyxl

import attestory

original = open("Forecast.xlsx", "rb").read()

book = openpyxl.load_workbook(io.BytesIO(original))
book["Revenue"]["B2"] = 260000          # the edit
buffer = io.BytesIO()
book.save(buffer)
edited = buffer.getvalue()

report = attestory.compare_workbooks(original, edited, filename="Forecast.xlsx")
if report["outcome"] == "PASS":
    open("Forecast.xlsx", "wb").write(edited)
else:
    for finding in report["findings"]:
        if finding["severity"] == "blocking":
            print(finding["location"], finding["title"], finding["next_step"])
```

openpyxl saves formulas without their results. Attestory calculates simple
ones (`+ - * / ^ %`, `SUM`, `MIN`, `MAX`, `AVERAGE`); where an edit reaches
other formulas, the outcome is `INCOMPLETE` until the file is opened and saved
in Excel.

### Errors

| Exception | When |
|---|---|
| `FileNotFoundError` | A workbook, the rules file or the change list doesn't exist. |
| `attestory.WorkbookReadError` | A workbook isn't an Excel workbook (`.xlsx`, `.xlsm`), is empty or can't be read. It's a `ValueError`. |
| `ValueError` | Invalid rules, an invalid change list, or an unknown rule code in `select` or `ignore`. |
| `OSError` | `html_report` can't be written. |

A check that ran always returns a report, whatever its outcome.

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
