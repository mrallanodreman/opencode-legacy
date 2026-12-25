#!/usr/bin/env python3
"""Private SSH client for Codex app-server. No HTTP listener or token relay."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
import unicodedata
from urllib.parse import urlsplit

VERSION = "0.3.0"
JSON_CONSOLE = False
LOGIN_TIMEOUT = 20 * 60
RPC_TIMEOUT = 120
TURN_TIMEOUT = 30 * 60
MAX_FRAME = 8 * 1024 * 1024


class BridgeError(Exception):
    pass


def safe(value):
    """Never allow remote text to inject terminal escapes, bidi or controls."""
    return "".join(
        c if c in "\n\t" or not unicodedata.category(c).startswith("C")
        else "\\u%04x" % ord(c) for c in str(value)
    )


def say(value="", end="\n"):
    if JSON_CONSOLE:
        text = safe(value) + end
        for offset in range(0, len(text), 4096):
            print(json.dumps({"kind": "text", "text": text[offset:offset+4096]}, ensure_ascii=True), flush=True)
    else:
        print(safe(value), end=end, flush=True)


def read_input(prompt, approval=False):
    if not JSON_CONSOLE:
        return input(prompt)
    print(json.dumps({"kind": "prompt", "text": safe(prompt), "approval": approval}), flush=True)
    line = sys.stdin.readline(131073)
    if not line or len(line) > 131072:
        raise EOFError
    value = json.loads(line)
    if not isinstance(value, str):
        raise BridgeError("Malformed input")
    return value


class RPC:
    def __init__(self, executable, env, cwd):
        self.proc = subprocess.Popen(
            [executable, "app-server", "--listen", "stdio://"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=env, cwd=cwd, start_new_session=True,
        )
        self.messages = queue.Queue(maxsize=256)
        self.events = []
        self.items = {}
        self.seq = 0
        self.active_thread = None
        self.active_turn = None
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        try:
            while True:
                line = self.proc.stdout.readline(MAX_FRAME + 1)
                if not line:
                    raise BridgeError("Codex app-server disconnected.")
                if len(line) > MAX_FRAME or not line.endswith(b"\n"):
                    raise BridgeError("Oversized or incomplete app-server frame.")
                msg = json.loads(line)
                if not isinstance(msg, dict):
                    raise BridgeError("Invalid app-server frame.")
                self.messages.put(msg)
        except Exception as exc:
            self.messages.put(exc)

    def send(self, msg):
        try:
            self.proc.stdin.write(json.dumps(msg, ensure_ascii=True).encode() + b"\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise BridgeError("Codex app-server disconnected.") from exc

    def _next(self, deadline):
        try:
            msg = self.messages.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty as exc:
            raise BridgeError("Timeout waiting for Codex.") from exc
        if isinstance(msg, Exception):
            raise BridgeError("App-server stream closed or invalid.") from msg
        return msg

    def _request(self, msg):
        method, p = msg.get("method"), msg.get("params") or {}
        if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
            decision = "decline"
            item = self.items.get(p.get("itemId"), {})
            if (self.active_thread and p.get("threadId") == self.active_thread
                    and (self.active_turn is None or p.get("turnId") == self.active_turn)):
                preview = item.get("changes") if method.endswith("fileChange/requestApproval") else (
                    p.get("networkApprovalContext") or p.get("command") or item.get("command"))
                if preview:
                    summary = json.dumps({"preview": preview, "cwd": p.get("cwd") or item.get("cwd"),
                                          "reason": p.get("reason"), "grantRoot": p.get("grantRoot"),
                                          "additionalPermissions": p.get("additionalPermissions")},
                                         ensure_ascii=False)
                    say("\n[Remote approval request] " + str(method))
                    if len(summary) > 16000:
                        say("Approval preview exceeds limit; refusing incomplete approval.")
                    else:
                        say(summary)
                    if len(summary) <= 16000 and (sys.stdin.isatty() or JSON_CONSOLE):
                        try:
                            ans = read_input("Allow THIS operation on the server? [y/N] ", approval=True).strip().lower()
                        except EOFError:
                            ans = ""
                        if ans in ("y", "yes") and "accept" in (p.get("availableDecisions") or ["accept"]):
                            decision = "accept"
            self.send({"id": msg["id"], "result": {"decision": decision}})
        else:
            # Fail closed rather than accepting permissions, MCP tools, or other requests.
            self.send({"id": msg["id"], "error": {"code": -32601, "message": "Unsupported client request"}})

    def _notification(self, msg):
        m, p = msg.get("method"), msg.get("params") or {}
        if m == "item/started":
            item = p.get("item") or {}
            if item.get("id"):
                self.items[item["id"]] = item
        elif m == "item/completed":
            item = p.get("item") or {}
            self.items.pop(item.get("id"), None)
        if m in ("account/login/completed", "turn/completed"):
            self.events.append(msg)
        if self.active_thread is not None and p.get("threadId") == self.active_thread:
            if m == "item/agentMessage/delta":
                say(p.get("delta", ""), end="")
            elif m == "item/completed" and (p.get("item") or {}).get("type") == "agentMessage":
                say()

    def receive(self, deadline):
        msg = self._next(deadline)
        if "method" in msg:
            if "id" in msg:
                self._request(msg)
            else:
                self._notification(msg)
        return msg

    def call(self, method, params=None, timeout=RPC_TIMEOUT):
        self.seq += 1
        rid = self.seq
        self.send({"id": rid, "method": method, "params": params or {}})
        deadline = time.monotonic() + timeout
        while True:
            msg = self.receive(deadline)
            if "method" not in msg and msg.get("id") == rid:
                if "error" in msg:
                    err = msg.get("error") or {}
                    # Do not dump arbitrary response bodies or credentials.
                    raise BridgeError(f"{method}: {str(err.get('message', 'RPC error'))[:500]}")
                result = msg.get("result")
                if not isinstance(result, dict):
                    raise BridgeError(f"{method}: malformed response")
                return result

    def wait(self, method, predicate, timeout):
        deadline = time.monotonic() + timeout
        while True:
            for index, msg in enumerate(self.events):
                if msg.get("method") == method and predicate(msg.get("params") or {}):
                    return self.events.pop(index)["params"]
            self.receive(deadline)

    def initialize(self):
        self.call("initialize", {"clientInfo": {"name": "opencode_legacy", "title": "OpenCode Legacy", "version": VERSION}})
        self.send({"method": "initialized", "params": {}})

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc.stdout.close()


def verified_url(url):
    if not isinstance(url, str):
        raise BridgeError("Missing verification URL.")
    parsed = urlsplit(url)
    if (parsed.scheme, parsed.netloc, parsed.path, parsed.query, parsed.fragment) != (
            "https", "auth.openai.com", "/codex/device", "", ""):
        raise BridgeError("Unexpected device verification URL; refusing to display.")
    return url


def show_device_code(url, code):
    say("\nCHATGPT DEVICE LOGIN")
    if shutil.which("qrencode"):
        # QR contains the official verification URL only, never any token or user code.
        try:
            result = subprocess.run(["qrencode", "-t", "UTF8", "-m", "4", url],
                                    capture_output=True, text=True, timeout=10, check=True)
            say(result.stdout)
        except (subprocess.SubprocessError, OSError):
            say("QR unavailable; enter the URL below.")
    say(url)
    say("Code: " + code)
    say("Open the URL on your iPhone, sign in and enter the code. Never share it with someone else.")
    say("Waiting for authorization... (Ctrl+C cancels)")


def login(rpc):
    account = rpc.call("account/read", {"refreshToken": False}).get("account") or {}
    if account.get("type") == "chatgpt":
        say("OK ChatGPT account connected (existing managed session).")
        return
    if account:
        raise BridgeError("A different credential type is active. Run opencode-legacy-bridge --logout on the private host before switching.")
    result = rpc.call("account/login/start", {"type": "chatgptDeviceCode"})
    if result.get("type") != "chatgptDeviceCode":
        raise BridgeError("Installed Codex did not return a device-code flow.")
    login_id, code = result.get("loginId"), result.get("userCode")
    if not isinstance(login_id, str) or not login_id or not isinstance(code, str) or not code:
        raise BridgeError("Incomplete device-code response.")
    try:
        show_device_code(verified_url(result.get("verificationUrl")), code)
        done = rpc.wait("account/login/completed", lambda p: p.get("loginId") == login_id, LOGIN_TIMEOUT)
    except (KeyboardInterrupt, BridgeError):
        try:
            rpc.call("account/login/cancel", {"loginId": login_id}, timeout=10)
        except BridgeError:
            pass
        raise
    if done.get("success") is not True:
        raise BridgeError("Authentication did not complete. Enable device-code login in ChatGPT security settings and retry.")
    account = rpc.call("account/read", {"refreshToken": False}).get("account") or {}
    if account.get("type") != "chatgpt":
        raise BridgeError("App-server did not confirm a managed ChatGPT account.")
    say("OK Authentication successful")
    say("OK ChatGPT account connected")


def select_model(rpc):
    models, cursor, seen = [], None, set()
    while True:
        params = {"limit": 100, "includeHidden": False}
        if cursor:
            params["cursor"] = cursor
        page = rpc.call("model/list", params)
        for item in page.get("data", []):
            if isinstance(item, dict) and not item.get("hidden") and "text" in (item.get("inputModalities") or ["text"]):
                if isinstance(item.get("model"), str) and item["model"]:
                    models.append(item)
        cursor = page.get("nextCursor")
        if not cursor or cursor in seen or len(seen) >= 20:
            break
        seen.add(cursor)
    if not models:
        raise BridgeError("No text models returned by Codex.")
    default = next((m for m in models if m.get("isDefault")), models[0])
    say("OK Available models loaded. Selected: " + default["model"])
    return default["model"]


def start_thread(rpc, workspace, model):
    result = rpc.call("thread/start", {"model": model, "cwd": str(workspace),
                                     "approvalPolicy": "on-request", "sandbox": "read-only"})
    thread = (result.get("thread") or {}).get("id")
    if not isinstance(thread, str) or not thread:
        raise BridgeError("No thread ID returned.")
    rpc.active_thread = thread
    return thread


def run_turn(rpc, thread, prompt):
    rpc.active_thread = thread
    rpc.active_turn = None
    try:
        result = rpc.call("turn/start", {"threadId": thread, "input": [{"type": "text", "text": prompt}]})
        turn = (result.get("turn") or {}).get("id")
        if not turn:
            raise BridgeError("No turn ID returned.")
        rpc.active_turn = turn
        completed = rpc.wait("turn/completed", lambda p: (p.get("turn") or {}).get("id") == turn, TURN_TIMEOUT)
        status = completed["turn"].get("status")
        if status != "completed":
            error = completed["turn"].get("error") or {}
            say(f"\nTurn {status}: {error.get('message', '')}")
    except KeyboardInterrupt:
        if rpc.active_turn:
            rpc.call("turn/interrupt", {"threadId": thread, "turnId": rpc.active_turn}, timeout=10)
            rpc.wait("turn/completed", lambda p: (p.get("turn") or {}).get("id") == rpc.active_turn, 30)
            say("\nTurn interrupted.")
        else:
            raise
    finally:
        rpc.active_turn = None
        rpc.items.clear()


def private_dir(path):
    if path.is_symlink():
        raise BridgeError("Refusing symlink for private Codex directory.")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise BridgeError(f"Private directory must be owned by you with mode 0700: {path}")
    return path


def main():
    global JSON_CONSOLE
    parser = argparse.ArgumentParser(description="Local/personal Codex app-server terminal over SSH.")
    parser.add_argument("--workspace", type=Path, default=Path.home() / "opencode-legacy-workspace")
    parser.add_argument("--probe", action="store_true", help="Verify app-server handshake only; no login.")
    parser.add_argument("--logout", action="store_true", help="Log out from the private managed Codex session.")
    parser.add_argument("--json-console", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    JSON_CONSOLE = args.json_console
    if JSON_CONSOLE:
        def terminate(_signal, _frame):
            raise SystemExit(143)
        signal.signal(signal.SIGTERM, terminate)
    if os.geteuid() == 0:
        raise BridgeError("Use a dedicated non-root account on the trusted server.")
    if not args.probe and not JSON_CONSOLE and not sys.stdin.isatty():
        raise BridgeError("Interactive terminal required (ssh -tt).")
    os.umask(0o077)
    workspace = args.workspace.expanduser().resolve()
    if workspace in (Path("/"), Path.home().resolve()):
        raise BridgeError("Choose a specific project directory, not root or home.")
    workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
    home = private_dir(Path.home() / ".opencode-legacy-codex")
    fd = os.open(home / ".bridge.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise BridgeError("Another private bridge session is open.") from exc
        env = os.environ.copy()
        for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_BASE", "OPENAI_AUTH_TOKEN"):
            env.pop(name, None)
        env["CODEX_HOME"] = str(home)
        executable = shutil.which("codex")
        if not executable:
            raise BridgeError("Install a current official Codex CLI on the trusted server.")
        rpc = RPC(executable, env, workspace)
        try:
            rpc.initialize()
            if args.probe:
                say("OK Codex app-server handshake.")
                return
            if args.logout:
                rpc.call("account/logout")
                say("OK Signed out of the private bridge session.")
                return
            say(f"Remote project: {workspace}")
            login(rpc)
            model = select_model(rpc)
            thread = start_thread(rpc, workspace, model)
            say("OK Agent ready. Commands and file operations run on the server, not on the iPad.")
            say("/reset /help /quit /logout")
            while True:
                try:
                    line = read_input("\nlegacy> ").strip()
                except EOFError:
                    break
                if line in ("/quit", "/exit"):
                    break
                if line == "/logout":
                    rpc.call("account/logout")
                    say("OK Signed out.")
                    break
                if line == "/reset":
                    thread = start_thread(rpc, workspace, model)
                elif line == "/help":
                    say("/reset: new remote thread | /quit: disconnect | /logout: disconnect and revoke session locally")
                elif line:
                    if len(line) > 8192:
                        say("Prompt too long (8 Ki characters).")
                    else:
                        run_turn(rpc, thread, line)
        finally:
            rpc.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        say("\nCancelled.")
        sys.exit(130)
    except (BridgeError, OSError, ValueError) as exc:
        say(f"Error: {exc}")
        sys.exit(1)
