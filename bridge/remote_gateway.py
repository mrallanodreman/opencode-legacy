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
PAIR_TTL = 5 * 60
MAX_PAIRINGS = 12
PAIR_INTERVAL = 5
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

    def __init__(self, address, digest, factory=Session, pair_file=None):
        self.digest = digest
        self.factory = factory
        self.state_lock = threading.Lock()
        self.session = None
        self.pair_file = Path(pair_file) if pair_file else None
        self.pairings = {}
        self.last_pair_start = -PAIR_INTERVAL
        self.paired_digest = None
        if self.pair_file:
            try:
                data = json.loads(self.pair_file.read_text())
                if data.get("owner") == digest and re.fullmatch(r"[0-9a-f]{64}", data.get("device", "")):
                    self.paired_digest = data["device"]
            except (OSError, ValueError, AttributeError, TypeError):
                pass
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(address, Handler)
        threading.Thread(target=self.reap, daemon=True).start()

    def pairing(self, path, body, owner):
        # Called with state_lock held. Anonymous requests cannot authorize a device.
        if not self.pair_file:
            return 404, {"error": "Pairing not enabled"}
        now = time.monotonic()
        self.pairings = {k: v for k, v in self.pairings.items() if v["expires"] > now}
        if path == "/v1/pair/start":
            if now - self.last_pair_start < PAIR_INTERVAL or len(self.pairings) >= MAX_PAIRINGS:
                return 429, {"error": "Pairing temporarily busy"}
            self.last_pair_start = now
            code = "%08d" % secrets.randbelow(100_000_000)
            while code in self.pairings:
                code = "%08d" % secrets.randbelow(100_000_000)
            ticket = secrets.token_urlsafe(32)
            self.pairings[code] = {"ticket": hashlib.sha256(ticket.encode()).hexdigest(),
                                   "expires": now + PAIR_TTL, "token": None}
            return 200, {"code": code, "ticket": ticket, "expires_in": PAIR_TTL}
        code = body.get("code")
        if not isinstance(code, str) or not re.fullmatch(r"[0-9]{8}", code):
            return 400, {"error": "Invalid pairing code"}
        record = self.pairings.get(code)
        if path == "/v1/pair/approve":
            if not owner:
                return 401, {"error": "Owner authorization required"}
            if not record or record["token"]:
                return 404, {"error": "Pairing code expired or already approved"}
            token = secrets.token_urlsafe(32)
            digest = hashlib.sha256(token.encode()).hexdigest()
            try:
                # Only the hash persists. Rotating the owner key invalidates this device.
                tmp = self.pair_file.with_suffix(".tmp")
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "w") as f:
                    json.dump({"owner": self.digest, "device": digest}, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.pair_file)
            except OSError:
                return 503, {"error": "Pairing storage unavailable"}
            # One paired device; approving another invalidates the previous one.
            self.paired_digest = digest
            for k in list(self.pairings):
                if k != code:
                    del self.pairings[k]
            record["token"] = token
            return 200, {"ok": True}
        ticket = body.get("ticket")
        if not record or not isinstance(ticket, str) or len(ticket) != 43 or not hmac.compare_digest(
                hashlib.sha256(ticket.encode()).hexdigest(), record["ticket"]):
            return 404, {"error": "Pairing not found or expired"}
        if path == "/v1/pair/poll":
            return 200, {"token": record["token"]} if record["token"] else {"pending": True}
        if path == "/v1/pair/finish" and record["token"]:
            del self.pairings[code]
            return 200, {"ok": True}
        return 400, {"error": "Invalid pairing request"}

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
        if self.path == "/pair" and self.server.pair_file:
            page = Path(__file__).with_name("pair.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
            return
        self.reply(200 if self.path == "/healthz" else 404,
                   {"ok": self.path == "/healthz"})

    def do_POST(self):
        token = self.headers.get("Authorization", "")
        token_digest = hashlib.sha256(token[7:].encode()).hexdigest() if token.startswith("Bearer ") else ""
        owner = hmac.compare_digest(token_digest, self.server.digest)
        pairing = self.path in ("/v1/pair/start", "/v1/pair/poll", "/v1/pair/finish", "/v1/pair/approve")
        if not pairing and not owner and not hmac.compare_digest(token_digest or "!", self.server.paired_digest or "?"):
            self.reply(401, {"error": "Unauthorized"})
            return
        if self.path == "/v1/pair/approve" and not owner:
            self.reply(401, {"error": "Owner authorization required"})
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
            if pairing:
                status, response = self.server.pairing(self.path, body, owner)
                self.reply(status, response)
                return
            # Revalidate inside the lock in case a new device was just approved.
            if not owner and not hmac.compare_digest(token_digest or "!", self.server.paired_digest or "?"):
                self.reply(401, {"error": "Unauthorized"})
                return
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
    pair_file = Path.home() / ".opencode-legacy-pairing" / "device.json"
    Gateway(("0.0.0.0", 8080), digest, pair_file=pair_file).serve_forever()


if __name__ == "__main__":
    main()
