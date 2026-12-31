#!/bin/bash
# Run manually on a signed release candidate. Never submit or modify artifacts.
set -euo pipefail
if [[ $# != 1 || ! -f "$1" || "$1" != *.dmg ]]; then
    echo "Usage: bash verify-macos-release.sh path/to/Attestory.dmg" >&2
    exit 2
fi
image=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
mount=$(mktemp -d)
mounted=false
cleanup() {
    if "$mounted"; then
        hdiutil detach "$mount" || return 1
    fi
    rmdir "$mount"
}
trap cleanup EXIT
hdiutil verify "$image"
xcrun stapler validate "$image"
hdiutil attach -readonly -nobrowse -mountpoint "$mount" "$image"
mounted=true
app="$mount/Attestory.app"
test -d "$app"
test -L "$mount/Applications"
codesign --verify --deep --strict "$app"
spctl --assess --type execute "$app"
