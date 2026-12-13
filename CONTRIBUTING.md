# Contributing

Thanks for helping. Attestory is free and open source (Apache-2.0), and
there is no paid version: everything you improve here is what everyone gets.

The easiest first change is a **new lint rule**: pick one from
[Rule ideas](docs/RULE_IDEAS.md) and follow [Writing a lint rule](docs/WRITING_A_RULE.md).
Reports are just as welcome: a
[false alarm](https://github.com/attestory-hq/attestory/issues/new?template=false_alarm.yml)
or a [missed problem](https://github.com/attestory-hq/attestory/issues/new?template=missed_problem.yml)
with one formula is often enough to fix a rule.

## Formula challenges

[Play a round or browse open challenges](https://attestory-hq.github.io/attestory/challenges/).
You can help without writing code. Report a [missed mistake](https://github.com/attestory-hq/attestory/issues/new?template=missed_problem.yml)
or a [false alarm](https://github.com/attestory-hq/attestory/issues/new?template=false_alarm.yml).
Give the cell address, formula, nearby values, expected answer, actual answer
and Attestory verdict. Use invented data. Leave out client names and files.

For a confirmed detection bug, link the issue and follow these steps.

1. Build the smallest failing workbook with openpyxl. Include a correct
   look-alike and verify the test fails before the fix.
2. Add an equivalent rewrite or example to the [metamorphic suite](docs/METAMORPHIC.md)
   when the expected behaviour survives a transformation. Check the rule,
   location and severity in both engines. Explain when this does not apply.
3. Add a labelled benchmark case where applicable. Use [the standalone Sales
   set](docs/BENCHMARK.md#standalone-lint-benchmark) for ERR001 and ERR002
   or the [version-pair benchmark](docs/BENCHMARK.md#version-pair-benchmark)
   for edit checks. Calculate the expected value independently. Keep historical
   case IDs and inputs stable. Add new IDs for new examples.
4. Run the benchmark before and after fixing Python and JavaScript. Include
   the score change, any new false alarms and the test commands in the PR.
   A confirmed new miss is useful even if the score drops.
5. For a public Sales challenge, add an entry in `benchmarks/challenges.json`
   with the issue number, plain-language title, case IDs and the reporter's
   public GitHub login. Add the PR number and author together when available.
   Verify attribution against the issue and PR. List newer reports first.
   GitHub's missed problem and false alarm labels distinguish discoveries.
   The scorecard counts a challenge as solved once both engines pass all its
   cases. It credits discoveries and patches independently.

### Preview the scorecard

```sh
python scripts/build_web.py --out site/index.html
python scripts/benchmark_lint.py --out site/challenges
python scripts/build_challenges.py
python -m http.server 8000 --bind 127.0.0.1 --directory site
```

Open `http://127.0.0.1:8000/challenges/`. Pages regenerates the scorecard
and README badge on deployment. The history in `benchmarks/lint_history.json`
compares the original 38 cases only. For a release, replay the same inputs on
its tagged engines and record the union of both engines' incorrect case IDs
with the exact revision. Keep held-out evaluation separate.

## Set up (about 5 minutes)

You need:

- **Python 3.11 or newer**, for everything.
- **Node 22 or newer**, for the parity tests that run the JavaScript core
  (the browser checker and the desktop app). No npm packages are needed for
  them.
- **Rust** and Tauri's system libraries, only if you work on `desktop/`.

```sh
git clone https://github.com/attestory-hq/attestory.git
cd attestory
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"
pytest -q                            # about a minute
```

If the summary says tests were **skipped**, read why (`pytest -rs`): the
parity tests skip without Node, and one browser test skips without Chrome.
A change to the checks needs the parity tests to run.

The metamorphic tests (`tests/test_metamorphic.py`, [docs/METAMORPHIC.md](docs/METAMORPHIC.md))
generate small workbooks, transform them in ways whose effect is known, and
check that effect in Python and JavaScript. They catch mistakes both cores
share, which parity can't. For a change to a rule, also run more seeds:
`python scripts/metamorphic.py`.

## Where things are

| Folder | What's in it |
|---|---|
| `src/attestory/core/` | The checks, in Python. `lint.py` holds the lint rules, `audit.py` compares two versions, `messages.py` writes every finding's words, `workbook.py` reads `.xlsx` files, `formulas.py` and `align.py` parse formulas and references. |
| `src/attestory/cli/` | The `attestory lint`, `compare` and `demo` commands (Typer). `api.py` beside it is the Python library: `lint_workbook` and `compare_workbooks`. |
| `web/` | `attestory-core.mjs`, the JavaScript port of `core/`, and the browser checker's page. `scripts/build_web.py` builds the page into one HTML file. |
| `desktop/` | The desktop app (Tauri, Rust): it watches workbooks and checks each save with `web/attestory-core.mjs`, copied in by `npm run sync-core`. See [desktop/README](desktop/README.md). |
| `docs/` | User docs: [Lint rules](docs/LINT.md), [compare coverage](docs/EXCEL_AUDIT.md), [JSON output](docs/JSON.md), the [roadmap](docs/ROADMAP.md), and the contributor guides. |
| `tests/` | `pytest` suites; `tests/js/parity_driver.mjs` runs the JavaScript core for them; `tests/fixtures/corpus/cases.yaml` is the labelled corpus of good and bad edits. |
| `skills/` | Guidance for Claude for Excel to write a change list. |

The Python and JavaScript cores must give the same report for the same
workbook, word for word. Any change to a check is made in both.

## Run the tests

| What | Command |
|---|---|
| Everything Python and JavaScript | `pytest` |
| Lint rules | `pytest tests/test_lint.py` |
| JavaScript matches Python (lint) | `pytest tests/test_js_lint_parity.py` |
| JavaScript matches Python (compare, reading, receipts) | `pytest tests/test_js_parity.py tests/test_js_receipt_parity.py` |
| [Standalone lint scorecard](docs/BENCHMARK.md#standalone-lint-benchmark) | `python scripts/benchmark_lint.py --out /tmp/attestory-lint` |
| The labelled corpus of edits | `pytest tests/test_corpus.py` |
| Optional Calc recalculation, including missing and stale results | `pytest -rs tests/test_recalculate.py` (live cases need `soffice` on PATH) |
| JSON output matches docs/JSON.md | `pytest tests/test_json_format.py` |
| Style and imports, as CI runs it | `ruff check .` |
| Desktop app (Rust) | `cd desktop && npm install && npm run sync-core && cd src-tauri && cargo test` |

Try your change by hand too:

```sh
attestory demo                                  # writes sample workbooks to ./attestory-demo
attestory lint attestory-demo/Sales.xlsx --select ALL
python scripts/build_web.py --out site/index.html   # then open site/index.html
```

## Regenerate the logo and checker images

[The desktop SVG](desktop/ui/attestory.svg) contains the shared artwork.
Its group named `mark` supplies the grid and tilted cell for icons. The
wordmark uses fixed outlines so the lettering stays the same on every system.
Keep both parts self-contained for offline use.

After editing the artwork, the Sales.xlsx puzzle or the example report,
run these commands from the repository root with the Python project installed.
The extra tools are only needed to regenerate assets.

```sh
npm install --no-save --package-lock=false sharp@0.33.5 png2icons@2.0.1 playwright-core@1.49.1
npx playwright-core install chromium
node scripts/build_brand.cjs
python scripts/build_web.py --out site/index.html
```

Set `CHROMIUM` to use an existing browser executable. The script embeds the
logo in the checker and both report generators, exports desktop and tray
icons, and captures the local checker and report. Check the README images
at mobile width and review the 1200 × 630 social preview before publishing.

The build publishes [web/social-preview.png](web/social-preview.png) beside
the page and supplies it through absolute Open Graph and Twitter metadata.
Before launch, compare the [checker visual evidence](docs/design/checker-visual-validation.html)
with the approved reference and record maintainer sign-off.

## What makes a good pull request here

- **One change.** A rule, a false alarm fixed, a doc: separate pull requests
  are reviewed faster.
- **A test that fails without it.** For a false alarm, a test whose workbook
  reproduces it; for a rule, a workbook where it fires next to the
  look-alikes it must leave alone. Workbooks are built with openpyxl in the
  test, not committed as `.xlsx` files.
- **Python and JavaScript together**, and the parity tests run (not skipped).
- **Messages that state what's certain and leave intent open.** Say what the
  formula does and what that leads to; don't say the author got it wrong.
  End with what to do. See [the message](docs/WRITING_A_RULE.md#3-the-message).
- **Quiet on sound models.** Say what you tried the change on, and what it
  found. A check that cries wolf gets ignored, so a rule that is often right
  to flag but also common in good models is off by default.
- **No real workbooks.** Don't commit or attach files that belong to
  someone else, even anonymised; build the smallest workbook that shows the
  problem.
- **No check logic change hidden in a refactor.** If findings change, say so
  in the description.
- **Docs and CHANGELOG** updated in the same pull request: a line under
  "Unreleased" saying what a user now sees.

The [pull request template](.github/pull_request_template.md) has the
checklist. CI runs `ruff check .` and `pytest` on Python 3.11 to 3.13.

## Questions

Open an issue, or a draft pull request with what you have and what you're
stuck on.
