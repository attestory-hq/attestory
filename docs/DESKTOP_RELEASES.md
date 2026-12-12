# Desktop preview releases

Desktop preview releases are separate from Python package releases. Maintainers
publish a tested desktop commit by pushing an annotated or lightweight tag:

```sh
git tag desktop-v0.1.0
git push origin desktop-v0.1.0
```

The tag must match `desktop/src-tauri/tauri.conf.json`'s `version`. The
`Desktop release` workflow publishes only the Windows x64 portable executable
and a universal macOS DMG. It writes a SHA-256 checksum for each file and a
combined `SHA256SUMS.txt` manifest.

Before publishing, verify:

```sh
gh release view "desktop-v0.1.0"
gh release download "desktop-v0.1.0" --dir desktop-release
(cd desktop-release && sha256sum --check SHA256SUMS.txt)
```

For a public asset, also download it while signed out of GitHub and compare
its checksum with the matching `.sha256` file or `SHA256SUMS.txt`. Public
download URLs are:

```text
https://github.com/attestory-hq/attestory/releases/download/desktop-v0.1.0/<asset>
```

The default preview names are:

- `attestory-windows-x64.exe`
- `Attestory-macos-universal.dmg`

Existing desktop releases keep their older assets and public URLs. This does
not retire or rename assets already attached to past releases. NSIS/MSI
installers and Linux AppImage/DEB packages are not produced by default preview
builds. A managed MSI deployment remains deferred to
[#123](https://github.com/attestory-hq/attestory/issues/123).

Past public asset URLs continue to use the release tag and original filename,
for example:
`https://github.com/attestory-hq/attestory/releases/download/desktop-v0.1.0/attestory-windows-x64.msi`.

Keep asset names unchanged across releases. A future Python-only release must
continue to publish under a `v*` tag and must not rename or delete desktop
assets. README download links should point to a live desktop release asset,
not to a Python `v*` release.

## Launch verification

Before advertising a desktop preview, a maintainer downloads the two release
packages while signed out and records this check:

| OS / architecture | Package | SHA-256 | Clean launch | Excel save / finding |
|---|---|---|---|---|
| Windows x64 | `attestory-windows-x64.exe` | pending | pending | pending |
| macOS Apple silicon / Intel | `Attestory-macos-universal.dmg` | pending | pending | pending |

For each package:

1. Download it and its `.sha256` file, or verify it against `SHA256SUMS.txt`.
2. Install or open it on a clean machine; do not rely only on the build runner.
3. Open the app and add a folder containing `Sales.xlsx`.
4. Save the bundled sample in Excel and confirm the ERR001 North-total finding
   is presented. Record the exact OS build and architecture.

The result stays unsigned-preview work: release assets may trigger OS warnings
until signing is implemented. Record the warning behavior and do not advertise
a package with a failed launch or checksum.
