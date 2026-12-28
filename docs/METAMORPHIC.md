# Metamorphic tests

Regression tests check examples someone thought of; the JavaScript parity
tests check that the browser core does what the Python core does. Neither
catches a mistake both make. The metamorphic tests generate small workbooks,
change them in ways whose effect on the findings is known in advance, and
check that effect, in Python and in JavaScript.

Everything is synthetic: generated from seeds, built in memory, never from
real workbooks, and never stored as binary files.

## How it works

`tests/metamorphic/`:

| File | What it holds |
|---|---|
| `model.py` | A workbook as plain data (sheets, cells, saved results, error values, bold cells, properties) and the .xlsx bytes it builds |
| `snippets.py` | Small blocks of cells with a documented lint effect, and variants of each |
| `cases.py` | Layouts: snippets placed in slots on two sheets, generated from a seed |
| `formulas.py` | Rewrites of formula text that keep its meaning, on the formula's tokens |
| `transforms.py` | Rewrites of whole workbooks that keep their meaning, with where each cell goes |
| `properties.py` | The properties: what must hold for any layout |
| `engine.py` | Running lint and compare in Python, and in one Node process through `tests/js/parity_driver.mjs` |
| `runner.py` | Running properties over seeds, and shrinking failures |
| `regressions.py` | Confirmed defects: minimal cases and the issue for each |

**Snippets.** Each snippet is a block of at most 4 columns by 6 rows whose
findings the rule documentation (docs/LINT.md) gives: for each cell, the set
of (rule, kind, severity) it gets. Snippets sit in slots 3 blank columns and
rows apart, so no rule sees one through another (STR001's neighbours stop at
a blank, lookups and sums read only their own block). Variants share a
layout and change one thing: a heading above sorted keys (a warning) and
unsorted keys (an error), a misaligned SUMIFS and an aligned one, a total
that adds its subtotal and one that doesn't, ...

**What is compared.** A report is reduced to its outcome and, for each cell,
the set of (rule, kind, severity) of the findings covering it: `location`
and `locations`, as docs/JSON.md defines them. Wording, grouping and order
are left out on purpose: a transformation may change them; what each cell is
flagged as may not.

**Rules.** The lint rules on by default, less CALC001: generated workbooks
are written by a script and save no formula results, so CALC001 would list
every formula.

## Properties

| Property | Group | Holds when | Applies when |
|---|---|---|---|
| `documented_findings` | specification | every cell is flagged with exactly its snippet's documented findings, whatever else is in the workbook | always |
| `invariant_range_pairing` | lint | Both spellings match the expected ERR001 locations for grouped MATCH, unary plus, zero, header corrections and equivalent OFFSET criteria (#252–254) | every seed includes errors and controls |
| `invariant_function_case` | formula | after `MATCH(` → `match(`/`Match(` | the workbook has a function call |
| `invariant_whitespace` | formula | after spaces after argument commas and around `+ - * / &` | never next to a space already there (an intersection), never in quotes |
| `invariant_wrap_whole` | formula | after `=X` → `=(X)` | always |
| `invariant_wrap_call` | formula | after `F(...)` → `(F(...))` for one call | a call exists |
| `invariant_wrap_range_argument` | formula | after `F(A1:A4,...)` → `F((A1:A4),...)`: a reference in parentheses is the same reference | a range is a whole argument |
| `invariant_pattern_spelling` | lint | Rewriting numeric additions as SUM, anchoring a reference or qualifying its sheet preserves STR001 findings | broken and correct patterns |
| `invariant_subtotal_spelling` | lint | Both spellings match the expected ERR002 locations for split sums, zero additions and equivalent half weights across one or two blocks and cell multipliers after subtraction (#255–256) | every seed includes errors and controls |
| `invariant_swap_terms` | formula | after `=F(...)+G(...)` → `=G(...)+F(...)` (or `*`) | the formula is exactly two calls added or multiplied |
| `invariant_add_sheet` | workbook | after adding a sheet nothing refers to, anywhere in the order | always |
| `invariant_rename_sheet` | workbook | after renaming a sheet and updating its references, as Excel does | no text in a formula names the sheet (INDIRECT text isn't updated) |
| `invariant_reorder_sheets` | workbook | after reordering the sheets | no 3D references (none are generated) |
| `invariant_formatting` | workbook | after bold and fills on some cells | never number formats (they can make a number a date) |
| `invariant_metadata` | workbook | after setting author, title, subject, keywords, description | always |
| `invariant_insert_rows` | workbook | after inserting blank rows between blocks, with references below moved as Excel does (absolute ones too) | no text in a formula names the sheet |
| `add_unrelated_error` | independence | adding a snippet with an error in a free slot changes no other cell's findings (doesn't escalate a warning) | a free slot |
| `add_unrelated_warning` | independence | adding a snippet with a warning changes no other cell's findings (doesn't downgrade an error) | a free slot |
| `remove_unrelated` | independence | removing a snippet leaves the others' findings as they were | 2 snippets or more |
| `compare_identical` | comparison | a workbook compared with itself passes, with no error or warning | always |
| `compare_new_blocking` | comparison | an edit bringing in a mistake compare is documented to fail on (ERR001, ERR005, a subtotal counted twice) fails, with an error at its cell | a free slot |
| `compare_escalation` | comparison | an edit turning a warning into such a mistake (a lookup heading → unsorted keys) fails, with an error at that cell | a free slot |
| `compare_correction` | comparison | an edit correcting a mistake isn't reported as that mistake again at its cells | a free slot |
| `compare_relocated` | comparison | inserting blank rows between blocks is no new mistake | as `invariant_insert_rows` |

For every invariance property, compare (before → after) must also report no
mistake. What compare documents as making the outcome INCOMPLETE rather than
as a mistake (`not_calculated`: a changed formula it can't calculate without
a saved result) doesn't count against it.

`compare_correction` checks that the corrected mistake doesn't come back,
not that the edit passes: other documented checks of the edit still apply
(shrinking a total that counted a subtotal twice is a "range narrowed",
which compare fails by design).

## Running

The bounded set runs with the other tests (`pytest`): 5 seeds per property,
Python and JavaScript, about 40 seconds. `ATTESTORY_METAMORPHIC_SEEDS=20 pytest
tests/test_metamorphic.py` runs more. Without `node` the JavaScript half is
skipped, as for the other JavaScript tests.

Larger runs:

```bash
python scripts/metamorphic.py                          # seeds 0-199, all properties
python scripts/metamorphic.py --seeds 0:2000 --no-js   # Python only, faster
python scripts/metamorphic.py --property invariant_insert_rows --seeds 0:500
python scripts/metamorphic.py --list                   # the properties
```

A seed always generates the same case. Each failing property gets one
example, shrunk: snippets are dropped one at a time while the property still
fails, and the smallest case prints as a `Layout(...)` literal with the
property's own choices. Failures whose every problem is a known defect
(`regressions.py`) are counted apart; the command exits 1 on anything else.
The "Metamorphic stress" workflow runs 500 seeds weekly and on demand.

## Known defects

`tests/metamorphic/regressions.py` lists each confirmed defect: its issue,
the problem lines it produces, and a minimal fixture. A generated failure is
accepted only when every problem it reports matches a known defect of the
same property, so a new defect can't hide behind an old one. Each fixture
must still fail: once a defect is fixed its test fails until the entry is
removed. Keep the fixture as a passing regression test in both engines. Properties are never weakened to make a run pass.

## Adding to it

- **A snippet:** a function in `snippets.py` returning a `Block` with the
  cells and the documented findings (`expect`), and `compare="fail"` when
  compare is documented to fail on it. Keep it within 4 columns by 6 rows.
  Add variants to `ESCALATIONS` or `CORRECTIONS` when they share a layout.
- **A transformation:** a function in `transforms.py` returning the changed
  model and where cells moved, or None when it would change what the
  workbook means. Then `Invariant("name")` in `PROPERTIES`.
- **A property:** a `Property` subclass: `case(seed)`, `jobs(case)`,
  `check(case, results)`. Its statement says what must hold, in terms of the
  documentation, not of what the code does today.

Hypothesis isn't used: every case also runs in JavaScript, in one Node
process per batch, which suits plain seeded generation better than
Hypothesis' one-example-at-a-time model; shrinking by dropping snippets is
enough for cases this small.
