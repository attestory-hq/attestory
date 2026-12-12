# CI split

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
