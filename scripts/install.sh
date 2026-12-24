#!/bin/sh
# Install locally, without root unless opting into dpkg manually.
# Download only from an explicit versioned release over verified HTTPS.
set -eu
release=https://github.com/mrallanodreman/opencode-legacy/releases/download/v0.1.1
if [ "$(uname -s)" != Darwin ]; then
    echo "This is a jailbroken iOS ARMv7 installer, not a Linux installer." >&2
    exit 1
fi
case "$(uname -m)" in armv7|armv7s|iPad2,*|iPad3,1|iPad3,2|iPad3,3|iPhone4,1|iPhone5,*|iPod5,1) ;; *) echo "Unsupported architecture: $(uname -m)" >&2; exit 1;; esac
if [ "$(id -u)" = 0 ]; then
    echo "Run as mobile, not root. For system-wide installs use the .deb with dpkg." >&2
    exit 1
fi
tmp=$(mktemp -d "${TMPDIR:-/tmp}/opencode-legacy.XXXXXX")
trap 'rm -rf "$tmp"' EXIT HUP INT TERM
download() {
    if command -v curl >/dev/null 2>&1; then
        curl -fL --proto '=https' --proto-redir '=https' "$release/$1" -o "$tmp/$1"
    elif command -v wget >/dev/null 2>&1; then
        wget -O "$tmp/$1" "$release/$1"
    else
        echo "No curl/wget. Transfer the verified binary via SCP or USB instead." >&2
        exit 1
    fi
}
if [ "$#" -eq 2 ]; then
    # Offline use: provide the executable AND its SHA256SUMS file.
    cp "$1" "$tmp/opencode-legacy"
    cp "$2" "$tmp/SHA256SUMS"
elif [ "$#" -eq 0 ]; then
    download opencode-legacy
    download SHA256SUMS
else
    echo "Usage: $0 [binary SHA256SUMS]" >&2
    exit 1
fi
expected=$(awk '$2=="opencode-legacy" { print $1; exit }' "$tmp/SHA256SUMS")
if command -v sha256sum >/dev/null 2>&1; then
    actual=$(sha256sum "$tmp/opencode-legacy" | awk '{print $1}')
elif command -v shasum >/dev/null 2>&1; then
    actual=$(shasum -a 256 "$tmp/opencode-legacy" | awk '{print $1}')
elif command -v openssl >/dev/null 2>&1; then
    actual=$(openssl dgst -sha256 "$tmp/opencode-legacy" | awk '{print $NF}')
else
    echo "No SHA256 checker; refusing to install unverified bytes." >&2
    exit 1
fi
[ -n "$expected" ] && [ "$expected" = "$actual" ] || { echo "Checksum mismatch"; exit 1; }
# Smoke test on the actual jailbroken device before committing to home/bin.
chmod 755 "$tmp/opencode-legacy"
"$tmp/opencode-legacy" --version
"$tmp/opencode-legacy" --self-test
mkdir -p "$HOME/bin"
cp "$tmp/opencode-legacy" "$HOME/bin/opencode-legacy.new"
chmod 755 "$HOME/bin/opencode-legacy.new"
mv "$HOME/bin/opencode-legacy.new" "$HOME/bin/opencode-legacy"
printf 'Installed to %s/bin/opencode-legacy\n' "$HOME"
printf 'Run: export PATH="$HOME/bin:$PATH"; opencode-legacy\n'
