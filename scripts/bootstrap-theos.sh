#!/usr/bin/env bash
set -euo pipefail
: "${THEOS:=$HOME/theos}"
export THEOS
if [[ "$(uname -s)" != Linux || "$(uname -m)" != x86_64 ]]; then
    echo "This bootstrap is for Linux x86_64. Use an existing Theos toolchain on other hosts." >&2
    exit 1
fi
if [[ ! -f "$THEOS/makefiles/common.mk" ]]; then
    git clone --depth 1 --recurse-submodules --shallow-submodules https://github.com/theos/theos.git "$THEOS"
fi
mkdir -p "$THEOS/toolchain" "$THEOS/sdks"
if [[ ! -x "$THEOS/toolchain/linux/iphone/bin/clang" ]]; then
    curl -fL --retry 3 https://github.com/L1ghtmann/llvm-project/releases/latest/download/iOSToolchain-x86_64.tar.xz | tar -xJf - -C "$THEOS/toolchain"
fi
if [[ ! -d "$THEOS/sdks/iPhoneOS10.3.sdk" ]]; then
    # Use the official Theos SDK installer, requesting a specific SDK instead of latest.
    "$THEOS/bin/install-sdk" iPhoneOS10.3
fi
test -d "$THEOS/sdks/iPhoneOS10.3.sdk"
"$THEOS/toolchain/linux/iphone/bin/clang" --version
