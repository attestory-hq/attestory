# Excel verification coverage

Attestory snapshots Excel workbooks from `openpyxl` formula/value views and
writes Zstandard-compressed Parquet fingerprints. It compares worksheets,
cells, formulas, normalized formulas, cached values, named ranges, and Excel
formula errors against a saved baseline.

## Supported checks

| Check | Result |
|---|---|
| Formula remains a formula | `FAIL` for a hardcoded replacement or missing formula |
| Formula changed | Included as a formula-edit finding. A range written with its sheet on both ends (`Deals!F6:Deals!F8`) is the same as `Deals!F6:F8` |
| Formula cleared or removed | `FAIL` |
| Formula not updated after cells moved | `FAIL` when a formula keeps its exact text although the rows, columns or sheet it refers to moved (for example after openpyxl's `insert_rows`, which doesn't adjust formulas) |
| Range narrowed | `FAIL` when a formula's only change is a range that now covers fewer cells, such as `=SUM(B2:B13)` to `=SUM(B2:B12)` |
| Typed number added to a formula | `FAIL` when a formula keeps its references but adds a constant, such as `=SUM(B2:B13)+5000`. Only a small edit counts: the formula keeps its shape and gains no new cells, so a rewritten formula, or `x+0` and `x*1`, which turn text into a number, is a formula change for review |
| Limit added to a formula | `FAIL` when a formula keeps its references but is newly wrapped in `MAX` or `MIN` with a typed number, such as `=MAX(SUM(D2:D13),20000)`; the digits of `ROUND`, `ROUNDUP` and `ROUNDDOWN` don't count |
| The same change in many cells | Formulas of one kind that changed the same way (in position-independent form) in cells side by side are shown once, as a group with its range, count and change, for example "BvA!C2:C41: the same change in 40 cells (range extended L to M)". Every finding stays in the JSON with its group id; blocking findings are never grouped |
| Change applied to only part of a block | A review finding when a block of formulas shared one pattern in the original and only some of them got the same change; it names the changed cells and the rest |
| Formula differs from its neighbours | A new or changed formula that breaks the pattern its row or column neighbours share: `FAIL` when it has a typed number where they use a cell (a new 2031 column reading `=G3*(1+0.08)` beside `=F3*(1+Inputs!$B$3)`), otherwise a review finding. The first cell of a series, totals and subtotals that sum the cells before them, cells whose neighbours disagree, and cells already out of line in the original aren't reported |
| Cell reference replaced by a typed number | `FAIL` when a changed formula drops a reference and gains a number, whether calculated with, compared with or passed to a function: `=D3*(1+Inputs!$B$3)` to `=D3*(1+0.15)`, `>Params!$B$3` to `>1000`, `=B5*C5` to `=1140`. The number must stand where the reference was, or be added to a formula that otherwise kept its shape; in a rewritten formula it's a formula change for review |
| Error hidden | `FAIL` (`error_hidden`) when a changed formula gains an `IFERROR` or `IFNA`, as `=C2/B2-1` to `=IFERROR(C2/B2-1,0)`, or an `XLOOKUP` gains a not-found value it didn't have: a missing key, a broken input or a division by zero then shows that value instead of an error. A formula that already had its `IFERROR` and keeps it isn't reported. Only when the original formula is still there inside: an `IFERROR` that comes with a rewritten formula is a formula change for review |
| Lookup made approximate | `FAIL` (`lookup_made_approximate`) when a changed formula switches a lookup from an exact to an approximate match: `MATCH`'s match type from 0 to 1, -1 or omitted; `VLOOKUP`'s or `HLOOKUP`'s last argument from `FALSE` (or 0) to `TRUE`, 1 or omitted; `XLOOKUP`'s or `XMATCH`'s match mode from exact to -1 or 1. Calls are compared in order, when the formula has as many of them as before |
| Subtotal counted twice | `FAIL` (`subtotal_counted_twice`) when a total's `SUM`, or `SUBTOTAL` 9 or 109, adds up a range holding a subtotal and every cell that subtotal adds up, so those amounts count twice: `=SUM(B2:B8)` over lines and the subtotals `B5: =SUM(B2:B4)` and `B8: =SUM(B6:B7)`, or `=SUM(B:B)` beside such a column. A subtotal is a cell that is only `=SUM(range)` or `=SUBTOTAL(9, range)`; a `SUBTOTAL` total over `SUBTOTAL` subtotals isn't reported, since `SUBTOTAL` skips them. An information finding (`existing_subtotal_counted_twice`) when the original already counted the same subtotal twice |
| Number replaced by text | `FAIL` when a typed number becomes text that looks like a number |
| Inserted or deleted rows and columns | Cells are compared with where they moved. A range running down rows (or across columns) that stops next to inserted rows (or columns) holding values is a review finding (`range_not_extended`); a row total such as `=SUM(B8:M8)` beside an inserted row isn't reported. A formula deleted with its row or column is listed (`formula_deleted`), not failed; formulas that used it show `#REF!` and fail as new errors |
| Total leaves out inserted lines | `FAIL` (`total_misses_inserted`) when lines holding values are inserted between a range and the formula that adds it up, and the range wasn't extended: a Software line inserted at row 9 above `B10: =SUM(B6:B8)` |
| Renamed sheet | One finding; its cells are compared with the renamed sheet |
| Formula turned into text | `FAIL`: text such as `=D13/D2-1` is plain text, not the formula it reads like; only cells the file stores as formulas count as formulas |
| Name points to different cells | `FAIL` (`name_redirected`) when a defined name refers to different cells, after accounting for moved cells and renamed sheets, whether or not formulas use it. Sheet names and definitions are compared without case, and a sheet's own name without its sheet prefix, as other spreadsheet apps rewrite them on saving |
| Name deleted | `FAIL` (`name_removed`) when a deleted name is still used by formulas; an information finding when nothing uses it |
| Name added | Information finding (`name_added`) |
| Saved result out of date | `FAIL` when a formula's saved result doesn't match the saved values it's calculated from, as when inputs are edited without recalculating. Only formulas built from numbers, cell references, `+ - * / ^ %` and `SUM`, `MIN`, `MAX`, `AVERAGE` are recomputed; others are skipped. `--recalculate` checks every formula when LibreOffice is installed. A difference under a millionth doesn't count: inputs saved to 15 digits can leave a sum that should be 0 at 1e-9 |
| Requested changes (change list) | When the workbook has a change list sheet ([CHANGE_LIST.md](CHANGE_LIST.md)) or one is given with `--requests`: each new request is done, done wrong (`FAIL`), not done or unverified, and direct edits no request covers are listed. The change list sheet itself is never compared |
| Numeric assertion | `PASS` when executed and satisfied; `FAIL` on mismatch; `INCOMPLETE` when the value or cache is unavailable |
| Named range | Supported for a workbook- or sheet-scoped name that refers to a single cell |
| Formula cache | Missing/stale cached values are reported |
| Results not saved in the file | Files saved by scripts store formulas without results. Formulas built from numbers, cell references, `+ - * / ^ %` and `SUM`, `MIN`, `MAX`, `AVERAGE` (and formulas built on those) get the result Excel would calculate, so checks and rules can use it; the receipt lists them under "Calculated by Attestory". A division by zero, a circular reference or any other function leaves the result missing. The check is `INCOMPLETE` only when the edit can reach such a formula: the formula changed, or a cell it uses changed, directly or through other formulas. A formula using `INDIRECT`, `OFFSET`, a table, another workbook or a name that changed counts as reached by any edit. Formulas the edit can't reach give the result they gave before, so they can't hold a new error; they're listed as an information finding (`not_calculated_untouched`) |
| LibreOffice recalculation | Forces a full recalculation of a temporary copy, so stale and missing caches are replaced; failures make value-dependent checks `INCOMPLETE` |
| Functions LibreOffice can't evaluate | A formula that returns `#NAME?` only after recalculation (for example XLOOKUP before LibreOffice 24.8) is `INCOMPLETE`, not a workbook error |
| External reference | Listed when detectable; it does not prove the external workbook is valid. Formulas are compared by the workbook each link points to, so an app that renumbers links (`[4]` to `[3]`) on saving changes nothing; a link pointed at another workbook is a formula change |
| Excel formula error | Reported, for example `#REF!`, `#DIV/0!`, `#SPILL!`, or `#CALC!`. An error is new only where the original showed none: a cell whose error changed (`#VALUE!` to `#NAME?`, as in an app without an add-in) is an existing error |
| Formula uses a sheet that doesn't exist | `FAIL` (`missing_sheet`) when a formula refers to a worksheet the workbook doesn't have, as when a script deletes or renames a sheet without updating the formulas that use it; the finding names the cell, its formula and the sheet. Quoted (`'Q4 Plan'!B4`) and 3D (`Jan:Dec!B4`) references are checked; references to other workbooks and text inside string literals are not. An information finding (`existing_missing_sheet`) when the original already had the same broken reference |

## Baselines

Each audit records the baseline it was compared against (`baseline_version`,
`baseline_audit_id`) and whether it can become the next baseline
(`baseline_eligible`).

- A `PASS` audit becomes the baseline for later audits.
- A `FAIL` audit never does, so committing a broken workbook again still fails.
- An `INCOMPLETE` audit becomes the baseline only when no baseline exists yet
  (for example the first capture of a workbook).
- `attestory approve <file> [--version N | --audit-id ID] [-m note]` marks a
  reviewed audit as the baseline, for example an intended `+5000` adjustment
  or a range that was meant to shrink. Approving a `FAIL` requires `--force`. The
  approval is recorded in `history.json` and `changelog.md`; it is not part of
  the signed manifest.

`attestory diff`, `attestory report`, `status --json`, and `GET /v1/diff`
compare an audit with the baseline it was audited against. History written
before this change has no baseline fields and is compared with the preceding
audit, as before.

## Required check execution

Every manifest and receipt can list required checks with:

- `executed`
- `failed`
- `skipped`
- `unsupported`

Each entry includes the check, artifact location, required status, and reason.
Skipped or unsupported required checks block PASS.

## Known boundaries

- Formula macros and VBA execution are not performed.
- External workbooks are not opened or recalculated.
- Attestory does not replace the submitted workbook during LibreOffice
  recalculation.
- Single-cell named ranges are supported. Ambiguous ranges or unsupported
  range expressions are incomplete.
- LibreOffice is optional and must be installed for `--recalculate`.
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
