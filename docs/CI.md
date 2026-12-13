# CI split

## Workbook regressions

The regular CI workflow runs `workbook-regressions` on pull requests into
`main` and pushes to `main`. Both checks run in strict mode on Ubuntu with
Python 3.12 and Node 22.

* The [lint benchmark](BENCHMARK.md) fails on misses, false alarms,
  off-target findings, incomplete checks or engine errors in either engine.
* The [consistency suite](../scripts/consistency/README.md) fails on
  unexplained differences or adapter errors. Expected differences such
  as Desktop listing resolved findings remain visible in the dashboard.
  This exercises the desktop review modules in Chromium.

Download the `workbook-regressions` artifact within 14 days of a run.
Extract the whole archive and open `consistency-report/index.html` or
`lint/SCORECARD.md`. The workflow uploads available results even on failure.

## Desktop validation

Pull requests run a small set of validation jobs selected from the changed
files. The Desktop app workflow always leaves a `Desktop validation summary`
check, so docs-only changes and core-only changes still resolve the required
status.

| Change | Selected jobs |
|---|---|
| `web/attestory-core.mjs`, Python engine or parity tests | Python/JavaScript parity and desktop core sync |
| `desktop/**` source or watcher | Rust tests on Windows and macOS |
| Packaging configuration or release scripts | Windows portable EXE and universal Mac DMG matrix, with Rust tests |
| Documentation or assets only | Selection summary only; regular CI still checks the repository |

Manual runs may select the full package matrix with `full_build=true`.
Desktop release tags also call the full matrix. Ordinary pushes and pull
requests do not repeat release packaging.

Cargo caches cover the registry, Git cache and platform targets. Cache keys
include runner OS, Rust target, toolchain and both Cargo lockfiles/manifests.
Cold runs compile dependencies without a restored cache; warm runs reuse a
lock-aware cache. The workflow's job summary reports which validation category
selected, and GitHub Actions exposes elapsed job time and runner usage in the
run summary.

## CLI recalculation tests

The regular [CI workflow](../.github/workflows/ci.yml) installs LibreOffice
Calc on Ubuntu. The [recalculation tests](../tests/test_recalculate.py)
exercise the actual CLI with both missing and stale formula results.
The live cases skip when `soffice` is absent. To check the integration
locally, run `soffice --version` and `python -m pytest -rs tests/test_recalculate.py`.

The regression workbook contains `=ROUND(10/A1,0)`. Changing A1 from 1
to 0 should expose `#DIV/0!` and exit 1 even when the saved result still
looks numeric. Changing A1 to 2 should return 5 and exit 0. The tests also
verify the input files stay byte-for-byte unchanged.

For a pipeline that checks your own trusted workbooks, see
[unattended recalculation](INTEGRATIONS.md#unattended-recalculation) and
[exit codes](JSON.md#exit-codes).
