# Lint rules

`attestory lint` checks one workbook on its own, with no original to compare
against. Each rule looks for a mistake that leaves no error in Excel: the
workbook opens, the numbers look plausible, and they are wrong. Findings use
the same plain-language format as `attestory compare`.

```sh
attestory lint Model.xlsx                   # default rules
attestory lint *.xlsx --select ALL          # every rule
attestory lint Model.xlsx --select ERR --ignore ERR006
attestory lint Model.xlsx --json            # for agents and scripts
attestory lint Model.xlsx --html-report report.html
```

No terminal? Drop a workbook on the
[browser checker](https://getattestory.com/): it runs these rules in the page, with the same
results (the browser and Python engines are tested against each other).

A workbook **fails** when a rule that decides the outcome finds an
[error](#errors-warnings-and-advisories); the command then exits 1 (2 when a
workbook can't be read or a rule code is unknown, 3 when such a rule stopped
at the [time limit](#time-limit) and nothing failed). Warnings and advisories
don't fail a workbook unless you ask for it with
[`--fail-on`](#failing-on-warnings). The `--json` output is described field
by field in [JSON output](JSON.md).

A rule fires where it shouldn't? [Report a false alarm](https://github.com/attestory-hq/attestory/issues/new?template=false_alarm.yml).
Want a rule that isn't here? See [Rule ideas](RULE_IDEAS.md), and
[Writing a lint rule](WRITING_A_RULE.md) to add one.

If the workbook contains only values and has no findings or stopped rules,
the readable result says “No formulas to check”. JSON still reports `PASS`
with zero formulas in coverage, and the exit code remains zero.

## Errors, warnings and advisories

Every finding has a level, shown in words in the terminal, the HTML report,
the browser checker and the desktop app:

- **Error**: a calculation that is demonstrably broken within what the rule
  checks: an error shown, a blocked array, cells added twice, ranges paired
  one row apart. An error from a rule that decides the outcome fails the
  check. The finding states what Excel does, not what the author meant.
- **Warning**: a pattern worth a look that may be deliberate, such as a
  formula that differs from its neighbours. It doesn't fail the check.
- **Advisory**: a practice, performance or compatibility note. It never
  says a result is wrong and doesn't fail the check.

In JSON these are the `severity` values `blocking`, `review` and `info`.

A report also says what it covered: how many sheets, formulas and rules, and
how many formulas have no saved result (rules that read what a formula shows
can't check those). `PASS` means no finding reached the configured failure
threshold in what the rules covered; warnings or advisories may still appear.
It doesn't mean the workbook is right.

## Failing on warnings

By default only errors fail a workbook. `--fail-on` lowers the bar for
automation that wants it, without changing which rules run:

```sh
attestory lint Model.xlsx --fail-on warning    # warnings fail too
attestory lint Model.xlsx --fail-on advisory   # anything at all fails
```

or `fail_on = "warning"` in [settings](#settings). The level includes the ones
above it. A rule's check counts toward the outcome when the rule is required
(see the table below) or can produce findings at that level, so a lower bar
also turns those rules stopping at the time limit into `INCOMPLETE`: no level
turns an unfinished check into a `PASS`. Selecting an experimental advisory
rule never fails a workbook unless you ask for `--fail-on advisory`. Exit
codes stay the same: 1 for `FAIL`, 3 for `INCOMPLETE`.

## Time limit

Each rule may take 10 seconds per workbook. On a very large workbook (hundreds
of thousands of cells) a rule that runs longer stops: its findings so far are
dropped, its check says it stopped, the headline says how many rules stopped,
and the report lists them under what wasn't inspected. When an `ERR` rule
stopped and nothing failed, the outcome is `INCOMPLETE` (exit code 3): no
problem was found, but not everything was checked. Rules that did finish still
report what they found, so a workbook can fail with other rules stopped.

```
attestory lint Big.xlsx --time-limit 60    # a minute per rule
attestory lint Big.xlsx --no-time-limit    # let every rule finish
```

The desktop app uses the same 10-second limit.

## Settings

The nearest `.attestory.toml` or `pyproject.toml`, in the current folder or
above it, can choose the rules. The command line wins over the file.

```toml
# .attestory.toml
[lint]
select = ["ERR", "STR"]   # codes or prefixes; "ALL" for every rule
ignore = ["ERR006"]
fail_on = "warning"       # error (the default), warning or advisory
```

```toml
# pyproject.toml
[tool.attestory.lint]
ignore = ["STR001"]
```

## Rules

Each rule has four properties, independent of each other:

- **On by default**: whether it runs when you don't select rules.
- **Maturity**: `stable`, or `experimental` (measured on few cases; its
  behaviour may still change; always off by default), or `deprecated`.
- **Findings can be**: `blocking` (fails the check), `review` (worth a look)
  or `info`. Some rules choose per finding, as described in their section.
- **Decides the outcome**: whether the rule's check decides `PASS`, `FAIL` or
  `INCOMPLETE`. A blocking finding from such a rule makes the report `FAIL`;
  the rule stopping at the time limit makes it `INCOMPLETE` when nothing failed.

| Code | Checks | Category | On by default | Maturity | Findings can be | Decides the outcome |
|---|---|---|---|---|---|---|
| `ERR001` | Ranges in conditional sums and lookups line up | correctness | on | stable | blocking | yes |
| `ERR002` | Totals don't count a subtotal twice | correctness | on | stable | blocking, review | yes |
| `ERR003` | No typed numbers next to cell references in formulas | correctness | off | stable | info | yes |
| `ERR004` | Dynamic arrays aren't blocked (#SPILL!) | correctness | on | stable | blocking | yes |
| `ERR005` | Approximate lookups use sorted data | correctness | on | stable | blocking, review | yes |
| `ERR006` | No cells show Excel errors | correctness | on | stable | blocking, review | yes |
| `ERR007` | No circular references | correctness | on | stable | blocking, review | yes |
| `ERR008` | No formulas refer to deleted cells behind a result | correctness | off | experimental | blocking | yes |
| `ERR009` | Dates in formulas aren't typed as text | correctness | on | stable | review | yes |
| `STR001` | Formulas follow the pattern of their row or column | structure | on | stable | review | no |
| `STR002` | Columns of numbers hold no numbers stored as text | structure | off | experimental | review | no |
| `STR003` | Column totals include the numbers right above them | structure | off | experimental | review, info | no |
| `STR004` | Assumptions aren't typed into many formulas | structure | off | experimental | info | no |
| `PERF001` | No volatile functions | performance | off | stable | info | no |
| `PERF002` | Array calculations don't run over whole columns | performance | off | stable | info | no |
| `REF001` | Sheet names aren't typed as text in INDIRECT | references | on | stable | review | no |
| `CALC001` | Formulas have saved results | coverage | on | stable | info | no |
| `COMP001` | Functions work in Excel 2019 and earlier | compatibility | off | stable | info | no |

Excel cell addresses are case-insensitive. For example, `b3:B5` and
`B3:B5` identify the same cells, including in files written by scripts.

### ERR001: ranges that don't line up

`SUMIFS`, `COUNTIFS`, `AVERAGEIFS`, `MAXIFS`, `MINIFS`, `SUMIF` and
`AVERAGEIF` pair their ranges cell by cell, and `INDEX(range, MATCH(key,
other, 0))` returns from `range` the position found in `other`. When the
ranges start on different rows (or, for ranges across a row, different
columns), each value is matched with a cell a few rows away, and Excel shows
no error. The finding says which way and how far, and names the other range's
column header when it has one ("Each value is matched with the Region one row
above it"), so you can tell a mistake from an offset you meant, such as each
month compared with the one before.

    =SUMIFS(C3:C100, A2:A99, "North")       flagged: start 1 row apart
    =INDEX(B3:B50, MATCH(k, A2:A49, 0))     flagged
    =SUMIF(A2:A100, "North", B2:B90)        not flagged: SUMIF resizes from B2
    =SUMIF(A2:A100, "North", B3)            flagged: SUMIF adds from B3:B101
    =SUMIFS((C3:C100), A2:A99, "North")     flagged, like the first
    =SUMIFS(B10:B12, A2:A4, "North")        not flagged: a table of its own
    =SUMIFS(B4:B6, A2:A4, "North")          flagged: they share row 4
    =SUMIF(A2:A4, "North", B10:B13)         flagged: a sum range of another size

Ranges of different sizes that start together still pair the right cells, so
they aren't reported. Nor are ranges of the same size that share no row (no
column, for ranges across a row): a table laid out apart from its criteria,
lower down or on another sheet, is deliberate. `SUMIF` and `AVERAGEIF` read their sum range from its
first cell, as many cells as the criteria range, so a single cell there is
checked as that range. Parentheses around a range or MATCH and unary plus
on MATCH leave the pairing intact, as does adding or subtracting literal zero.
A position adjustment such as `MATCH(...)+(1)` is skipped.
When the first range is known, each other
plain range is still checked even if another criterion uses a name,
an expression such as OFFSET or an external workbook. Copies of one
misaligned formula on a sheet (as Excel copies it, across or down) are one finding that lists every copy.

Every range in a call is compared with the first, and each different offset
is its own finding: in `=SUMIFS(C2:C9, A3:A10, "North", B5:B12, ">0")` the
criteria start 1 and 3 rows from the sum range, two findings. Ranges out of
line by the same offset are one finding. A formula's findings are listed the
same way however its calls are ordered.

`XLOOKUP` and `FILTER` ranges are checked for the usual way they drift apart:
the formula is copied down, one range is fixed with `$` and the other is not,
so the other moves with each copy. `XLOOKUP` returns the value on the row
where it finds the key, so its lookup and return ranges line up; `FILTER`
keeps the rows of its array whose test is true, so the ranges its test reads
line up with the array. The return range and the array may be a table several
columns wide (several rows tall, for ranges across a row).

    =XLOOKUP(k, $A$2:$A$99, C3:C100)                  flagged: copied down, C2:C99 moved 1 row
    =XLOOKUP(k, $A$2:$A$99, C3:E100)                  flagged: the table starts 1 row lower
    =FILTER($C$2:$C$99, A3:A100 = "North")            flagged
    =FILTER($C$2:$E$99, ($A$2:$A$99 = "North") * (B3:B100 > 0))   flagged: B3:B100
    =FILTER($C$2:$C$99, ISNUMBER(SEARCH("x", A3:A100)))   flagged
    =FILTER($C$2:$C$99, ISNUMBER(MATCH(A2:A99, list, 0)))   not flagged: list is looked in

Ranges fixed alike (both with `$`, or both without) are not compared: a
lookup that reads a neighbouring row on purpose, such as the previous row's
value, is written that way, and one mistyped by hand can't be told from it.
Nor are ranges of different lengths, or an offset another range in the same
formula explains, as in `=FILTER($B$3:$B$10, A3:A10 <> A2:A9)`, which keeps
the rows that differ from the row above.

Only ranges the test reads row by row are compared: on their own, in
parentheses, or in functions that work on each cell, such as `ISNUMBER`,
`LEFT`, `YEAR` or `IF`, and the text `SEARCH` and `FIND` look in. A range given
to `MATCH`, `COUNTIF` or another function may be a list to look in, not rows
to test. A `LET` variable counts as the range it holds.

### ERR002: a subtotal counted twice

A total whose range includes a subtotal and some or all of the cells that
subtotal already adds up, such as `=SUM(B2:B10)` over items in B2:B4 and
B6:B9 with subtotals in B5 and B10. The finding names the cells counted twice.
`SUBTOTAL(9, ...)` over `SUBTOTAL`s is fine: it skips them.

A subtotal is a cell that is only `=SUM(range)` or `=SUBTOTAL(9, range)`, or
one of those in `ROUND`, `ROUNDUP` or `ROUNDDOWN` with a number of digits. A
cell that adds an unbroken run of cells along one column or row once on
the same sheet is one too. Examples include `=B2+B3+B4`, `=SUM(B2:B3)+B4`,
`=SUM(B2:B3,B4:B5)` and `=SUM(B2:B4)+0`. Anything more, such as `=SUM(B2:B4)*1.1`,
`=B2-B3`, or cells with a gap between them (`=B2+B4`), isn't taken for a
subtotal.

If the only overlaps come from single-cell copies like `=SUM(B5)`,
`=SUM($B5)` or `=+SUM(B5)`, the finding is a warning. Repeating one
amount may be intentional. An explicit range such as `SUM(B5:B5)`
still counts as a subtotal, as does a multi-cell range.

    =SUM(B2:B5)            flagged: B5 is =SUM(B2:B4)
    =SUM(B2:B5)            flagged: B5 is =B2+B3+B4
    =SUM(B3:B5)            flagged: B3:B4 counted twice
    =SUM(B2:B5)-B5         not flagged: the subtotal is taken back out
    =SUM(B2:B5)-B2         flagged: B3 and B4 are still counted twice
    =SUM(B5:B6)            not flagged: the subtotal alone

For an unrounded sum on the same sheet, ERR002 also checks whether
separate terms count the entire block twice. With `B5 = SUM(B2:B4)`:

    =SUM(B2:B4,B5)           flagged: details plus their subtotal
    =SUM(B2:B4)+B5           flagged: the same addition in two terms
    =SUM(B2:B5)-B5+SUM(B2:B4) flagged: the details remain twice
    =SUM(B2:B5)-SUM(B2:B4)   passes: only the subtotal remains
    =SUM(B2:B5)-B2-B3-B4     passes: each detail is removed once
    =SUM(B2:B5)/2            passes: two copies divided by two

A halved SUM can also cover several separate blocks along one row or
column. Each block must end with a plain SUM of exactly its preceding
details. Blank cells before, between or after the blocks are allowed (up
to 4,096 cells checked).
An extra amount, a partial block, overlapping subtotals or a nested grand
total prevents this exception. Multiplying by 0.5 works on either side.

This extra check covers direct cell references and SUM arguments combined
with addition or subtraction, or a single SUM divided by two or multiplied by 0.5. For partial
overlaps and more complex expressions the usual range check still applies.

A subtotal taken back out is recognised when the formula's own structure
proves the total adds it up exactly as often as it takes it out, so its value
can't depend on the subtotal. Only these steps are followed: `+` and `-`,
parentheses, a leading `-`, `SUM` and `SUBTOTAL(9, ...)`, and wrappers
around parts that already cancel: `ROUND`, `ROUNDUP` or `ROUNDDOWN`,
multiplying by a separate cell, multiplying or dividing by a typed number, an `IF` whose condition doesn't
use the subtotal and whose other branch doesn't add it up, and `MAX` or `MIN`
(they return one of their arguments) when no argument adds it up.

    =SUM(B2:B5)-(B5)             not flagged
    =SUM(B2:B5)-SUM(B5)          not flagged
    =ROUND(SUM(B2:B5)-B5,2)      not flagged
    =(SUM(B2:B5)-B5)/1000        not flagged
    =IF(A1="",SUM(B2:B5)-B5,0)   not flagged
    =MAX(SUM(B2:B5)-B5,0)        not flagged
    =ROUND(SUM(B2:B5),2)         flagged: rounding doesn't take B5 out
    =ROUND(SUM(B2:B5),2)-B5      flagged: B5 is inside the rounding
    =MAX(SUM(B2:B5),0)           flagged: MAX doesn't take B5 out
    =SUM(B2:B5)-ABS(B5)          flagged: equal only if B5 isn't negative
    =SUM(B2:B5)-IF(A1,B5,0)      flagged: B5 is taken out only sometimes
    =(SUM(B2:B5)-B5)/C1          flagged: divided by a cell, not a typed number
    =(SUM(B2:B5)-B5)*C2          not flagged: B5 cancels before multiplication
    =SUM(B2:B5)-B5*0.5           flagged: half of B5 is still counted twice

A sum that only adds (cells, ranges and `SUM` joined by `+`, with a leading
sign at most) and adds some cells twice is a warning (`cell_counted_twice`):
one cell or range given in two terms, or a subtotal given with some of the
cells it already adds up. One of the cells counted twice must hold a number
other than 0. With `B6 = SUM(B2:B5)`:

    =C2+C3+C4+C3                 warning: C3 twice
    =SUM(C2:C4,C3)               warning: C3 is in the range too
    =B6+B3+B4                    warning: B3 and B4 are in B6
    =C2+C2                       not flagged: doubling one cell is often meant
    =B6+B7                       not flagged: B7 isn't in B6
    =D10+$C$2                    not flagged: a running series adds a step

It's a warning, not an error, since a cell is sometimes meant to count
double; write `2*C2` to say so.

### ERR003: a typed number in a formula (off by default)

A number in arithmetic next to cell references, such as `=B4*1.05` or
`=C9-0.21*C9`: an assumption that is easy to miss and isn't updated with the
inputs. Numbers that are settings rather than assumptions aren't reported
(`ROUND(x, 2)`, `VLOOKUP(..., 3, FALSE)`, `DATE(2026, 1, 1)`), nor are 0, 1,
-1, 2, 12, 100, 365, 1000 and 1000000. It is off by default because sound
models use typed numbers too; select it to review them.

### ERR004: a dynamic array blocked (#SPILL!)

A formula such as `=FILTER(...)` or `=SORT(...)` whose results need cells
that hold something else, saved showing `#SPILL!`.

### ERR005: an approximate lookup on unsorted data

`VLOOKUP` and `HLOOKUP` without `FALSE`, `MATCH` without `0`, and `LOOKUP`
match approximately: they return the nearest value, which is only right when
the data is sorted (ascending; descending for `MATCH(..., -1)`). An
approximate lookup on sorted data, such as a table of tax or discount
brackets, is how they're meant to be used and isn't reported. One on unsorted
data returns values from the wrong row without an error. An empty argument
(`MATCH(k, A2:A9,)`) means 0, an exact match. Lookups on one sheet into the
same unsorted data with the same function are one finding that lists every
formula: sorting the data or matching exactly fixes them all.

Every lookup in a formula is checked, nested ones included: in
`=MATCH(2,A1:A4,1)+MATCH(2,B1:B3,1)` each `MATCH` is its own finding, and a
warning for the first never hides an error for the second. The findings are
the same, in the same order, however the formula is written; the same lookup
twice in a formula is listed once.

Keys in Excel's order (numbers, then text, then FALSE, then TRUE; the reverse
for `MATCH(..., -1)`) are never reported. Otherwise the order that counts is
among the keys of the type of the value looked up, because an approximate
lookup skips keys of another type: numbers out of order under a number
looked up are an error, text in the middle of them isn't.

- **Error:** keys of the lookup value's type out of order (`1, 4, 3` with a
  number looked up; `"Z", "A"` with text looked up).
- **Warning, heading:** those keys are in order, with text that doesn't look
  like a number above them (`"Rate"` or `"Date", "Units"` above sorted
  numbers). The lookup usually still finds the right row.
- **Warning, mixed types:** those keys are in order, with keys of another
  type among them, numbers stored as text (`"100", "200"` above `300, 400`),
  or TRUE/FALSE: the lookup usually never matches those cells.

The type looked up is read from the formula: a typed value, or a cell with a
value. For an expression, or an empty or uncalculated cell, the keys' own main
type counts; with as many text keys as numbers nothing can be said, and the
finding is a warning. The JSON's `key_type` says which type's order was
checked. Blank cells, errors and formulas without a saved result are skipped:
they're never the reason for an error, and their own order isn't checked.

Compatibility: Microsoft documents the sort order and that approximate
lookups need sorted data, not how they treat keys of another type. That they
skip them is what the common `LOOKUP(9.99E+307, A:A)` and `LOOKUP(2, 1/(...))`
idioms rely on; Attestory assumes it, which is why mixed types are a warning
rather than silence.

Keys are compared as Excel compares them: numbers (dates and times by the
number stored, in the workbook's own date system, 1900 or 1904), then text
ignoring case, then `TRUE`/`FALSE`. Formatting a key as a date doesn't change
whether the keys are in order.

### ERR006: Excel errors

Cells showing `#REF!`, `#DIV/0!`, `#VALUE!`, `#NAME?`, `#NUM!`, `#NULL!` or
`#N/A`, one finding per sheet and error. `#N/A` usually means a lookup found
nothing, which can be intended, so it is worth a look rather than a problem.

An error spreads to every formula that uses the cell, so most cells showing
one only pass it on. The finding says how many of its cells use a cell that
shows an error, how many refer to deleted cells (`=B5+#REF!`) and how many
hold the error as a typed or pasted value, with no formula to fix. It points
at the first cell that doesn't only pass an error on, where fixing starts:
`=1/D3` rather than the `=C3*2` above it that uses it. A cell that reads an
error range only for its size or position (`ROWS`, `COLUMN`) doesn't count as
using it.

Some spreadsheet programs store diagnostic text in error cells. ERR006
groups unrecognized error text across sheets into one warning. Open the
workbook in Excel and recalculate before relying on those results.

### ERR007: circular references

Formulas whose result depends on itself, directly (`=SUM(B2:B10)` in B10) or
through other cells (A1 uses B1, which uses A1). Excel can't calculate them:
it warns and shows 0 or an old result. One finding per loop; the same loop
copied down or across (D5 and E5 needing each other, then D6 and E6, ...)
is one finding listing every copy, and formulas that each use their own
result are reported together, one finding per sheet.

Each loop is classed on its own before loops are grouped: a loop that runs
only through the results of IF functions (`=IF(C1,A1,0)` in A1) is a warning,
any other loop an error (with iterative calculation off). Only loops of the
same class share a finding, so `=B2+1` in B2 is its own error and leaves A1's
warning as it is. A loop of connected cells is one finding, an error when any
part of it runs whichever way the IF conditions go.

Whether a loop runs only through IF results and whether iterative calculation
is on are independent, and the finding says each that applies: a loop only
through IF results in a workbook with iteration on says both (and isn't
claimed to be active, nor to settle). The JSON keeps both as `through_if`
and `iterative`. With iteration on every loop is a warning, but loops only
through IF results and other loops are still separate findings.

Excel counts every cell of a range a formula reads, so `=INDEX(B:B, 3)` in B2
is a loop even though it returns B3. Ranges given to functions that only use
their position or size (`ROW`, `ROWS`, `COLUMN`, `COLUMNS`, `CELL`, `ISREF`,
...) aren't, so running counters like `=ROWS($A$2:A2)` aren't reported. When
the workbook has iterative calculation turned on, loops are usually
deliberate (interest on an average balance, a timestamp that keeps its first
value), and they are warnings rather than errors. So is a loop that runs only
through the results of `IF` functions (`=IF($E$1,B1,0)+1` in A1 with
`=A1*2` in B1): it matters only when the conditions pick those results.
Excel still reports it as a circular reference, because it counts every
reference a formula contains, so it's still reported. A loop through an
`IF`'s condition is an error: the condition is always evaluated. Formulas whose cells
can't be told from their text (`INDIRECT`, `OFFSET`, other workbooks) are
skipped, so a loop through one isn't reported.

### ERR008: a formula that refers to deleted cells behind a result (off by default, experimental)

When a row, column or sheet a formula refers to is deleted, Excel rewrites
that reference as `#REF!`: `=B5+#REF!`, `=SUM(Data!#REF!)`. Usually the cell
then shows `#REF!` (ERR006). But when the reference sits behind `IFERROR`, an
`ISERROR` or `ISNUMBER` test, or an `IF` branch that isn't taken, the cell
shows a normal-looking result: a total that silently skips a line, a lookup
on a deleted table that returns 0 on every row, a flag that can never be 1.
Nothing in the cell shows the reference is gone.

    =IFERROR(Q85/#REF!-1,"N/A")                flagged: a missing denominator hidden by text
    =IF(ISNUMBER(#REF!),"Y","N")               flagged: always "N"
    =IFERROR(VLOOKUP(A2,#REF!,3,FALSE),0)      flagged: a deleted lookup table
    =IF(F2,#REF!,"")                           flagged: an error waiting for F2
    =B5+#REF!                                  not flagged here: it shows #REF! (ERR006)
    ="#REF!"&A1                                not flagged: text, not a reference

Formulas without a saved result aren't checked (CALC001 reports them).
Copies of one formula on a sheet are one finding. It fails the workbook when
selected: a reference to deleted cells is never what a formula is meant to
compute. Off by default while it's measured on more workbooks.

### ERR009: a date typed as text in a formula

Excel turns text such as `"03/01/2026"` into a date by the computer's
regional settings: 1 March 2026 in the United States, 3 January 2026 in most
other countries. A formula that does sums with such text gives a different
result depending on who opens the workbook: `="03/01/2026"-"02/01/2026"` is
28 days in one, 1 day in the other. One finding per sheet, a warning: the
formula works where it was written.

    =B2-"01/02/2026"                       flagged: 2 January or 1 February
    =SUMIFS(C:C,A:A,">=03/04/2026")        flagged: inside a criterion too
    =B2-"2026-02-01"                       not flagged: ISO dates have one reading
    =B2-"13/02/2026"                       not flagged: 13 can't be a month
    =B2-"05/05/2026"                       not flagged: the same day either way
    ="Due 01/02/2026"                      not flagged: text with a date in it
    =B2-DATE(2026,2,1)                     not flagged

Dates may be written with `/`, `-` or `.` and a two- or four-digit year. A
formula that is only the text (`="01/02/2026"`) shows it as typed, so it
isn't reported.

### STR001: a formula that breaks its row's pattern

The same check `attestory compare` runs on edited cells, applied to every
formula: a cell whose formula differs from the pattern its neighbours share,
such as `=D3*1.05` among `=C3*(1+$B$1)`, `=E3*(1+$B$1)`. A cell that dropped
an input its neighbours use is reported as worth a look, and the finding
shows the formula the pattern would give. That holds when the cell has a typed
number in place of the input (`=B4*0` for a waived fee among `=B2*$F$1`):
on its own a workbook can't tell a slip from a deliberate exception, so STR001
never fails a workbook. `attestory compare` fails such a cell when the edit
made the swap. Not reported: the first cell of a
series, totals whose range includes the cells before them, cells that read
every neighbour setting the pattern (a variance such as `=C5-B5` beside two
totals), formulas that differ only in spelling (`=+A1` or `=(A1)` where the
neighbours have `=A1`, or local references differing only by `$` signs or
the current sheet prefix), equivalent flat additions using `SUM` or `+`
(up to 512 inputs on the current sheet, counting repeats, all numeric or
blank, with no missing formula results), and cells that match their neighbours the other way
(a column in a table whose columns differ by design), also past one blank
spacer row or column (two blocks of line items with the same layout), and
cells that start or end a run of their own formula after which the pattern
doesn't come back (an extra term from one month on is a change of
structure, not a slip), the first cell of a series whose formulas read the
cell before them (`=+D10`, `=+E10` after a first value they can't compute),
a date in a series of dates that steps by another number of days (`+3` over a
weekend among `+1`), a cell in line with the next block past one blank cell
(two blocks of one line whose totals cover different rows), and a whole line
that differs from the lines beside it the same way (a row that reads its own
column of factors, where the rows around it read another). One or two cells that differ, with the pattern
coming back after them, are still reported. A line that alternates two
formulas (amount, change, amount, change) isn't a pattern broken at every
other cell either: a cell two or four away with the same formula shows it. Cells on one sheet that
break their pattern the same way (the same formula where the neighbours have
the same other one) are reported together, as one finding listing them all.

When just two neighbours agree, lint looks for a close edit (at least
60% shared tokens in order after translation), a new number of 1,000 or
more, a broken alternating pattern, or a typed replacement other than
zero, NA or a boolean. It also keeps a formula that reads only some of
the expected inputs (`=B4` where `=A4*B4` was expected, `=200*Rate` for
`=A4*B4*Rate`) and a single link one row or column away from the
expected one (`=Budget!E10` for `=Budget!E9`). For other simple links it checks for three consecutive
matching links before reporting a changed link or a numeric adjustment.
At the end of three or more matching calculations, lint also keeps
unexpected calculations and formulas reduced to one of their inputs.
Multiplication replacing an anchored link is also reported. Long expressions
(over 64 tokens) keep the existing check. Compare uses the saved edit as
evidence and does not apply this filter.

### STR002: numbers stored as text (off by default, experimental)

Typed text that reads as a number (`"1,250"`, `"300"`) in a column that is
mostly numbers. `SUM` and most formulas skip text, so the amount is left out.
Text with a leading zero (`"00123"`) is an identifier and isn't reported;
neither is text set apart from the numbers by an empty cell, such as a year
typed as a column heading (`"2001"`) or a footnote marker under a table
(`"(4)"`): a `SUM` of the numbers wouldn't cover it.

**Why it's off.** Headings are typed as text on purpose, and many read as
numbers: the year above a forecast column or beneath a `TOTAL` label, a
period in a row of column headings, an account code in a sheet's header
block, a footnote marker beside a heading. When such a heading sits right
against the numbers, with no empty cell between, STR002 can't yet tell it
from an amount left out of the column. Such headings are common, so it
reported more headings than amounts. The rule still finds real text amounts
inside a block of numbers, so it stays available:

```sh
attestory lint Model.xlsx --select ALL            # every rule, STR002 included
attestory lint Model.xlsx --select ERR,STR001,STR002
```

or `select = ["ALL"]` in [settings](#settings). It goes back on by default
once it tells headings from amounts: when at least 95% of its findings are
worth a look on a large, independently reviewed sample of real workbooks of
many kinds, and it still finds text amounts inside tables. `attestory
compare`'s own check for a number an edit replaced with text is a separate
check and stays on.

### STR003: a total that leaves out the numbers right above it (off by default, experimental)

A column total `=SUM(Xa:Xb)` whose range stops one or two rows before the
total, while those rows hold typed numbers, or formulas built like the last
row the total adds up (`=B10*C10` under `=B9*C9`). Excel doesn't extend a total's range
to a row inserted (or filled in) right above the total: it's outside the
range, so the amount is left out and the total shows no error.

    B11: =SUM(B2:B9)     B10 holds 480     flagged: B10 is left out
    B11: =SUM(B2:B10)                      not flagged
    B11: =SUM(B2:B9)     B10 is empty      not flagged
    D11: =SUM(D2:D9)     D10 =B10*C10, D9 =B9*C9    flagged: the same kind of row

Not reported: a total whose neighbour on the left or right has the same
formula (a whole row of totals stopping at the same row is the layout, such
as a memo line kept out of every total), other formulas between (a subtotal,
or a line of another kind, which the total leaves out as written), cells between
that another formula adds up (a separate subtotal), gaps of three rows or more (a separate block),
and ranges of fewer than three rows. Worth a look, never a failure; only
information when the cells left out hold 0. Off by default while it's
measured on more workbooks.

### STR004: the same number typed into many formulas (off by default, experimental)

A number typed into formulas built three or more different ways on one
sheet, such as a tax rate written into a tax line, a margin and a forecast:
`=B2*0.0725`, `=ROUND(B5*0.0725,0)`, `=0.0725*B7+B6`. If it's an
assumption, changing it means finding every copy, and a copy that's missed
keeps the old value without an error. One finding per sheet and number,
listing every formula; an advisory.

Not counted: one formula copied down or across (that's one way of building
it), numbers in formulas that read no cell, ordinary numbers and counts (0
to 10, 12, 100, a half), units and calendar numbers (days in a year or a
month, hours, minutes, quarters, thousands, basis points), years, numbers
that are a position rather than a quantity (a lookup's column, `ROUND`'s
digits, `DATE`'s parts), and day or month numbers in formulas using `MONTH`,
`DAY` and the like.

**Limitations.** A workbook often has constants specific to its trade that
no list can know: hours in a peak period, trading days in a year, a degree-day
base. STR004 reports those too, which is why its message says the number may
be a fixed constant and why it's off by default. ERR003, which reports every
typed number next to a cell reference, stays off by default; STR004 is the
narrower check.

### PERF001: volatile functions (off by default)

`INDIRECT`, `OFFSET`, `NOW`, `TODAY`, `RAND` and `RANDBETWEEN` recalculate
on every change. `INDIRECT` and `OFFSET` also hide which cells a formula uses
from Excel's precedent tracing and from reviewers; `NOW`, `TODAY` and `RAND`
make the saved results depend on when the file was opened. One finding per
sheet and function; advisories.

### PERF002: whole columns in array calculations (off by default)

`SUMPRODUCT` and array formulas that calculate over whole columns or rows,
such as `=SUMPRODUCT((A:A="North")*C:C)` or `{=SUM(IF(MONTH(A:A)=1,C:C))}`:
Excel works through every row, over a million, each time it recalculates.
A whole column given as an argument to a function that handles it cheaply
isn't reported: lookups and conditional sums (`VLOOKUP`, `MATCH`, `SUMIFS`,
...) stop at the last used row, `INDEX(C:C, n)` returns one cell, and `ROW`
and `COLUMN` only use positions. One finding per sheet.

### REF001: a sheet name typed as text in INDIRECT

`INDIRECT` reading a sheet of this workbook whose name is typed as text, such
as `=INDIRECT("Data!A"&ROW())` or `=INDIRECT("'Q1 Plan'!B2")`. Renaming a
sheet updates ordinary references but not text, so the formula shows `#REF!`
with no warning. One finding per sheet. A name that comes from a cell
(`=INDIRECT(A1&"!B2")`), another workbook's sheet and a sheet that doesn't
exist (already `#REF!`, see ERR006) aren't reported.

### CALC001: formulas without saved results

Formulas saved without a result, one finding per sheet. Files written by
scripts and AI tools (openpyxl, for example) often have them: Excel calculates
the formulas when it opens the file, but previews, other apps and code that
read the file see the cells as empty. Opening the file in Excel or
LibreOffice and saving it stores the results. A formula whose result is empty
text (`=IF(A1="","",...)`) has a saved result and isn't reported.

Lint never launches a spreadsheet application. Rules that depend on a
formula’s result cannot check it when that result is missing. For a single
workbook, recalculate and save a copy before linting it again. If you have
both versions, [compare with Calc](INTEGRATIONS.md#unattended-recalculation)
to check the edit using temporary copies.

CALC001 findings are
advisories that never fail a workbook, at any `--fail-on` level, and the
report's coverage counts them (`formulas_without_saved_result` in the
[JSON](JSON.md#coverage)).

### COMP001: functions older Excel doesn't have (off by default)

Functions that Excel 2019 and earlier don't have, where they show `#NAME?`:
`XLOOKUP`, `FILTER`, `UNIQUE`, `LET` and the other functions added in Excel
2021; `LAMBDA`, `TEXTSPLIT`, `VSTACK` and the others added in Excel 2024; and
`GROUPBY`, `PIVOTBY` and the `REGEX` functions, only in Microsoft 365. Each
finding says which version the workbook needs. One finding per sheet. Turn it
on when the workbook goes to people who may have an older Excel.

## In edit checks

`attestory compare`, the desktop app and the browser checker (with two files)
run ERR001 and ERR005 as part of the edit check, on the same report: the
other rules repeat checks the edit check already makes (new errors, subtotals
counted twice, formulas that break their neighbours' pattern, numbers an edit
replaced with text) or, like STR002, are off by default. A
problem the edit introduced counts like any other finding, so a new ERR001
or ERR005 fails the check. One the original already had is listed as
information ("The original workbook already had this.") and never fails it.
Moved rows and renamed sheets are taken into account when comparing.

"Already had" means the same rule in the same cells, no more severe, and
showing nothing new. So the edit's finding still fails the check when it:

- went from a warning to an error (an ERR005 lookup whose only out-of-order
  key was its heading, and whose keys are now out of order themselves);
- shows a pair of keys out of order (ERR005) or an offset (ERR001: further
  apart, or the other way) the original didn't have;
- covers a copy of the formula the original didn't have.

A finding that got milder, such as fewer keys out of order, is still the
original's. When a cell has two findings of one rule (a formula looking up
two tables, or with ranges out of line two ways), each is compared with the
original's for the same table or offset. The finding's wording is never
compared.

## What lint doesn't do

- It doesn't fix the workbook. Each finding says what to change; none of
  these fixes is safe to apply blindly (an exact match breaks a bracket
  lookup; converting text to numbers changes totals).
- It doesn't check that formulas are financially right, only the patterns
  above. Compare versions with `attestory compare` to see what an edit changed.
