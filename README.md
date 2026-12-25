# OpenCode Legacy

Independent experimental native coding agent for jailbroken **iOS 9, ARMv7** (iPad 2 / iPhone 4S). It is not an official OpenCode release or a source-compatible fork of its Bun agent. Two modes: the original OpenAI-compatible API mode (local tools), and private Codex mode over secure SSH to your own modern computer (remote tools).

## Why

Upstream OpenCode's Bun build currently targets x64/ARM64. Linux armhf, Android ARM and macOS Intel binaries cannot execute on iOS 9. This project replaces that runtime with Objective-C/Foundation and POSIX, targeting a 32-bit Mach-O executable. It requires neither Node.js nor remote SSH for local-mode use.

## Current milestone: 0.2.0 experimental

- Interactive CLI, UTF-8, conversation context (in memory), /reset, /help and /quit.
- User-selected model and full HTTPS API URL (OpenAI-compatible /v1/chat/completions).
- Native JSON and HTTPS; no shell curl dependency in the agent.
- File listing, bounded reads, full-file writes with preview, commands with explicit approval.
- Workspace path validation (including realpath symlink checks), output limits, 60-second shell timeout, sanitized terminal output and no inherited API key in tool subprocess.
- HTTPS certificate validation stays enabled; HTTP redirects are refused.
- Shell commands are **not sandboxed**; always review before approving. Never run as root. Use a dedicated project directory and do not approve access to secrets.
- Tool loop requires an API model that implements Chat Completions function calling.
- Optional official Codex device-code authentication and streamed remote turns over SSH. No OpenAI credentials leave the trusted modern machine.
- API mode remains independent; it still requires an API key and compatible Chat Completions model.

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

Actions: [Native ARMv7 iOS 9](../../actions/workflows/build.yml). Push builds host and ARMv7 artifacts; a successful push on main triggers automatic experimental v0.2.0 prerelease publication. A manual run with publish enabled is also available.

## Download and install after a successful published build

Use v0.2.0 for the new Codex bridge (v0.1.1 or later for DEB installation); the experimental v0.1.0 package had a restrictive archive root directory mode. The v0.1.1 package build explicitly sets 0755.

Do not run the following until v0.2.0 exists. The repository/release must be public for direct unauthenticated downloads.

```sh
curl -fL https://github.com/mrallanodreman/opencode-legacy/releases/download/v0.2.0/install.sh -o /tmp/opencode-legacy-install.sh
sh /tmp/opencode-legacy-install.sh
export PATH="$HOME/bin:$PATH"
opencode-legacy --version
```

If the iPad has no curl, modern TLS fails, or this repo is still private, download the released binary, SHA256SUMS and install.sh using another trusted machine and transfer them using an existing trusted channel (USB or SCP). Then, as the mobile user:

```sh
sh ./install.sh ./opencode-legacy ./SHA256SUMS
export PATH="$HOME/bin:$PATH"
```

Alternatively transfer the .deb, validate its SHA256 checksum against SHA256SUMS on a trusted computer, and install as root with `dpkg -i opencode-legacy_0.2.0_iphoneos-arm.deb`. Run the agent as **mobile**, never as root.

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

## Private Codex mode (ChatGPT device code + QR)

This is intended solely for personal, noncommercial use on a computer you own or control. It is not a public authentication proxy, hosted service, shared multi-user gateway, or way to use a subscription as an arbitrary API. The official [Codex App Server documentation](https://developers.openai.com/codex/app-server) describes managed device login. Third-party commercial or hosted integrations must use the authorized [Sign in with ChatGPT](https://developers.openai.com/siwc/) flow where eligible. Check your plan and workspace restrictions.

The iPad remains a native ARMv7 terminal client. It launches its installed OpenSSH client; SSH carries interactive terminal text only. The private server starts official Codex App Server on stdio (no listening web service), initializes JSON-RPC, checks managed auth, starts device-code login if necessary and waits for the matching login completion. The QR encodes the official verification URL, **not the code or a token**: enter the displayed temporary code yourself on the iPhone. Codex stores and refreshes its own session on the modern machine; no OAuth callback, cookie extraction, token copying or Safari on the iPad.

### 1. On SuperServer or another trusted modern Linux/macOS computer

Use a dedicated non-root SSH account with only the project files it needs. Install a current official Codex CLI following [OpenAI's installation guide](https://developers.openai.com/codex/cli), Python 3, and optionally qrencode. On Debian/Ubuntu, `sudo apt install python3 qrencode`. Ensure Codex is on the noninteractive SSH PATH.

```sh
git clone https://github.com/mrallanodreman/opencode-legacy.git
cd opencode-legacy
bash scripts/install-bridge.sh
~/.local/bin/opencode-legacy-bridge --probe
```

The bridge defaults to `~/opencode-legacy-workspace` on the **server**. To run against a different dedicated checkout directly on the server, use `~/.local/bin/opencode-legacy-bridge --workspace /absolute/project/path`. App Server runs in read-only sandbox mode, with explicit interactive confirmation for supported escalation requests; unknown requests are declined. Do not approve unrestricted or out-of-scope commands. Remote mode's approval semantics are Codex's, not the original per-local-tool approval semantics.

The server keeps its managed session inside `~/.opencode-legacy-codex` (mode 0700, separate from existing Codex sessions). Never copy or publish this directory. Server-side `~/.local/bin/opencode-legacy-bridge --logout` or the interactive `/logout` clears the managed session. No API key is required by this mode.

### 2. On the jailbroken iPad

Install OpenSSH from a trusted jailbreak package source. Use a reachable private SSH path (LAN, private VPN gateway, or your trusted SSH host). If the iPad cannot reach the server, establish an authorized network path first; this change does not bypass network restrictions. Before running the client, verify the server's SSH host-key fingerprint against its trusted console and add it to the iPad's known_hosts. The client deliberately refuses unverified host keys. Use ~/.ssh/config for non-default ports, identity files or existing bastion routes.

```sh
# Replace superserver with your verified SSH alias or user@host.
opencode-legacy --codex superserver
# Or set LEGACY_CODEX_SSH to make this the default mode:
export LEGACY_CODEX_SSH=superserver
opencode-legacy
```

If connection fails, check `ssh -v superserver` first. SSH keys stay under your control; this launcher disables agent forwarding and forwarding setup. Do not enable password-less public access, disable SSH host verification, or expose the app-server port.

### 3. On the modern iPhone

Enable device-code login in ChatGPT security settings if your account requires it. Scan the QR (or open **https://auth.openai.com/codex/device** directly), sign in to your own ChatGPT account and enter the displayed code. Verify the login is yours. The terminal waits up to 20 minutes, supports Ctrl+C cancellation, verifies the matching account and selects the default text model from model/list. After a successful authentication, type a task at `legacy>`. Use `/help`, `/reset`, `/quit`, or `/logout`. A later run reuses the private managed session.

QR rendering needs qrencode on the **server** (not on iOS). If unavailable, the URL and code still work. Codex tools edit or inspect **remote** files, not files on the iPad; use the original API mode for local iOS tools (unset LEGACY_CODEX_SSH). Model availability and actual inference depend on account eligibility.

### Bridge tests

```sh
python3 -m unittest discover -s tests -v
```

Mock tests cover matching login IDs, rejection, managed session reuse, verified URL, model selection, turns, deny-by-default approvals, terminal sanitization and newline JSON-RPC transport; `--probe` checks the actual App Server handshake without starting login. Real device authorization and a real iOS 9 device smoke test must still be performed.

## Validation status

The initial build is experimental. GitHub Actions checks compilation on a current macOS host and statically validates the 32-bit iOS executable. Until a real-device launch and provider/tool smoke test succeeds, do not claim iOS compatibility is confirmed. A release is not yet a real-device certification.

## Upstream references

- https://github.com/anomalyco/opencode — original OpenCode (MIT); this implementation is independent, not a copy of its UI or source.
- https://theos.dev/docs/32-bit-deployment — 32-bit tooling constraints.
- https://github.com/theos/sdks — supported SDKs.
