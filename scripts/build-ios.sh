#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
: "${THEOS:=$HOME/theos}"
export THEOS
test -f "$THEOS/makefiles/common.mk" || { echo "Set THEOS, or run scripts/bootstrap-theos.sh"; exit 1; }
test -d "$THEOS/sdks/iPhoneOS10.3.sdk" || { echo "iPhoneOS10.3.sdk required"; exit 1; }
make clean
make -j2
mkdir -p dist
# Pick the final executable (not an intermediate object).
candidate=""
while IFS= read -r -d '' path; do
    if python3 scripts/verify-macho.py "$path"; then
        candidate="$path"
        break
    fi
done < <(find .theos -type f -name opencode-legacy -print0)
test -n "$candidate" || { echo "No verified signed ARMv7 executable found"; exit 1; }
install -m 755 "$candidate" dist/opencode-legacy
python3 scripts/verify-macho.py dist/opencode-legacy
stage=$(mktemp -d)
chmod 755 "$stage"
trap 'rm -rf "$stage"' EXIT
install -d "$stage/DEBIAN" "$stage/usr/bin"
install -m 644 control "$stage/DEBIAN/control"
install -m 755 dist/opencode-legacy "$stage/usr/bin/opencode-legacy"
# gzip for old rootful Cydia dpkg, rather than zstd.
dpkg-deb --root-owner-group -Zgzip --build "$stage" dist/opencode-legacy_0.3.0_iphoneos-arm.deb
cp scripts/install.sh dist/install.sh
(
  cd dist
  sha256sum opencode-legacy opencode-legacy_0.3.0_iphoneos-arm.deb install.sh > SHA256SUMS
)
dpkg-deb --info dist/opencode-legacy_0.3.0_iphoneos-arm.deb
