# Rule ideas

Lint rules waiting to be built (two are done and kept here for reference). Each catches a mistake that Excel shows no
error for, and none repeats an [existing rule](LINT.md). To build one, follow
[Writing a lint rule](WRITING_A_RULE.md) and say on its issue that you're on
it. The codes are suggestions; the next free code is taken when a rule is
merged.

Difficulty:

- **Good first issue**: reads one formula's text or tokens; no new parsing.
- **Medium**: looks at neighbouring cells or saved values, with look-alikes
  to leave alone.
- **Hard**: needs judgement to stay quiet on sound models; try it on many
  workbooks before it's on by default.

| # | Idea | Suggested code | Difficulty |
|---|---|---|---|
| 1 | [A chained comparison](#1-a-chained-comparison) | ERR010 | Good first issue |
| 2 | [IF with the same result both ways](#2-if-with-the-same-result-both-ways) | STR005 | Good first issue |
| 3 | [A date typed as text in a formula](#3-a-date-typed-as-text-in-a-formula) | built: ERR009 | — |
| 4 | [COUNT over a range with no numbers](#4-count-over-a-range-with-no-numbers) | ERR011 | Good first issue |
| 5 | [A typed criterion that matches nothing](#5-a-typed-criterion-that-matches-nothing) | ERR012 | Medium |
| 6 | [A total that stops short of the numbers above it](#6-a-total-that-stops-short-of-the-numbers-above-it) | built: STR003 | — |
| 7 | [A lookup table that slides when copied](#7-a-lookup-table-that-slides-when-copied) | ERR013 | Medium |
| 8 | [A typed number in a row of formulas](#8-a-typed-number-in-a-row-of-formulas) | STR006 | Medium |
| 9 | [A rate typed as a whole number](#9-a-rate-typed-as-a-whole-number) | ERR014 | Hard |
| 10 | [Dates stored as text](#10-dates-stored-as-text) | STR007 | Hard |
| 11 | [The same assumption typed with two values](#11-the-same-assumption-typed-with-two-values) | ERR015 | Hard |

## 1. A chained comparison

**Tried:** precise but rare; a good first issue rather than a rule with reach.

**The mistake.** Excel doesn't read `0<B2<10` as "between 0 and 10". It
works out `0<B2` first, giving TRUE or FALSE, then compares that with 10.
Excel ranks TRUE and FALSE above every number, so `TRUE<10` and `FALSE<10`
are both FALSE: the condition is never true, whatever B2 holds.

```
=IF(0<B2<10, "In range", "Check")        flagged: always "Check"
=IF(A2=B2=C2, "Same", "Different")       flagged: compares TRUE/FALSE with C2
=IF(AND(B2>0, B2<10), "In range", "Check")   fine
=(B2>0)*(B2<10)                          fine: parentheses make the intent explicit
```

**How.** In the tokens, two comparison operators (`= <> < > <= >=`) at the
same parenthesis depth with only one operand or expression between them.
Certain, so `BLOCKING`, on by default.

**Message idea.** "Cell D2 on the Model sheet compares 0<B2 (TRUE or FALSE)
with 10 (=IF(0<B2<10, ...)). Excel ranks TRUE and FALSE above every number,
so the condition is never true. Use AND(0<B2, B2<10) for a range."

## 2. IF with the same result both ways

**Tried:** most `IF`s with two equal results turn out to be deliberate: a
branch switched off by hand while a model is reworked (`=IF(B2>0,0,0)`). A
rule needs a way to tell those from a copy left unchanged, such as reporting
only results that are formulas reading cells, not typed values.

**The mistake.** An `IF` whose two results are the same formula: usually one
branch was copied and never changed, so the condition does nothing.

```
=IF(B2>0, C2*D2, C2*D2)                  flagged
=IF($B$1="Actual", C2, C2)               flagged
=IF(B2>0, C2*D2, C2*E2)                  fine
=IF(B2>0, C2, 0)                         fine
```

**How.** `parsed.calls()` gives `IF`'s arguments as text (add `IF` to
`_CALLED`); compare the second and third after `normalize_formula`-style
spacing and case clean-up. Leave out `IF` with fewer than three arguments.
`REVIEW`, on by default.

## 3. A date typed as text in a formula

**Built** as [ERR009](LINT.md#err009-a-date-typed-as-text-in-a-formula).

**The mistake.** Excel turns text such as `"01/02/2026"` into a date using
the computer's regional settings: 2 January in the United States, 1 February
in most other countries. The same workbook gives different results depending
on who opens it.

```
=B2-"01/02/2026"                         flagged: 2 Jan or 1 Feb
=SUMIFS(C:C, A:A, ">=03/04/2026")        flagged: inside a criterion too
=B2-"2026-02-01"                         fine: ISO dates aren't ambiguous
=B2-DATE(2026, 2, 1)                     fine
=B2-"13/02/2026"                         fine for this rule: only one reading
```

**How.** Text tokens (and criteria arguments of the `*IF(S)` functions,
after a leading comparison operator) matching `d/m/y` or `d-m-y` where both
the first two parts are 12 or less. `REVIEW`, on by default. ERR003 looks
only at numbers, so it never sees these.

## 4. COUNT over a range with no numbers

**The mistake.** `COUNT` counts numbers only. On a column of names or IDs it
returns 0 with no error; `COUNTA` was meant.

```
=COUNT(A2:A200)        flagged when A2:A200 holds text and no numbers
=COUNT(C2:C200)        fine: C holds amounts
=COUNT(E2:E200)        fine: empty so far, nothing to say yet
=COUNTA(A2:A200)       fine
```

**How.** For each `COUNT` call with a plain range (`_area()`), read the
range's cells from the snapshot: flag when at least a few hold text and none
hold a number or a formula with a number result. Text that reads as a number
is STR002's job; leave it out. `REVIEW`, on by default.

## 5. A typed criterion that matches nothing

**The mistake.** A conditional sum whose typed criterion doesn't match any
cell in its criteria range returns 0, with no error. The usual cause is a
typo or a stray space: `"North "` never matches `North`.

```
=SUMIFS(C2:C100, A2:A100, "Nrth")        flagged: A holds North, South...
=SUMIFS(C2:C100, A2:A100, "North ")      flagged: trailing space
=SUMIFS(C2:C100, A2:A100, "West")        fine: no West rows is a real 0
=SUMIFS(C2:C100, A2:A100, ">100")        fine: an operator
=SUMIFS(C2:C100, A2:A100, "N*")          fine: a wildcard
```

**How.** For `SUMIF(S)`, `COUNTIF(S)`, `AVERAGEIF(S)`, `MAXIFS`, `MINIFS`:
a typed text criterion with no operator or wildcard (`* ? ~`) that matches no
cell of its range (case-insensitive), but matches one after trimming spaces
or is one typo away (one letter added, removed, changed or swapped). A
criterion that's merely absent isn't reported: a region with no sales yet is
a real 0. `REVIEW`, on by default.

## 6. A total that stops short of the numbers above it

**Built as STR003** (experimental): see [Lint rules](LINT.md).

**The mistake.** A line is added at the bottom of a list, but the total right
below still adds up to the old last line.

```
B2:B9  numbers, B10: =SUM(B2:B8)         flagged: B9 isn't counted
B2:B9  numbers, B10: =SUM(B2:B9)         fine
B2:B8  numbers, B9 "Memo:" label, B10: =SUM(B2:B8)   fine: a gap or label in between
F5:M5  numbers, N5: =SUM(F5:L5)          flagged: the same across a row
```

**How.** For a formula that is only `SUM(range)` (`subtotals.py` already
recognises these), directly below (or right of) a run of numbers: flag when
the range ends inside the run, one or more numbers before the formula, and
starts at or after the run's start. `attestory compare` reports this when an
edit inserts the line (`total_misses_inserted`); this rule finds it in a
workbook on its own. `REVIEW` at first; `BLOCKING` once tried on enough
workbooks.

## 7. A lookup table that slides when copied

**The mistake.** A lookup copied down a column without `$` on its table: each
row's table starts one row lower, so the lower rows can't see the top of the
table. Exact lookups return `#N/A` for those keys (often hidden by
`IFERROR`); approximate ones return the wrong row.

```
C2: =VLOOKUP(A2, F2:G20, 2, FALSE)
C3: =VLOOKUP(A3, F3:G21, 2, FALSE)       flagged: the table moved with the formula
C3: =VLOOKUP(A3, $F$2:$G$20, 2, FALSE)   fine
C3: =VLOOKUP(A3, F:G, 2, FALSE)          fine: whole columns don't move
```

**How.** For `VLOOKUP`, `HLOOKUP`, `MATCH`, `XLOOKUP` and `LOOKUP`: the
table argument is a range of several rows with a relative row (no `$` before
the row number), in a formula that shares its relative form
(`relative_form` in `core/align.py`) with the cell above or below. For
`HLOOKUP`, the same across columns. `BLOCKING` when the saved results show
`#N/A` or an `IFERROR` fallback in the lower rows, `REVIEW` otherwise.

## 8. A typed number in a row of formulas

**The mistake.** One cell in a row of formulas holds a typed number, usually
a result pasted over its formula. It no longer updates, and it looks like
its neighbours.

```
B5: 1000   C5: =B5*(1+$B$1)   D5: 1157   E5: =D5*(1+$B$1)    D5 flagged
B5: 1000   C5: =B5*(1+$B$1)   D5: =C5*(1+$B$1)               fine: B5 starts the series
```

**How.** STR001 looks only at formula cells. For each number cell, check its
row and column neighbours with `formula_grid` and `inconsistency` from
`core/audit.py`: flag when formulas on both sides (or two on one side) share
one relative form, and the number sits between them. Leave out the first and
last cell of a series, header rows and columns, and rows where most cells are
typed. `REVIEW`, on by default. `attestory compare` already fails an edit
that replaces a formula with its value; this finds the ones already in a
workbook.

## 9. A rate typed as a whole number

**The mistake.** A growth or tax rate typed as `5` instead of `5%` (0.05)
and used as a rate: `=B4*(1+$B$1)` then multiplies by 6, not 1.05.

```
B1: 5      C4: =B4*(1+$B$1)                 flagged: grows by 500%
B1: 5%     C4: =B4*(1+$B$1)                 fine
B1: 5      C4: =B4*(1+$B$1/100)             fine: divided by 100
B1: 1.5    C4: =B4*(1+$B$1)                 fine: 150% is plausible
```

**How.** Find a reference used as a rate: added to or taken from 1
(`1+X`, `1-X`), or multiplied by a total in a cell labelled with "rate",
"growth", "%", "tax", "margin" or "discount". Flag when the referenced cell
is a typed whole number from 2 to 100. Hard because rates above 100% are real
(inflation in some economies, multiples), and the cell's number format (`%`)
isn't read today. `REVIEW`, off by default until it's been tried on many
workbooks.

## 10. Dates stored as text

**The mistake.** A column of dates where some entries are text that looks
like a date (`"03/15/2026"`, `"15.03.2026"`), often from a CSV import or a
copy-paste. Date filters, `SUMIFS` by date and `MONTH()` skip or reject them,
so amounts drop out of monthly totals without an error.

```
A2:A50 dates, A17 "03/15/2026" (text)   flagged
A2:A50 text such as "Q1 2026"           fine: not dates
A2:A50 IDs such as "2026-001"            fine
```

**How.** Like STR002, which handles numbers stored as text: in a column
whose cells are mostly dates (the snapshot already gives them
`value_type == "date"`), flag text that parses as a date. Hard because text
dates come in many regional orders and spellings (`15 Mar 2026`, `2026.03.15`,
`15-mars-2026`), and a parser loose enough to catch them also catches IDs and
codes. `REVIEW`, on by default once quiet.

## 11. The same assumption typed with two values

**The mistake.** A rate typed into many formulas on a sheet, and a close but
different value typed into one or two others: `0.0725` in twenty formulas
and `0.073` in one. One copy was rounded or mistyped, and the formulas
disagree without an error.

```
0.0725 in 20 formulas, 0.073 in 1       flagged
0.0725 in 20 formulas only              fine (STR004's case)
12.50, 12.55 and 12.60 as prices per row  fine: different values on purpose
```

**How.** Per sheet, the numbers typed into formulas (as STR004 reads them),
then pairs where one value is in many formulas and a value within about 2% is
in one or two. **Tried:** most such pairs are deliberate (a price per row, a
fraction per month, a factor per supplier). A rule needs a stronger sign that
the two are the same quantity, such as the rare value being the common one
rounded, or both sitting in copies of the same formula. `REVIEW`, off by
default until it's quiet.
