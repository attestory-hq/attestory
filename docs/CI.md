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

## Version benchmark (required before merging)

The `version-benchmark` job runs the [version-pair benchmark](BENCHMARK.md#version-pair-benchmark)
twice on every pull request into `main` and every push to `main`: once with
the base branch's code and once with the change, on the same cases and the
same LibreOffice. `scripts/compare_benchmarks.py` then fails the job when any
case got worse:

* a regression the base caught now passes (a mistake compare would miss),
* a legitimate edit the base passed now fails (a new false alarm),
* or compare crashes on a case it handled.

Cases that got better, and new cases, are listed in the job summary but don't
fail it. A change to `align.py` or `audit.py` can pass every unit test and
still miss regressions elsewhere, which is why this job is a required check:
in the repository's branch protection for `main`, `version-benchmark` must be
listed under required status checks, with bypassing turned off.

Run it locally before pushing (LibreOffice needed):

```bash
git worktree add ../attestory-base origin/main
python scripts/benchmark_versions.py --engine ../attestory-base --out /tmp/bench-base
python scripts/benchmark_versions.py --out /tmp/bench-head
python scripts/compare_benchmarks.py /tmp/bench-base/results.json /tmp/bench-head/results.json
```

Download the `version-benchmark` artifact within 14 days of a run for both
runs' `results.json`, `SCORECARD.md` and `MISSED.md`.

## Desktop validation

Pull requests run a small set of validation jobs selected from the changed
files. The Desktop app workflow always leaves a `Desktop validation summary`
check, so docs-only changes and core-only changes still resolve the required
status.

| Change | Selected jobs |
|---|---|
| `web/attestory-core.mjs`, Python engine or parity tests | Python/JavaScript parity and desktop core sync |
| `desktop/**` source or watcher | Rust tests on Windows |
| Packaging configuration or release scripts | Windows portable EXE with Rust tests |
| Documentation or assets only | Selection summary only; regular CI still checks the repository |

Run CI — Desktop with `full_build=true` for full Windows validation.
Each [desktop release tag](DESKTOP_RELEASES.md) runs core CI and builds only its chosen desktop platform.
The summary fails if selection fails or a selected job fails, is cancelled
or is unexpectedly skipped. A missing comparison base triggers full desktop
validation. The version benchmark instead fails explicitly if its base
is unavailable. Dispatch CI — Core for a fresh parent comparison.

## macOS compatibility

CI — Core requires Ubuntu and Windows. CI — macOS Compatibility runs at
05:23 UTC daily with Python 3.12 and native Apple silicon Rust tests.
Dispatch it manually to include the universal DMG build. Investigate failures
in that workflow separately from ordinary pull requests. PyPI publication
waits for core CI only; the macOS Python tests run with it but don't block it.

GitHub gives up on a job it can't place on a runner after about 15 minutes
("not acquired"; later jobs see it as `abandoned`). When that happens to a
macOS arm64 job, the same job reruns on an
Intel Mac (`macos-15-intel`). The Mac app is universal, so the Intel build
produces the same DMG. A job that ran and failed is not retried.

Cargo caches cover the registry, Git cache and platform targets. Cache keys
include runner OS and architecture, Rust target, toolchain and both Cargo lockfiles/manifests.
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
