# OpenCode Legacy

Independent experimental native coding agent for jailbroken **iOS 9, ARMv7** (iPad 2 / iPhone 4S). It is not an official OpenCode release or a source-compatible fork of its Bun agent. Inference runs remotely through an OpenAI-compatible Chat Completions endpoint; the terminal, file handling and approved commands run locally on the device.

## Why

Upstream OpenCode's Bun build currently targets x64/ARM64. Linux armhf, Android ARM and macOS Intel binaries cannot execute on iOS 9. This project replaces that runtime with Objective-C/Foundation and POSIX, targeting a 32-bit Mach-O executable. It requires neither Node.js nor remote SSH for local-mode use.

## Current milestone: 0.1.1 experimental

- Interactive CLI, UTF-8, conversation context (in memory), /reset, /help and /quit.
- User-selected model and full HTTPS API URL (OpenAI-compatible /v1/chat/completions).
- Native JSON and HTTPS; no shell curl dependency in the agent.
- File listing, bounded reads, full-file writes with preview, commands with explicit approval.
- Workspace path validation (including realpath symlink checks), output limits, 60-second shell timeout, sanitized terminal output and no inherited API key in tool subprocess.
- HTTPS certificate validation stays enabled; HTTP redirects are refused.
- Shell commands are **not sandboxed**; always review before approving. Never run as root. Use a dedicated project directory and do not approve access to secrets.
- Tool loop requires an API model that implements Chat Completions function calling.
- No official OpenCode plugin/MCP/LSP compatibility, streaming UI, persistent session database or authentication through subscriptions yet.

## Build (Linux x86_64)

Use a trusted machine; the bootstrap downloads the Theos-supported cross toolchain and iOS 10.3 SDK (with iOS 9.0 minimum deployment target; 9.3 SDK has missing library stubs). Dependencies on Debian/Ubuntu:

```bash
sudo apt install build-essential fakeroot rsync curl perl zip git libxml2 libtinfo6 xz-utils dpkg-dev file python3
export THEOS="$HOME/theos"
bash scripts/bootstrap-theos.sh
bash scripts/build-ios.sh
```

The build targets iOS 9.0, validates the Mach-O header, ARMv7 CPU subtype, minimum iOS version and embedded signature, then creates a gzip-compressed Cydia-compatible DEB and SHA256SUMS. A signature load command is not a guarantee that every jailbreak accepts the executable. A physical iPad test is mandatory.

Native host compilation/self-test on macOS:

```bash
mkdir -p build/test-project
clang -fobjc-arc -fblocks -O2 src/main.m -framework Foundation -o build/opencode-legacy
cd build/test-project
../opencode-legacy --self-test
```

Actions: [Native ARMv7 iOS 9](../../actions/workflows/build.yml). Push builds host and ARMv7 artifacts; a successful push on main triggers automatic experimental v0.1.1 prerelease publication. A manual run with publish enabled is also available.

## Download and install after a successful published build

Use v0.1.1 or later for DEB installation; the experimental v0.1.0 package had a restrictive archive root directory mode. The v0.1.1 package build explicitly sets 0755.

Do not run the following until v0.1.1 exists. The repository/release must be public for direct unauthenticated downloads.

```sh
curl -fL https://github.com/mrallanodreman/opencode-legacy/releases/download/v0.1.1/install.sh -o /tmp/opencode-legacy-install.sh
sh /tmp/opencode-legacy-install.sh
export PATH="$HOME/bin:$PATH"
opencode-legacy --version
```

If the iPad has no curl, modern TLS fails, or this repo is still private, download the released binary, SHA256SUMS and install.sh using another trusted machine and transfer them using an existing trusted channel (USB or SCP). Then, as the mobile user:

```sh
sh ./install.sh ./opencode-legacy ./SHA256SUMS
export PATH="$HOME/bin:$PATH"
```

Alternatively transfer the .deb, validate its SHA256 checksum against SHA256SUMS on a trusted computer, and install as root with `dpkg -i opencode-legacy_0.1.1_iphoneos-arm.deb`. Run the agent as **mobile**, never as root.

## Usage

```sh
mkdir -p "$HOME/projects/demo"
cd "$HOME/projects/demo"
export LEGACY_MODEL='YOUR_MODEL_ID'
# Optional; use a full HTTPS Chat Completions URL.
# export LEGACY_API_URL='https://your-api.example/v1/chat/completions'
opencode-legacy
```

It prompts for your API key without echoing. Never commit a secret or put it into a shared shell history. If direct provider TLS fails on iOS 9, use a trusted HTTPS gateway with a compatible certificate and verified TLS 1.2, e.g. a dedicated route on your own server; do not disable TLS verification or expose an unauthenticated gateway. API credentials are separate from an ordinary ChatGPT subscription.

Example prompt: `Create a small README in this directory and then list the files.` Review each proposed mutation and confirm only if appropriate.

## Validation status

The initial build is experimental. GitHub Actions checks compilation on a current macOS host and statically validates the 32-bit iOS executable. Until a real-device launch and provider/tool smoke test succeeds, do not claim iOS compatibility is confirmed. A release is not yet a real-device certification.

## Upstream references

- https://github.com/anomalyco/opencode — original OpenCode (MIT); this implementation is independent, not a copy of its UI or source.
- https://theos.dev/docs/32-bit-deployment — 32-bit tooling constraints.
- https://github.com/theos/sdks — supported SDKs.
