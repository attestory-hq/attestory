# Excel verification coverage

`attestory compare BEFORE AFTER` reads both workbooks (`.xlsx` or `.xlsm`)
and compares their worksheets, cells, formulas, saved results, defined names
and Excel errors. Supply the original workbook on each run. The
[browser checker](https://getattestory.com/) and desktop
full checks share the default comparison logic with Python.

Only the CLI and Python API offer [optional LibreOffice Calc recalculation](INTEGRATIONS.md#unattended-recalculation).
Use `attestory compare before.xlsx after.xlsx --recalculate` or
`compare_workbooks(before, after, recalculate=True)` for trusted inputs.
The checks below describe the default comparison. With recalculation,
Attestory also checks refreshed formula values against the original
workbook structure, rules and change list.

## Supported checks

| Check | Result |
|---|---|
| Formula remains a formula | `FAIL` for a hardcoded replacement or missing formula |
| Formula changed | Included as a formula-edit finding. A range written with its sheet on both ends (`Deals!F6:Deals!F8`) is the same as `Deals!F6:F8` |
| Formula cleared or removed | `FAIL`. A review finding (`detail: "moved"`, `references` naming where it went) when the formula moved: the same formula, as copied, sits beside the same row label elsewhere on the sheet and that label left the old row (a block rebuilt two rows lower), or it sits further along the same row in a column added since the original, with the old cell and the cells between now 0 or empty like the one before it (a sale moved from year 5 to a new year 7). That formula must read a cell through a reference whose column isn't fixed, as `=F3*10` or `=F$3*10` do, which ties it to its period: `=10` or `=$F$3*10` alone in a new column proves nothing and stays a failure. A formula with only fixed references (a loan payoff, `=-Assumptions!$B$17`) counts as moved when a formula from the same old column that does meet this moved to the same new column. The same applies to a formula replaced by a typed value. It stays a failure when the label is still on the old row, when the old cell holds any other number, when no such formula exists, or when more than one could be it |
| Formula not updated after cells moved | `FAIL` when a formula keeps its exact text although the rows, columns or sheet it refers to moved (for example after openpyxl's `insert_rows`, which doesn't adjust formulas). Not reported when every cell it reads where the move counts has the row label (of up to 200 characters) and contents it had at that address, so it still reads the same lines (a chart table beside a table, where each got its new line at a different row), provided the label tells that cell from the one Excel would have moved the reference to: when both now have the same label (loans all labelled `Active`, a `Total` every few rows, a unit such as `USD` just left of the amounts), it stays a failure, whatever the cells hold, or when it is a new line's formula: it follows the pattern of the formulas just above and below, and the next cell, on an inserted row, holds the formula Excel would have written here (a cost line inserted with its assumption label). A review finding (`detail: "uncertain"`) when those cells have the same row labels, which tell them from Excel's, but hold something else: the formula may still point to the old position. Only moved rows are told apart this way; moved columns, names and other workbooks keep the failure |
| Lookup columns reordered | `FAIL` (`lookup_columns_reordered`) when columns inside a `VLOOKUP` table, or an `INDEX` range read with a column number, were moved past each other so that the column the lookup matches on or returns now holds other data. Excel keeps such a formula as it was, because the range still covers the same cells. Columns the lookup doesn't read by position may move. A reorder of columns elsewhere is matched by the columns' content, so their formulas are compared where they went |
| Range narrowed | `FAIL` when a formula's only change is a range that now covers fewer cells, such as `=SUM(B2:B13)` to `=SUM(B2:B12)` |
| Typed number added to a formula | `FAIL` when a formula keeps its references but adds a constant, such as `=SUM(B2:B13)+5000`. Only a small edit counts: the formula keeps its shape and gains no new cells, so a rewritten formula, or `x+0` and `x*1`, which turn text into a number, is a formula change for review |
| Limit added to a formula | `FAIL` when a formula keeps its references but is newly wrapped in `MAX` or `MIN` with a typed number, such as `=MAX(SUM(D2:D13),20000)`; the digits of `ROUND`, `ROUNDUP` and `ROUNDDOWN` don't count |
| The same change in many cells | Formulas of one kind that changed the same way (in position-independent form) in cells side by side are shown once, as a group with its range, count and change, for example "BvA!C2:C41: the same change in 40 cells (range extended L to M)". Every finding stays in the JSON with its group id; blocking findings are never grouped |
| Change applied to only part of a block | A review finding when a block of formulas shared one pattern in the original and only some of them got the same change; it names the changed cells and the rest |
| Formula differs from its neighbours | A new or changed formula that breaks the pattern its row or column neighbours share: `FAIL` when it has a typed number where they use a cell (a new 2031 column reading `=G3*(1+0.08)` beside `=F3*(1+Inputs!$B$3)`), otherwise a review finding. The first cell of a series, totals and subtotals that sum the cells before them, cells whose neighbours disagree, and cells already out of line in the original aren't reported |
| Cell reference replaced by a typed number | `FAIL` when a changed formula drops a reference and gains a number, whether calculated with, compared with or passed to a function: `=D3*(1+Inputs!$B$3)` to `=D3*(1+0.15)`, `>Params!$B$3` to `>1000`, `=B5*C5` to `=1140`. A formula reduced to a single number also counts, for example `=SUM(B2:B3)` becoming `=30`. Otherwise the number must stand where the reference was, or be added to a formula that otherwise kept its shape; in a rewritten formula it's a formula change for review |
| Formula now reads empty cells | `FAIL` (`reads_empty_cells`) when a changed formula's only edit is pointing a reference at other cells, and those are empty where the cells it read held a value: an empty cell counts as 0, so the result changed though no input did. The usual cause is a reference that lost its `$` signs and was copied along a row: `=C3*(1-Inputs!$B$3)` to `=C3*(1-Inputs!C3)`. A reference that only lost or gained `$` signs but still reads the same cells, and a range that grew, shrank or shifted, aren't reported here |
| Lookup key changed away from its row's label | `FAIL` (`lookup_key_changed`) when a lookup's typed key (`MATCH`, `XMATCH`, `VLOOKUP`, `HLOOKUP`, `XLOOKUP`) is all that changed, the old key was the label of the formula's row (the first filled cell to its left), and the new one isn't: the row labelled Peer C now shows Peer B's value. A key changed to match its label, or one in a row labelled something else, is a formula change for review |
| Formula reads a different cell | A review finding (`reference_repointed`) when a changed formula's only edit is pointing a reference at other cells that aren't empty, or that were empty before too, as `Inputs!$B$2` to `Inputs!$B$3`. The finding names each cell's row label (`Tax rate` where it read `Terminal growth`). Not a failure: fixing a wrong reference looks the same as breaking a right one |
| Sign flipped | A review finding (`sign_flipped`) when a changed formula's only edit is a `+` turned into `-` (or back), or a leading `-` added or removed, before a cell, range or function: `=B2+B6` to `=B2-B6`. Not a failure: correcting a wrong sign looks the same as breaking a right one |
| Error hidden | `FAIL` (`error_hidden`) when a changed formula gains an `IFERROR` or `IFNA`, as `=C2/B2-1` to `=IFERROR(C2/B2-1,0)`, or an `XLOOKUP` gains a not-found value it didn't have: a missing key, a broken input or a division by zero then shows that value instead of an error. A formula that already had its `IFERROR` and keeps it isn't reported. Only when the original formula is still there inside: an `IFERROR` that comes with a rewritten formula is a formula change for review |
| Lookup made approximate | `FAIL` (`lookup_made_approximate`) when a changed formula switches a lookup from an exact to an approximate match: `MATCH`'s match type from 0 to 1, -1 or omitted; `VLOOKUP`'s or `HLOOKUP`'s last argument from `FALSE` (or 0) to `TRUE`, 1 or omitted; `XLOOKUP`'s or `XMATCH`'s match mode from exact to -1 or 1. Calls are compared in order, when the formula has as many of them as before |
| Subtotal counted twice | `FAIL` (`subtotal_counted_twice`) when a total's `SUM`, or `SUBTOTAL` 9 or 109, adds up a range holding a subtotal and some of the cells that subtotal adds up, so those amounts count twice: `=SUM(B2:B8)` over lines and the subtotals `B5: =SUM(B2:B4)` and `B8: =SUM(B6:B7)`, `=SUM(B3:B5)` (B3:B4 twice), or `=SUM(B:B)` beside such a column. Recognised subtotals include sums of adjacent ranges on one line (such as `=SUM(B2:B3,B4:B5)`), sums with a literal zero added, `=SUM(range)`, `=SUBTOTAL(9, range)`, or either of the last two rounded (`ROUND`, `ROUNDUP`, `ROUNDDOWN`); a total that subtracts the subtotal's cell again (`=SUM(B2:B5)-B5`) isn't reported, and a `SUBTOTAL` total over `SUBTOTAL` subtotals isn't reported, since `SUBTOTAL` skips them. The [ERR002 examples](LINT.md#err002-a-subtotal-counted-twice) also cover split additions and cancellation of the detail cells. An information finding (`existing_subtotal_counted_twice`) when the original already counted the same subtotal twice. `FAIL` (`cell_counted_twice`) when the edit makes a sum that only adds count some cells twice: one cell in two terms (`=B2+B3+B4+B3`) or a subtotal with some of its cells (`=B5+B3` where B5 is `=SUM(B2:B4)`); not a cell doubled on its own (`=B2+B2`), and not a sum the original already wrote that way, which lint's ERR002 reports |
| Number replaced by text | `FAIL` when a typed number becomes text that looks like a number, and when such text is typed into an empty cell that formulas use, in a column of at least three numbers (twice as many as such texts): `SUM` and most formulas skip it without an error. Text with a leading zero (`00123`) is an identifier and isn't reported |
| Typed number in other units | `FAIL` (`input_rescaled`, check `units_kept`) when a typed number that formulas use changes by 1,000 times or a thousandth (1,250,000 to 1,250, within half a percent, so a number rounded to thousands counts), or, for a rate of 1 or less, by 100 times or a hundredth (0.25 to 25, 25 to 0.25, 0.25 to 0.0025). A review finding when a typed number next to it changed by the same factor, as when a block is converted to other units on purpose. A number no formula uses isn't reported. Correcting a number typed in other units looks the same, and fails too: compare the corrected workbook with one that had the right units |
| Inserted or deleted rows and columns | Cells are compared with where they moved. A range running down rows (or across columns) that stops next to inserted rows (or columns) holding values is a review finding (`range_not_extended`); a row total such as `=SUM(B8:M8)` beside an inserted row isn't reported. A formula deleted with its row or column is listed (`formula_deleted`), not failed; formulas that used it show `#REF!` and fail as new errors |
| Total leaves out inserted lines | `FAIL` (`total_misses_inserted`) when lines holding values are inserted between a range and the formula that adds it up, and the range wasn't extended: a Software line inserted at row 9 above `B10: =SUM(B6:B8)` |
| Renamed sheet | One finding; its cells are compared with the renamed sheet |
| Formula turned into text | `FAIL`: text such as `=D13/D2-1` is plain text, not the formula it reads like; only cells the file stores as formulas count as formulas |
| Name points to different cells | `FAIL` (`name_redirected`) when a defined name refers to different cells, after accounting for moved cells and renamed sheets, whether or not formulas use it. Sheet names and definitions are compared without case, and a sheet's own name without its sheet prefix, as other spreadsheet apps rewrite them on saving |
| Name deleted | `FAIL` (`name_removed`) when a deleted name is still used by formulas; an information finding when nothing uses it |
| Name added | Information finding (`name_added`) |
| Saved result out of date | `FAIL` when a formula's saved result doesn't match the saved values it's calculated from, as when inputs are edited without recalculating. Only formulas built from numbers, cell references, `+ - * / ^ %` and `SUM`, `MIN`, `MAX`, `AVERAGE` are recomputed; others are skipped. A difference under a millionth doesn't count: inputs saved to 15 digits can leave a sum that should be 0 at 1e-9 |
| Requested changes (change list) | When the workbook has a change list sheet ([CHANGE_LIST.md](CHANGE_LIST.md)) or one is given with `--change-list`: each new request is done, done wrong (`FAIL`), not done or unverified, and direct edits no request covers are listed. The change list sheet itself is never compared |
| Your rules (`--rules`) | `must_be_formula` and numeric `assertions` ([INTEGRATIONS.md](INTEGRATIONS.md#rules)): `FAIL` on a broken rule; `INCOMPLETE` when the cell, name or saved result is unavailable |
| Named range | Supported for a workbook- or sheet-scoped name that refers to a single cell |
| Results not saved in the file | Files saved by scripts store formulas without results. Formulas built from numbers, cell references, `+ - * / ^ %` and `SUM`, `MIN`, `MAX`, `AVERAGE` (and formulas built on those) get the result Excel would calculate, so checks and rules can use it; the report lists them under "Calculated by Attestory". A division by zero, a circular reference or any other function leaves the result missing. The check is `INCOMPLETE` only when the edit can reach such a formula: the formula changed, or a cell it uses changed, directly or through other formulas. A formula using `INDIRECT`, `OFFSET`, a table, another workbook or a name that changed counts as reached by any edit. Formulas the edit can't reach give the result they gave before, so they can't hold a new error; they're listed as an information finding (`not_calculated_untouched`) |
| External reference | Listed when detectable; it does not prove the external workbook is valid. Formulas are compared by the workbook each link points to, so an app that renumbers links (`[4]` to `[3]`) on saving changes nothing; a link pointed at another workbook is a formula change |
| Excel formula error | Reported, for example `#REF!`, `#DIV/0!`, `#SPILL!`, or `#CALC!`. An error is new only where the original showed none: a cell whose error changed (`#VALUE!` to `#NAME?`, as in an app without an add-in) is an existing error |
| Formula uses a sheet that doesn't exist | `FAIL` (`missing_sheet`) when a formula refers to a worksheet the workbook doesn't have, as when a script deletes or renames a sheet without updating the formulas that use it; the finding names the cell, its formula and the sheet. Quoted (`'Q4 Plan'!B4`) and 3D (`Jan:Dec!B4`) references are checked; references to other workbooks and text inside string literals are not. An information finding (`existing_missing_sheet`) when the original already had the same broken reference |

## What it compares with

The original is always the workbook you give as `BEFORE`, as it is: nothing
is recorded between runs, and no earlier result is reused. To accept an
intended change, such as a deliberate `+5000` adjustment, compare later edits
with the workbook that has it.

## Checks and outcome

Every check has a status of `passed`, `failed`, `incomplete` or `not_applicable`.

| Exit | Comparison result |
|---|---|
| 0 | `PASS` when all required checks pass. Warnings can remain. |
| 1 | `FAIL` when a required check fails. Successful recalculation preserves confirmed failures in the saved files. |
| 2 | The command could not run, for example because an input was unreadable. |
| 3 | `INCOMPLETE` when a required check could not finish and nothing failed, or when requested recalculation could not finish. |

If Calc cannot complete the request, exit 3 takes precedence even when
the original comparison failed. Inspect `recalculation.original_outcome`
and the findings in the [JSON report](JSON.md#recalculation).

## Known boundaries

- Formula macros and VBA execution are not performed.
- External workbooks are not opened or recalculated.
- The default comparison uses only the built-in evaluator. With
  `--recalculate`, Calc runs on temporary copies with macros disabled.
  Detected external workbook references prevent that extra pass.
- Calc can differ from Excel. Validate Excel-specific behavior in Excel.
  Neither mode writes refreshed values into the inputs.
- Single-cell named ranges are supported. Ambiguous ranges or unsupported
  range expressions are incomplete.
- OneDrive/SharePoint synchronization and merge behavior are deployment-specific.

## Reproducible corpus

The labeled fixtures in
[`tests/fixtures/excel_verification/cases.yaml`](../tests/fixtures/excel_verification/cases.yaml)
cover:

- Row insertion with a named range
- Formula deletion/hardcoded replacement
- Missing formula caches
- Unresolved external references

The cases run in the pytest matrix in CI.
