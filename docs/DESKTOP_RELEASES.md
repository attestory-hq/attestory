# Desktop preview releases

Use a separate tag for each platform on the tested commit. The version must
match `desktop/src-tauri/tauri.conf.json`. For example, for version 0.3.0,
choose the relevant pair of commands below. Only push a tag when ready to publish.

```sh
git tag desktop-windows-v0.3.0
git push origin desktop-windows-v0.3.0

git tag desktop-macos-v0.3.0
git push origin desktop-macos-v0.3.0
```

Each tag starts an independent prerelease. Core CI and validation for the
selected desktop platform must pass before publishing its artifact, checksum
and single-file SHA256SUMS.txt. Windows never waits for a Mac runner. Mac
builds target both Apple silicon and Intel; if no Apple silicon runner picks
up the build, it runs on an Intel Mac instead ([CI](CI.md#macos-compatibility)).
Historical combined tags such as `desktop-v0.2.0` remain valid downloads but
do not trigger new releases.

Rerunning a failed release run uses the workflow files from the tag's commit.
To pick up a workflow fix, and only while that platform's release doesn't
exist yet, move the tag to a commit that has the fix:

```sh
git tag -f desktop-macos-v0.3.0 <commit>
git push -f origin desktop-macos-v0.3.0
```

After publication, verify the selected tag in an empty directory.

```sh
gh release download desktop-windows-v0.3.0 --dir desktop-release
(cd desktop-release && sha256sum --check SHA256SUMS.txt)
```

For a public asset, also download it while signed out of GitHub and compare
its checksum with the matching `.sha256` file or `SHA256SUMS.txt`. Public
download URLs are:

```text
https://github.com/attestory-hq/attestory/releases/download/<platform-tag>/<asset>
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

Before advertising a desktop preview, a maintainer downloads the selected release
package while signed out and records this check:

| OS / architecture | Package | SHA-256 | Clean launch | Excel save / finding |
|---|---|---|---|---|
| Windows x64 | `attestory-windows-x64.exe` | pending | pending | pending |
| macOS Apple silicon / Intel | `Attestory-macos-universal.dmg` | pending | pending | pending |

For each package:

1. Download it and its `.sha256` file, or verify it against `SHA256SUMS.txt`.
2. Install or open it on a clean machine; do not rely only on the build runner.
3. Open the app and open `Sales.xlsx` in Excel.
4. Save the bundled sample in Excel and confirm the ERR001 North-total finding
   is presented. Record the exact OS build and architecture.

The result stays unsigned-preview work: release assets may trigger OS warnings
until signing is implemented. Record the warning behavior and do not advertise
a package with a failed launch or checksum.
