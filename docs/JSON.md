# JSON output

`attestory compare --json` and `attestory lint --json` print one line of JSON
on standard output, for agents, scripts and CI. The Python API returns the
same reports, as dictionaries: `attestory.compare_workbooks` returns what
`compare --json` prints, and `attestory.lint_workbook` returns one workbook's
[lint result](#lint-result) with `format_version` added. The commands are
built on these two functions, so their output can't differ.

This page lists every field, its type and when it's present. The tests
check the commands' and the functions' output against it.

## Stability

Every output has a `format_version`, currently `1`.

- Within a format version, fields are only added. None is renamed or
  removed, and none changes type.
- New values can appear where a field lists values that are defined by the
  checks (finding `kind`, check `id`); `outcome`, `severity` and check
  `status` keep the values listed here.
- A change that breaks this promise comes with a new format version.

Ignore fields you don't know, and read `outcome` (or the exit code) for the
verdict rather than counting findings.

## Exit codes

| Code | `compare` | `lint` |
|---|---|---|
| 0 | PASS | every workbook passed |
| 1 | FAIL | at least one workbook failed |
| 2 | couldn't run: a file is missing, isn't an Excel workbook (`.xlsx`, `.xlsm`) or can't be read; the rules or change list file is invalid; the HTML report can't be written; or an option is wrong | a workbook can't be read or its HTML report written, the lint settings are invalid, or an option is wrong |
| 3 | INCOMPLETE: a required check or requested recalculation could not finish | nothing failed, but a required rule stopped at the time limit |

`attestory notify` exits like `compare` with `--before`, and like `lint` on
one workbook without it.

With `--json`, a run that ends with code 2 because of a file still prints
JSON: `compare` prints the [error output](#compare-error), and `lint` lists
the workbook it couldn't read with an `error` (see [lint result](#lint-result)).
An unknown option or rule code is reported on standard error, without JSON.

## Outcomes

| `outcome` | Meaning |
|---|---|
| `PASS` | Every required check ran and passed. |
| `FAIL` | A required check failed. Some others may also not have run. |
| `INCOMPLETE` | Requested recalculation was unavailable, or nothing failed and a required check could not run, for example a formula without a saved result that the edit reached, or a rule naming a cell that doesn't exist. |

`lint` reports `INCOMPLETE` only when a required (`ERR`) rule stopped at the
time limit (see [Time limit](LINT.md#time-limit)); its check is then
`incomplete`.

### Calculation coverage

A `PASS` covers the checks run. It does not establish that a spreadsheet
application refreshed every result. For `lint`, inspect
`results[].coverage.formulas_without_saved_result`. For `compare`,
`calculated_results` lists missing results filled in memory by Attestory.
Inspect `findings` for `not_calculated` and `not_calculated_untouched` even
if another check failed. An empty `calculated_results` list does not certify
the saved values. See [unattended recalculation](INTEGRATIONS.md#unattended-recalculation).

Only `compare --recalculate` (Python `recalculate=True`) adds
`checks[].id == "recalculation"` and a top-level `recalculation` object.

The input hashes always identify the original bytes. `calculated_results`
continues to refer to Attestory's built-in calculations. If recalculation is
incomplete, the overall verdict is `INCOMPLETE` even when the original
comparison found a failure. Retain those findings for review.

## Fields

Types are JSON types: `string`, `integer`, `number`, `boolean`, `array`,
`object`, and `null`. "Always" means the field is in every output of that
kind; other fields are present only in the case described.

### compare

What `compare --json` prints and `compare_workbooks` returns.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `format_version` | integer | always | `1`. |
| `before` | string or null | always | The original workbook's path as given; null when `compare_workbooks` was given bytes. |
| `after` | string or null | always | The edited workbook's path as given; null when given bytes. |
| `file` | string or null | always | The edited workbook's name, which rules with a `file` key are matched against: `filename=` if given, else the name of `after`. |
| `outcome` | string | always | `PASS`, `FAIL` or `INCOMPLETE`. |
| `passed` | boolean | always | `true` when `outcome` is `PASS`. |
| `headline` | string | always | The result in one sentence, as the report states it. |
| `baseline_sha256` | string | always | SHA-256 of the original workbook's bytes. |
| `candidate_sha256` | string | always | SHA-256 of the edited workbook's bytes. |
| `findings` | array of [finding](#finding) | always | Problems first (`blocking`), then items to review, then information. |
| `checks` | array of [check](#check) | always | Every check, with its status. |
| `not_inspected` | array of strings | always | What these checks don't cover, in plain words. |
| `groups` | array of [group](#group) | always | Identical changes side by side, listed once. Their findings are still in `findings`, with `group` set. |
| `direct_edits` | array of strings | always | Cells the edit changed itself (`Sheet!A1`). |
| `knock_on_changes` | array of strings | always | Formula cells whose result changed only because of the direct edits. |
| `edit_summary` | string | always | For example "3 cells edited directly; 5 values changed as a result." |
| `change_list` | [change list](#change-list) or null | always | The change list checked, from the workbook or `--change-list`; null when there is none. |
| `calculated_results` | array of strings | always | Formulas saved without a result whose result Attestory calculated (simple formulas only). |
| `html_report` | string | with `--html-report` or `html_report=` | Where the HTML report was written. |
| `recalculation` | [recalculation](#recalculation) | with `--recalculate` | What Calc could refresh. |

### recalculation

| Field | Type | Present | Meaning |
|---|---|---|---|
| `engine` | string | always | LibreOffice Calc. |
| `status` | string | always | `passed` if results were available for both copies, otherwise `incomplete`. Read the top-level verdict for the comparison outcome. |
| `before_formulas` | integer | always | Formula cells in the original input. |
| `after_formulas` | integer | always | Formula cells in the edited input. |
| `original_outcome` | string | always | Verdict before recalculation. |
| `detail` | string | always | Coverage summary or reason for an incomplete check. |
| `limitation` | string | always | Excel compatibility caveat. |

### compare error

What `compare --json` prints when it can't run or can't write its HTML report
(exit code 2). The Python function raises an exception instead (see
[Integrations](INTEGRATIONS.md#errors)).

| Field | Type | Present | Meaning |
|---|---|---|---|
| `format_version` | integer | always | `1`. |
| `before` | string | always | The original workbook's path as given. |
| `after` | string | always | The edited workbook's path as given. |
| `error` | string | always | What went wrong, naming the file. |

### lint

What `lint --json` prints.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `format_version` | integer | always | `1`. |
| `settings` | string or null | always | The settings file used (`.attestory.toml` or `pyproject.toml`), or null. |
| `results` | array of [lint result](#lint-result) | always | One per workbook, in the order given. |

### lint result

One workbook's lint report, and what `lint_workbook` returns (with
`format_version`). In `lint --json`, a workbook that couldn't be read has
only `file` and `error`; `lint_workbook` raises an exception instead.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `format_version` | integer | from `lint_workbook` | `1`. In `lint --json` it's given once, at the top. |
| `file` | string or null | always | The workbook's path as given; null when `lint_workbook` was given bytes. |
| `error` | string | in `lint --json`, when the workbook couldn't be read or its HTML report written | Why. |
| `outcome` | string | when read | `PASS` or `FAIL`. |
| `passed` | boolean | when read | `true` when `outcome` is `PASS`. |
| `headline` | string | when read | The result in one sentence. |
| `baseline_sha256` | null | when read | Always null: lint has no original. |
| `candidate_sha256` | string | when read | SHA-256 of the workbook's bytes. |
| `findings` | array of [finding](#finding) | when read | Each has a `code` (ERR001, STR002...; see [Lint rules](LINT.md)). |
| `checks` | array of [check](#check) | when read | One per rule that ran. |
| `not_inspected` | array of strings | when read | What the rules don't cover. |
| `groups` | array of [group](#group) | when read | Empty for lint. |
| `direct_edits` | array of strings | when read | Empty for lint. |
| `knock_on_changes` | array of strings | when read | Empty for lint. |
| `edit_summary` | string | when read | Empty for lint. |
| `change_list` | null | when read | Always null for lint. |
| `calculated_results` | array of strings | when read | Empty for lint. |
| `coverage` | [coverage](#coverage) | when read | What the report covered, counted from the workbook. |
| `html_report` | string | with `--html-report` or `html_report=` | Where its HTML report was written. |

### coverage

What a lint report covered, counted from the workbook whatever the findings:
a report with no findings covers these and nothing more.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `sheets` | integer | always | Worksheets in the workbook. |
| `formulas` | integer | always | Formula cells. |
| `formulas_without_saved_result` | integer | always | Formulas the workbook stores no result for (never calculated, or saved by a tool that doesn't calculate): rules that read what a formula shows can't check them. |
| `rules_run` | array of strings | always | The rules that ran to the end. |
| `rules_stopped` | array of strings | always | The rules that stopped at the time limit. |

### notify

What `notify --json` prints: with `--before`, every field of
[compare](#compare); without, every field of a [lint result](#lint-result),
`format_version` included. Plus:

| Field | Type | Present | Meaning |
|---|---|---|---|
| `sent_to_app` | boolean | always | Whether a [request](#desktop-app-request) was written into the desktop app's inbox: the check ran and the app was running. |

When the check can't run (exit code 2) it prints `format_version`, `after`,
`before` (with `--before`) and `error`, as [compare error](#compare-error)
does, and sends nothing.

### finding

| Field | Type | Present | Meaning |
|---|---|---|---|
| `kind` | string | always | What was found; see [finding kinds](#finding-kinds). |
| `location` | string | always | `Sheet!A1`, a range such as `Sheet!4:4`, a name, `workbook`, `rules` or `change list`. |
| `severity` | string | always | `blocking` (fails the check), `review` (worth a look; doesn't fail) or `info`. Reports show them as error, warning and advisory. |
| `title` | string | always | A short title. |
| `explanation` | string | always | What happened, in plain words. |
| `next_step` | string | always | What to do. |
| `before` | [cell state](#cell-state) | when there was a cell or name before | The original's cell or name. |
| `after` | [cell state](#cell-state) | when there is a cell or name after | The edited workbook's cell or name. |
| `locations` | array of strings | when it covers several cells | Every cell it covers; `location` is the first. |
| `subtotal_locations` | array of strings | subtotal counted twice, cell counted twice | Subtotals whose detail cells are counted twice. The finding covers the total in `location`. |
| `moved_from` | string | when the cell moved | Where the cell was in the original, after rows or columns were inserted or deleted, or the sheet's old name. |
| `constants` | array of strings | typed numbers added, lookup keys changed | The typed numbers added to the formula, as written; for `lookup_key_changed`, the key it looks up now. |
| `references` | array of strings | references replaced or pointed elsewhere, signs flipped, ranges that don't line up, subtotals counted twice, lint | References the formula no longer uses, or that a rule is about. For `reads_empty_cells` and `reference_repointed`: the references the formula uses now; for `sign_flipped`: the terms whose sign flipped. For a subtotal counted twice: the cells counted twice through each subtotal in `subtotal_locations`, in the same order. For `cell_counted_twice`: the cells counted twice. For `lookup_on_unsorted_data`: the two cells of the data that are out of order (for `blocking` ones, two keys of `key_type`). For `date_typed_as_text`: the dates as typed. |
| `instead_of` | array of strings | `reads_empty_cells`, `reference_repointed` | The references those in `references` replaced, in the same order. |
| `range` | string | ranges | The range concerned (for example the range a total doesn't extend, or the neighbours whose pattern a formula breaks). For a double count across separate terms there is no single enclosing range. Use `references` for the repeated cells. |
| `inserted` | string | totals that miss inserted lines | The inserted rows or columns (`4:4`, `C:C`). |
| `narrowed_to` | string | narrowed ranges | The range the formula uses now. |
| `expected` | string | formulas not updated, patterns broken | The formula as it would read if it had followed its cells or its neighbours. |
| `calculated` | number | saved results out of date | The result recalculated from the saved values. |
| `sheet` | string | references to missing sheets | The sheet the formula refers to. |
| `group` | string | when in a group | The [group](#group)'s `id`. |
| `request` | string | change list findings | The request's ID in the change list. |
| `code` | string | lint findings | The lint rule's code (`ERR001`...). |
| `function` | string | some lint findings | The function concerned (`SUMIFS`, `VLOOKUP`...). |
| `detail` | string | some lint findings, rounded subtotals counted twice, signs flipped, rescaled inputs | A short detail, such as `ascending`; `rounded` when a subtotal counted twice rounds its sum; for `sign_flipped`, what is done with the term now: `added` or `subtracted`; for `input_rescaled`, the factor: `x1000`, `/1000`, `x100` or `/100`; for `ranges_misaligned`, how far apart the ranges start, `start 1 row apart`, or `start 1 to 30 rows apart` for copies whose ranges slide apart (one range anchored with `$` where its pair isn't). |
| `causes` | object | `error_shown`, when known | How many of its cells got the error from a cell they use (`carried`), refer to deleted cells (`lost_reference`) or hold it with no formula (`pasted`). Cells whose error arises in them aren't counted; `location` is the first cell that isn't `carried`. |
| `header` | string | `ranges_misaligned` when there is one, `lookup_key_changed`, `lookup_on_unsorted_data` when only a heading is out of order | The column header (for a range across a row, the row label) of the range paired with `range`, such as `Region`: the text at the top of the filled cells just above it. For `lookup_key_changed`: the label of the formula's row, which its key used to match. For `lookup_on_unsorted_data`: the heading kept at the top of the lookup range, above values that are in order (the finding is then `review`). |
| `direction` | string | `ranges_misaligned` | Where each cell of the paired range lies from the value it's matched with: `above`, `below`, `left` or `right`. |
| `key_type` | string | `lookup_on_unsorted_data`, when the type can be told | The type of keys whose order was checked: `number` (dates included), `text` or `boolean`. The lookup value's type when the formula shows it (a typed value, or a cell with a value), otherwise the keys' own main type. `blocking`: keys of this type are out of order; `review` with `header`: text above them; `review` without: keys of other types among them, which an approximate lookup usually skips. |
| `through_if` | boolean | `circular_reference` | Whether the loop runs only through the results of IF functions (it matters only when the conditions pick them). Independent of `iterative`. |
| `iterative` | boolean | `circular_reference` | Whether iterative calculation is on in the workbook (Excel repeats the calculation up to its limit instead of warning). Independent of `through_if`. |

### cell state

| Field | Type | Present | Meaning |
|---|---|---|---|
| `value` | any | for cells | The value, or a formula's saved result: a number, a string, a boolean or null. Dates are strings. |
| `value_type` | string | for cells | `number`, `text`, `bool`, `date`, `error` or `empty` (for a formula: no saved result). |
| `formula` | string | for formula cells | The formula, starting with `=`. |
| `refers_to` | string | for names | What a defined name refers to. |

### check

| Field | Type | Present | Meaning |
|---|---|---|---|
| `id` | string | always | The check: `baseline`, `formulas_kept`, `numbers_kept`, `units_kept`, `formula_inputs_kept`, `no_new_errors`, `rule`... For lint, the rule's code (`ERR001`...). |
| `label` | string | always | What it checks, in plain words. |
| `status` | string | always | `passed`, `failed`, `incomplete` or `not_applicable`. |
| `required` | boolean | always | Whether its status counts toward the outcome. For lint: the rule is required, or can produce findings at the `--fail-on` level or above. |
| `detail` | string | always | Why it failed or couldn't run; empty when it passed. |

### group

| Field | Type | Present | Meaning |
|---|---|---|---|
| `id` | string | always | `g1`, `g2`... |
| `kind` | string | always | The kind of its findings. |
| `severity` | string | always | `review` or `info`; blocking findings are never grouped. |
| `location` | string | always | The cells, as a range (`BvA!C2:C41`). |
| `count` | integer | always | How many cells. |
| `locations` | array of strings | always | Every cell. |
| `change` | string or null | always | How the formulas changed, when it can be put in words (`range extended L to M`). |
| `title` | string | always | A short title. |
| `explanation` | string | always | What happened. |
| `next_step` | string | always | What to do. |

### change list

See [the change list format](CHANGE_LIST.md).

| Field | Type | Present | Meaning |
|---|---|---|---|
| `source` | string | always | `workbook` (a sheet in the workbook) or `provided` (`--change-list`). |
| `status` | string | always | `found`, `removed` (the original had one, the edit removed it) or `unreadable`. |
| `reason` | string | always | Why it couldn't be read or checked; empty when it was. |
| `sheet` | string or null | unless unreadable | The change list sheet; null for a provided list. |
| `requests` | array of [request](#request) | when found | Each request and its result. |
| `unrequested` | array of strings | when found | Cells edited without a request. |
| `summary` | string | when found | For example "1 of 3 requests done, 1 done wrong, 1 not done." |

### request

| Field | Type | Present | Meaning |
|---|---|---|---|
| `id` | string | always | The request's ID. |
| `batch` | string | always | Its batch. |
| `request` | string | always | What was asked. |
| `covers` | array of strings | always | The cells it may change. |
| `status` | string | always | What the AI tool says (`done`...); shown, never trusted. |
| `note` | string | always | The tool's note. |
| `current` | boolean | always | Whether it's in the latest batch; earlier batches aren't checked again. |
| `edited` | array of strings | always | The cells it covers that the edit changed. |
| `checks` | array of [request check](#request-check) | always | Its checks. |
| `result` | string | always | `done`, `done_wrong`, `not_done`, `unverified` or `earlier`. |

### request check

| Field | Type | Present | Meaning |
|---|---|---|---|
| `check` | string | always | The check (`equals`, `is formula`...). |
| `cell` | string | always | The cell or range it checks. |
| `expected` | any | always | The expected value, as written. |
| `result` | string | always | `passed`, `failed` or `unknown`. |
| `detail` | string | always | Why it failed or couldn't be checked. |

## Desktop app

`attestory notify` and `attestory.notify_app` tell the
[desktop app](../desktop/README.md) about an edit through files in its data
folder; nothing goes over a network. The folder is `ATTESTORY_APP_DIR` when
set, else:

| System | Folder |
|---|---|
| Windows | `%APPDATA%\io.github.attestory-hq.attestory` |
| macOS | `~/Library/Application Support/io.github.attestory-hq.attestory` |
| Linux | `$XDG_DATA_HOME/io.github.attestory-hq.attestory`, or `~/.local/share/io.github.attestory-hq.attestory` |

Any tool may write requests itself; `notify_app` is the reference.

### desktop app request

One JSON file in the folder's `inbox/`, named `*.json`. Write it under a name
starting with `.` and rename it when it's complete: the app skips names
starting with `.`, so it never reads half a request. The app reads each
request within about 2 seconds, deletes it, copies `before` at once (it can
be deleted afterwards), and checks `after`: compared with `before` and the
change list, or on its own without `before`. The workbook stays listed, as
"Edited by" its `source`, until 5 minutes after the request or its last
write. A request about a workbook a program just wrote turns that entry into
the comparison; a workbook open in Excel stays Excel's, compared with the
version as opened.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `format_version` | integer | always | `1`. |
| `after` | string | always | Absolute path of the edited workbook (`.xlsx` or `.xlsm`). |
| `before` | string | when there is one | Absolute path of a copy of the workbook from before the edit. |
| `change_list` | object | with `before`, when there is one | The [change list](CHANGE_LIST.md) itself, as `--change-list` reads it from YAML, not a path. |
| `source` | string | always | Who made the edit, such as `claude` or `script`; shown as "Edited by claude". At most 40 characters are shown. |
| `created_at` | string | always | When the request was made, in RFC 3339 with a zone: `2026-12-08T10:15:30Z`. |

A request the app can't use (not JSON, an unknown `format_version`, a missing
or relative path, a file that isn't `.xlsx` or `.xlsm` or is over 200 MB, a
`change_list` without `before`, a `created_at` more than 10 minutes ago) is
moved to `inbox/rejected/`, with the reason in `<name>.reason.txt` beside it.
The newest 50 are kept.

### desktop app heartbeat

`app-running.json`, written by the app every 30 seconds while it runs and
deleted when it quits. `notify` counts the app as running when `updated_at`
is less than 90 seconds old.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `format_version` | integer | always | `1`. |
| `updated_at` | string | always | When it was written, RFC 3339 in UTC. |
| `version` | string | always | The app's version. |
| `pid` | integer | always | The app's process id. |

## Finding kinds

Fails the check (`blocking`) unless noted. Each one is explained in
[Excel verification coverage](EXCEL_AUDIT.md) and [Lint rules](LINT.md).

| Kinds | About |
|---|---|
| `formula_replaced`, `formula_removed` | A formula replaced by a typed value, or deleted. |
| `number_stored_as_text` | A number replaced by text that looks like one, or such text typed into an empty cell that formulas use, in a column of numbers. |
| `input_rescaled` (review when the numbers next to it changed by the same factor) | A typed number that formulas use changed by x1000, /1000, or x100 and /100 for a rate. |
| `constant_added`, `reference_replaced`, `limit_added`, `range_narrowed`, `references_not_updated`, `lookup_columns_reordered`, `total_misses_inserted`, `reads_empty_cells`, `lookup_key_changed` | A formula's inputs changed. |
| `error_hidden`, `lookup_made_approximate` | Errors hidden or lookups made approximate. |
| `new_error`, `existing_error` (info) | Excel errors. |
| `missing_sheet`, `existing_missing_sheet` (info) | Formulas that refer to a sheet that doesn't exist. |
| `subtotal_counted_twice`, `existing_subtotal_counted_twice` (info) | Totals that count the same subtotal details twice, including across separate terms. |
| `cell_counted_twice` | A sum that only adds, and adds some cells twice: in two terms, or both directly and through a subtotal it also adds. `subtotal_locations` names that subtotal, if any. Blocking in `compare` when the edit made the sum do this; a review finding of lint's `ERR002`. |
| `name_redirected`, `name_removed` (info when no formula uses the name), `name_added` (info) | Defined names. |
| `inconsistent_with_neighbours` (in `compare`, review unless the edit put a typed number where its neighbours use a cell; always review in `lint`), `partially_applied` (review) | Formulas that break their neighbours' pattern; a change applied to only some of the cells. |
| `result_out_of_date` | A saved result that doesn't match its inputs. |
| `not_calculated`, `not_calculated_untouched` (info) | Formulas without a saved result: `not_calculated` makes the outcome INCOMPLETE. |
| `rule_failed`, `rule_not_checked` | Your rules: failed, or couldn't be checked (INCOMPLETE). |
| `no_baseline` | No original to compare with (INCOMPLETE). |
| `request_done_wrong`, `request_not_done`, `edit_not_requested`, `change_list_removed`, `change_list_unreadable` | The change list. Only `request_done_wrong` fails. |
| `formula_changed`, `reference_repointed`, `sign_flipped`, `formula_added`, `formula_deleted`, `value_changed`, `rows_inserted`, `rows_deleted`, `rows_reordered`, `columns_inserted`, `columns_deleted`, `sheet_renamed`, `range_not_extended` | Changes listed for a look (`review`) or for information (`info`). |
| `ranges_misaligned`, `lookup_on_unsorted_data`, `deleted_reference_hidden`, `total_leaves_out_above`, `number_typed_in_many_formulas`, `circular_reference`, `spill_blocked`, `number_in_formula`, `numbers_stored_as_text`, `volatile_function`, `whole_line_in_array`, `sheet_name_in_text`, `date_typed_as_text`, `result_not_saved`, `recent_function`, `error_shown` | Lint rules (each has a `code`); `compare` also fails a formula edit that introduces `ranges_misaligned` or `lookup_on_unsorted_data`. |
