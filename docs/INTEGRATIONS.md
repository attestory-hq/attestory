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
filename=None, recalculate=False, html_report=None)` checks the edit, with your
[rules](#rules) and a [change list](CHANGE_LIST.md) if you give them.
`filename` names the edited workbook for rules that have a `file:` key, and
for the HTML report; it defaults to the name of `after`, so pass it when you
give bytes.

The only output file kept is `html_report`. Optional recalculation uses temporary files.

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

openpyxl writes formulas without their saved results. The example above gates
the edit on the configured checks. If downstream users need fresh calculated
values, also follow the recalculation workflow below. Attestory never writes
calculated values back into the workbook.

## Unattended recalculation

By default, the CLI and Python API run without office software. Lint reads
saved values. Compare can also compute simple arithmetic and some functions
(`SUM`, `MIN`, `MAX`, `AVERAGE`). A script can leave a formula with no saved
value or a stale one. For example, if an edit sets A1 to zero and
`=ROUND(10/A1,0)` has no saved result, ordinary comparison returns
`INCOMPLETE`. Calc can expose the new `#DIV/0!` and turn that into `FAIL`.

Install LibreOffice Calc separately. Attestory runs the `soffice` on PATH,
or else the one in LibreOffice's usual install folder:
`/Applications/LibreOffice.app` (or `~/Applications`) on macOS,
`Program Files\LibreOffice\program` on Windows, and `/opt/libreoffice*`
for the libreoffice.org Linux packages. On Ubuntu, our CI uses
`sudo apt-get install --no-install-recommends libreoffice-calc`.

```sh
attestory compare before.xlsx after.xlsx --recalculate --json --html-report review.html
```

```python
import attestory

report = attestory.compare_workbooks("before.xlsx", "after.xlsx", recalculate=True)
if report["outcome"] != "PASS":
    raise SystemExit(report["headline"])
```

Only use this option with trusted workbooks. It launches an external
application. A temporary user profile disables macros and requests a hard
recalculation. The profile does not sandbox Calc.

1. Attestory checks the original bytes and records their SHA-256 hashes.
2. [Headless Calc](https://help.libreoffice.org/latest/en-US/text/shared/guide/start_parameters.html)
   processes temporary copies of both workbooks with a 120-second timeout.
3. Attestory reads the returned formula values by worksheet and address.
   It rechecks the original formulas, inputs, rules and change list with
   those values. Calc's rewritten formulas and formatting are discarded.
   A confirmed failure in the original files still fails the completed run.
4. The temporary copies and profile are removed. No calculated results are
   saved back to either workbook.

If Calc is unavailable, times out, or fails to return usable results for
both inputs, the command returns `INCOMPLETE` (exit 3). The original findings
and `recalculation.original_outcome` remain available, including any failures.
Detected external workbook references, lost formula cells and new unresolved
names also prevent verification. Unreadable input files remain exit 2.

The [JSON report](JSON.md#calculation-coverage) distinguishes successful
recalculation from a passing comparison. Calc can differ from Excel on
functions, dates and add-ins. Verify Excel-specific behavior in Excel.
For lint automation, inspect `coverage.formulas_without_saved_result`
even when CALC001 is disabled. Lint never launches Calc.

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
