# Desktop preview releases

Desktop preview releases are separate from Python package releases. Maintainers
publish a tested desktop commit by pushing an annotated or lightweight tag:

```sh
git tag desktop-v0.1.0
git push origin desktop-v0.1.0
```

The tag must match `desktop/src-tauri/tauri.conf.json`'s `version`. The
`Desktop release` workflow builds Windows x64, a universal macOS DMG, and
Linux x64/ARM64 AppImages. It also collects the Windows MSI and NSIS installer,
the Linux DEBs, and a SHA-256 checksum for every file.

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

The Windows portable executable, MSI and setup installer use:

- `attestory-windows-x64.exe`
- `attestory-windows-x64.msi`
- `attestory-windows-x64-setup.exe`

The Mac and Linux names are:

- `Attestory-macos-universal.dmg`
- `attestory-linux-x64.AppImage`
- `attestory-linux-arm64.AppImage`
- `attestory-linux-x64.deb`
- `attestory-linux-arm64.deb`

Keep asset names unchanged across releases. A future Python-only release must
continue to publish under a `v*` tag and must not rename or delete desktop
assets. README download links should point to a live desktop release asset,
not to a Python `v*` release.
