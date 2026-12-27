# Attestory benchmarks

## Standalone lint benchmark

[Baseline scorecard](benchmark/LINT.md) · [Labelled formulas](../benchmarks/lint_cases.json)

Run from the checkout with the Python development dependencies and Node 22.

```sh
python scripts/benchmark_lint.py --strict --out /tmp/attestory-lint
```

The CI job `workbook-regressions` runs this strict check and posts the
scorecard in its job summary. The command writes `SCORECARD.md` and
`results.json` with the revision, formulas,
cached values, findings and verdicts. Errors and incomplete checks return a
nonzero status. With `--strict`, any incorrect case also fails the run.

Both engines use default lint rules. Each generated workbook has one target
in Sales!E2. For ERR001 the task is to find North's sale (100). For ERR002
it is to count four sales exactly once (100 + 250 + 300 + 400 = 1,050).
The original 38 labels compare those targets with formula results calculated
independently using HyperFormula 3.5.0. The four `blocks-*` cases split the
same amounts into 100 + 250 = 350 and 300 + 400 = 700. Including both
subtotals gives 2,100, or 1,050 after halving. Starting one row late
gives (2,100 − 100) / 2 = 1,000. The generator writes the results into the workbook,
including 1,050 for each equivalent B6 subtotal. No recalculation software
is needed to replay the cases. Recalculate changed formulas independently
before recording new values.

The three `scaled-*` cases use the active flag (1) as a multiplier.
Removing the 1,050 subtotal leaves 1,050. Removing the final sale
instead leaves 2,100 − 400 = 1,700.

The cases cover grouped MATCH, header adjustments, OFFSET criteria, split
subtotals and exact half weights (#252–256), alongside aligned and incorrect
controls. These examples were used during development. They measure regression
coverage on this set and cannot estimate accuracy on unseen workbooks.

- A hit requires FAIL and the expected blocking rule and finding kind at E2.
  Failing for a different reason counts as off-target.
- Correct counts hits and controls that pass, divided by all cases.
- Recall divides hits by broken cases. Precision divides hits by all FAILs.
- False alarm rate divides failing controls by all controls.
- Undecided counts incomplete checks and errors over all cases. They receive
  no credit. A dash means the denominator is zero.

## Version-pair benchmark

How reliably `compare` fails a workbook edit that breaks something, and
passes one that doesn't. The baseline results are in
[benchmark/SCORECARD.md](benchmark/SCORECARD.md), with the regressions it
misses ([benchmark/MISSED.md](benchmark/MISSED.md)) and what to work on, by
measurement ([benchmark/BACKLOG.md](benchmark/BACKLOG.md)).

The numbers describe this benchmark's cases, on the machine that ran them.
They aren't a claim about workbooks in general.

## Running it

```bash
python scripts/benchmark_versions.py --out docs/benchmark               # the committed baseline
python scripts/benchmark_versions.py --seeds 0:10 --suites synthetic --out /tmp/bench
python scripts/benchmark_versions.py --memory --out /tmp/bench           # also peak memory per case
python scripts/benchmark_versions.py --engine ../main --out /tmp/base    # these cases, another checkout's code
python scripts/compare_benchmarks.py /tmp/base/results.json /tmp/bench/results.json   # exit 1 if worse
```

CI runs the last two on every pull request and fails it when a case got
worse than on the base branch ([required check](CI.md#version-benchmark-required-before-merging)).

It needs LibreOffice (`soffice`) to save formula results (below). Each run
writes `results.json` (every case, every measure and the configuration),
`SCORECARD.md`, `MISSED.md` and `BACKLOG.md`. Recalculated workbooks are
cached by content in the temporary folder (`ATTESTORY_BENCH_CACHE` to move
it), so a second run is much faster. The run records the Attestory version
and commit (and whether the checkout had changes), Python, LibreOffice's
version, the checks used, the seeds and the split rule.

## Cases

Four suites, always reported apart:

| Suite | What | Ground truth |
|---|---|---|
| `synthetic` | Generated planning models (`benchmarks/versions/generate.py`, one per seed), each mutated | By construction |
| `injected` | The labelled corpus's workbooks (`tests/fixtures/corpus/cases.yaml`), each mutated | By construction |
| `fixtures` | The labelled corpus's own pairs, as labelled | The corpus's labels (must-fail, must-pass) |
| `real` | Real version pairs whose label was confirmed independently of Attestory | Given in the input file; private, never in this repository |

A generated model has an Inputs sheet (assumptions), Data (transaction
lines), Rates (a bracket table under a heading), Model (lines growing by an
input through absolute references, SUMIFS by region, subtotals and a total, a
costs block, a bracket lookup, an exact INDEX/MATCH) and Summary (references
to the Model sheet). Every value in it is invented.

**Saved results.** Workbooks written by openpyxl store formulas without
results, and compare can't check a changed formula it can't calculate (it
says INCOMPLETE). So both sides of every mutated pair are opened and saved by
LibreOffice Calc to populate saved results after the same openpyxl round
trip: the mutation is the only difference between them. LibreOffice isn't
Excel: where they calculate differently, a saved result may differ from
Excel's (none of the mutations rely on such a difference). The labelled
corpus's pairs keep the results its YAML gives.

**Splits.** A family is one base workbook: a seed's model, or one corpus
workbook. All of a family's pairs go to the same split, `dev` or `heldout`
(3 families in 10, by a hash of the suite and family), so near-duplicates
never sit on both sides. Develop against `dev`; read `heldout` only to check.
The labelled corpus is all `dev`: it was written while developing the checks.

## Mutations

Each mutation finds its own sites in any workbook, so the same catalogue runs
on generated models, the corpus's workbooks and (privately) real ones. Each
case's random choices come from a seed made of the suite, family and mutation
name: the same command gives the same cases.

Ground truth, per mutation:

- **regression**: the candidate computes something wrong the baseline
  didn't. A mutation that depends on the data (a script moving rows or
  columns, a reference moved to another cell) counts only when, recalculated,
  at least one result it should change did change; the others are left out
  and counted as "no effect".
- **warning**: a latent issue, not a wrong result (an approximate lookup's
  range now including its heading). It should be flagged, not failed.
- **legitimate**: a control, a correct edit. It should pass.
- **unverifiable**: the candidate saves no formula results. The right
  verdict is INCOMPLETE.

The documented behaviour (what docs/EXCEL_AUDIT.md says compare does with
such an edit) is recorded beside the ground truth and never replaces it: a
regression the documentation calls a review finding still counts as missed.

| Mutation | Category | Truth | Documented |
|---|---|---|---|
| `formula_to_constant` | Formula replaced by a constant (its own result) | regression | fail |
| `formula_to_blank` | Formula replaced by a blank | regression | fail |
| `formula_to_text` | Formula replaced by text that reads like it | regression | fail |
| `range_narrowed` | A SUM range ending a row earlier | regression | fail |
| `range_extended_incorrectly` | A SUM range extended over a blank row to an unrelated number | regression | review |
| `sumifs_misaligned` | A SUMIFS sum range shifted a row | regression | fail |
| `lookup_order_changed` | Two rows of an approximate lookup's table swapped | regression | fail |
| `lookup_heading_included` | An approximate lookup's range extended up over its heading | warning | review |
| `warning_escalated` | That, then the keys below the heading out of order, same cell | regression | fail |
| `reference_made_relative` | An absolute input reference turned relative and moved | regression | unknown |
| `subtotal_counted_twice` | A total of subtotals rewritten as a SUM over lines and subtotals | regression | fail |
| `cross_sheet_reference_broken` | A reference to a sheet that doesn't exist | regression | fail |
| `worksheet_deleted` | A sheet other sheets use, deleted | regression | fail |
| `rows_inserted_by_script`, `rows_deleted_by_script` | Rows moved without moving references | regression | fail |
| `sheet_renamed_by_script` | A sheet renamed without updating references | regression | fail |
| `columns_reordered_by_script` | Two columns swapped without moving references | regression | unknown |
| `circular_reference_added` | A SUM range extended to include its own cell | regression | unknown |
| `several_mistakes_in_one_formula` | A SUMIFS shifted a row, plus a typed number | regression | fail |
| `results_not_saved` | A formula changed, saved without results | unverifiable | incomplete |
| `existing_error_kept` | An error already shown; an unrelated input changed | legitimate | pass |
| `input_changed`, `cosmetic` | An input changed; bold, fills, a column width | legitimate | pass |
| `rows_inserted_by_excel`, `blank_row_deleted_by_excel`, `sheet_renamed_by_excel`, `columns_reordered_by_excel` | Structural edits with references (and defined names) moved, as Excel does | legitimate | pass |
| `formula_corrected` | A misaligned SUMIFS fixed | legitimate | pass |
| `model_updated` | A new line inside a summed block, ranges grown as Excel does | legitimate | pass |

## Measures

A case's verdict is compare's outcome. **FAIL** counts as detected and
**PASS** as not detected. **INCOMPLETE** and **CRASH** are never detections:
they're reported apart, and the "of all" measures count them as missed.

| Measure | Numerator | Denominator |
|---|---|---|
| precision | regressions that FAIL | regressions and controls that FAIL |
| recall (decided) | regressions that FAIL | regressions that FAIL or PASS |
| recall (all) | regressions that FAIL | all regressions |
| false positive rate | controls that FAIL | controls that FAIL or PASS |
| false negative rate | regressions that PASS | regressions that FAIL or PASS |
| workbook false PASS rate | regressions that PASS | all regressions |
| workbook false FAIL rate | controls that FAIL | all controls |
| INCOMPLETE rate | cases INCOMPLETE | all cases (also per regressions and controls) |
| crash rate | cases that crash | all cases |
| ERROR precision | errors (blocking findings, less "not checked" ones) covering a cell the edit changed or moved | all such errors, in cases whose edited cells are known |
| ERROR precision with consequences | as above, also counting errors on cells whose formulas read an edited cell | the same |
| warnings on target | warnings on an edited cell or one reading it | all warnings, in cases whose edited cells are known |
| latent issues flagged | warning-truth cases with a finding on target and no FAIL | all warning-truth cases |
| unverifiable INCOMPLETE | cases without saved results that end INCOMPLETE | all such cases |

"On target" is where a finding is, not whether it's right: warnings on
target are a proxy for a reviewer's relevance, which needs labels. The
labelled corpus doesn't say which cells its edits are about, so its findings
aren't in the finding measures. By mutation and by rule (which findings
caught which edits) are in the scorecard. Runtime is compare's time per case
and the time to read both workbooks (Python core, untraced); with
`--memory`, a second traced run per case gives its peak memory, and the
process's peak resident memory is recorded.

## Real pairs (private)

`--real FILE` adds pairs from a JSON-lines file, one per line:

```json
{"id": "...", "family": "...", "baseline": "/path/a.xlsx", "candidate": "/path/b.xlsx",
 "truth": "regression", "category": "...", "affected": ["Sheet!B3"]}
```

Only pairs whose label was confirmed independently of Attestory belong
there; `family` groups versions of one workbook so they share a split. Write
the results outside this repository (`--out` a private folder) and never
commit them: `results.json` lists every case.
