#!/bin/sh
# Run as a non-root user on your private, trusted modern machine.
set -eu
test "$(id -u)" != 0 || { echo "Use a dedicated unprivileged account." >&2; exit 1; }
command -v python3 >/dev/null || { echo "Install Python 3 first." >&2; exit 1; }
command -v codex >/dev/null || { echo "Install the latest official Codex CLI first." >&2; exit 1; }
cd "$(dirname "$0")/.."
mkdir -p "$HOME/.local/bin"
install -m 700 bridge/opencode_legacy_bridge.py "$HOME/.local/bin/opencode-legacy-bridge"
echo "Installed private bridge to ~/.local/bin/opencode-legacy-bridge"
command -v qrencode >/dev/null || echo "Optional: install qrencode for terminal QR (URL/code still work)."
echo "Run ~/.local/bin/opencode-legacy-bridge --probe to check the Codex App Server connection."
