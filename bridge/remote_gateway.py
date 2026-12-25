#!/usr/bin/env python3
"""Single-owner HTTPS transport for the existing terminal bridge.

Bind behind a trusted TLS reverse proxy. No OAuth tokens are served, no arbitrary
RPC or shell endpoints. Authentication is separate from ChatGPT device login.
"""
import collections
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BODY = 65536
MAX_FRAME = 256 * 1024
MAX_EVENTS = 512
IDLE = 35 * 60
BRIDGE = Path(__file__).with_name("opencode_legacy_bridge.py")


class Session:
    def __init__(self, command=None):
        self.id = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.events = collections.deque()
        self.seq = 0
        self.pending = None
        self.closed = False
        self.touched = time.monotonic()
        env = os.environ.copy()
        for key in ("OPENCODE_REMOTE_TOKEN_SHA256", "OPENAI_API_KEY", "CODEX_API_KEY"):
            env.pop(key, None)
        self.proc = subprocess.Popen(command or [sys.executable, str(BRIDGE), "--json-console"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, start_new_session=True, env=env)
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        try:
            while True:
                line = self.proc.stdout.readline(MAX_FRAME + 1)
                if not line:
                    break
                if len(line) > MAX_FRAME or not line.endswith(b"\n"):
                    break
                ev = json.loads(line)
                if not isinstance(ev, dict) or ev.get("kind") not in ("text", "prompt") or not isinstance(ev.get("text"), str):
                    break
                with self.lock:
                    if self.closed or len(self.events) >= MAX_EVENTS:
                        break
                    self.seq += 1
                    event = {"id": self.seq, "kind": ev["kind"], "text": ev["text"]}
                    if ev["kind"] == "prompt":
                        self.pending = self.seq
                        event["approval"] = ev.get("approval") is True
                    self.events.append(event)
        except (OSError, ValueError):
            pass
        finally:
            self.close()

    def poll(self, after):
        with self.lock:
            self.touched = time.monotonic()
            if after < 0 or after > self.seq:
                raise ValueError
            while self.events and self.events[0]["id"] <= after:
                self.events.popleft()
            return {"events": list(self.events)[:8], "closed": self.closed}

    def input(self, prompt, value):
        if not isinstance(value, str) or len(value) > 8192 or type(prompt) is not int:
            return False
        with self.lock:
            if self.closed or self.pending != prompt:
                return False
            self.pending = None
            self.touched = time.monotonic()
            try:
                self.proc.stdin.write(json.dumps(value, ensure_ascii=True).encode() + b"\n")
                self.proc.stdin.flush()
                return True
            except OSError:
                return False

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            self.pending = None
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.proc.wait()
        finally:
            self.proc.stdin.close()
            self.proc.stdout.close()


class Gateway(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, address, digest, factory=Session):
        self.digest = digest
        self.factory = factory
        self.state_lock = threading.Lock()
        self.session = None
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(address, Handler)
        threading.Thread(target=self.reap, daemon=True).start()

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def reap(self):
        while True:
            time.sleep(10)
            with self.state_lock:
                s = self.session
                if s and time.monotonic() - s.touched > IDLE:
                    s.close()
                    self.session = None


class Handler(BaseHTTPRequestHandler):
    server_version = "OpenCodeLegacy"
    sys_version = ""
    protocol_version = "HTTP/1.0"

    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def log_message(self, *_args):
        pass  # Never log credentials, session IDs, device codes or prompts.

    def reply(self, status, obj):
        data = json.dumps(obj, ensure_ascii=True).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply(200 if self.path == "/healthz" else 404,
                   {"ok": self.path == "/healthz"})

    def do_POST(self):
        token = self.headers.get("Authorization", "")
        if not token.startswith("Bearer ") or not hmac.compare_digest(
                hashlib.sha256(token[7:].encode()).hexdigest(), self.server.digest):
            self.reply(401, {"error": "Unauthorized"})
            return
        if self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != "application/json":
            self.reply(400, {"error": "Invalid request"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_BODY:
                raise ValueError
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError
        except (OSError, ValueError):
            self.reply(400, {"error": "Invalid request"})
            return
        with self.server.state_lock:
            s = self.server.session
            if self.path == "/v1/open":
                if s and not s.closed:
                    if body.get("replace") is not True:
                        self.reply(409, {"error": "Another private session is active"})
                        return
                    s.close()
                self.server.session = s = self.server.factory()
                self.reply(200, {"session": s.id})
                return
            if not s or not isinstance(body.get("session"), str) or not hmac.compare_digest(body["session"], s.id):
                self.reply(404, {"error": "Session not found"})
                return
            if self.path == "/v1/poll":
                after = body.get("after")
                if type(after) is not int:
                    self.reply(400, {"error": "Invalid cursor"})
                    return
                try:
                    result = s.poll(after)
                except ValueError:
                    self.reply(400, {"error": "Invalid cursor"})
                    return
                self.reply(200, result)
            elif self.path == "/v1/input":
                if s.input(body.get("prompt"), body.get("value")):
                    self.reply(200, {"ok": True})
                else:
                    self.reply(409, {"error": "No matching pending prompt"})
            elif self.path == "/v1/close":
                s.close()
                self.server.session = None
                self.reply(200, {"ok": True})
            else:
                self.reply(404, {"error": "Unknown endpoint"})


def main():
    digest = os.environ.get("OPENCODE_REMOTE_TOKEN_SHA256", "")
    if os.geteuid() == 0 or not re.fullmatch(r"[0-9a-f]{64}", digest):
        sys.exit("Refusing startup: nonroot and a 64-character lowercase SHA256 of a random owner access key required.")
    Gateway(("0.0.0.0", 8080), digest).serve_forever()


if __name__ == "__main__":
    main()
