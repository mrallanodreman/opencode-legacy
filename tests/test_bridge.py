import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
import opencode_legacy_bridge as b


class FakeRPC:
    def __init__(self, answers, events=()):
        self.answers = iter(answers)
        self.events = list(events)
        self.calls = []
        self.active_thread = None
        self.active_turn = None
        self.items = {}

    def call(self, method, params=None, timeout=None):
        self.calls.append((method, params))
        expected, result = next(self.answers)
        assert expected == method
        return result

    def wait(self, method, predicate, timeout):
        self.calls.append((method, None))
        return next(p for m, p in self.events if m == method and predicate(p))


class Tests(unittest.TestCase):
    def test_device_login_checks_matching_id_and_account(self):
        rpc = FakeRPC([
            ("account/read", {"account": None}),
            ("account/login/start", {"type": "chatgptDeviceCode", "loginId": "right",
                                      "verificationUrl": "https://auth.openai.com/codex/device",
                                      "userCode": "TEST-1234"}),
            ("account/read", {"account": {"type": "chatgpt"}}),
        ], [("account/login/completed", {"loginId": "wrong", "success": False}),
            ("account/login/completed", {"loginId": "right", "success": True})])
        with patch.object(b, "show_device_code") as show, patch.object(b, "say"):
            b.login(rpc)
        show.assert_called_once_with("https://auth.openai.com/codex/device", "TEST-1234")
        self.assertEqual(rpc.calls[1][1], {"type": "chatgptDeviceCode"})

    def test_existing_account_does_not_start_login(self):
        rpc = FakeRPC([("account/read", {"account": {"type": "chatgpt"}})])
        with patch.object(b, "say"):
            b.login(rpc)
        self.assertEqual(len(rpc.calls), 1)

    def test_failed_login_does_not_claim_success(self):
        rpc = FakeRPC([
            ("account/read", {"account": None}),
            ("account/login/start", {"type": "chatgptDeviceCode", "loginId": "x",
                                      "verificationUrl": "https://auth.openai.com/codex/device",
                                      "userCode": "NO"}),
        ], [("account/login/completed", {"loginId": "x", "success": False})])
        with patch.object(b, "show_device_code"), patch.object(b, "say"):
            with self.assertRaises(b.BridgeError):
                b.login(rpc)

    def test_url_allowlist(self):
        for url in ("http://auth.openai.com/codex/device", "https://auth.openai.com.evil.example/codex/device",
                    "https://evil.example@auth.openai.com/codex/device", "https://auth.openai.com/codex/device?secret=x"):
            with self.assertRaises(b.BridgeError):
                b.verified_url(url)
        self.assertEqual(b.verified_url("https://auth.openai.com/codex/device"), "https://auth.openai.com/codex/device")

    def test_default_model_and_cursor(self):
        rpc = FakeRPC([("model/list", {"data": [{"model": "image", "inputModalities": ["image"]},
                                                 {"model": "a"}], "nextCursor": "2"}),
                       ("model/list", {"data": [{"model": "b", "isDefault": True}], "nextCursor": None})])
        with patch.object(b, "say"):
            self.assertEqual(b.select_model(rpc), "b")
        self.assertEqual(rpc.calls[1][1]["cursor"], "2")

    def test_thread_and_turn(self):
        rpc = FakeRPC([("thread/start", {"thread": {"id": "thread"}}),
                       ("turn/start", {"turn": {"id": "turn"}})],
                      [("turn/completed", {"turn": {"id": "turn", "status": "completed"}})])
        thread = b.start_thread(rpc, "/project", "model")
        self.assertEqual(rpc.calls[0][1]["sandbox"], "read-only")
        self.assertEqual(rpc.calls[0][1]["approvalPolicy"], "on-request")
        b.run_turn(rpc, thread, "hello")
        self.assertEqual(rpc.calls[1][1]["input"], [{"type": "text", "text": "hello"}])

    def test_approval_fails_closed_without_interactive_tty(self):
        rpc = b.RPC.__new__(b.RPC)
        rpc.active_thread, rpc.active_turn = "thread", "turn"
        rpc.items = {}
        captured = []
        rpc.send = captured.append
        request = {"id": 5, "method": "item/commandExecution/requestApproval",
                   "params": {"threadId": "thread", "turnId": "turn", "command": "touch file"}}
        with patch.object(sys, "stdin", io.StringIO()), patch.object(b, "say"):
            rpc._request(request)
        self.assertEqual(captured, [{"id": 5, "result": {"decision": "decline"}}])
        rpc._request({"id": 6, "method": "unknown", "params": {}})
        self.assertEqual(captured[-1]["error"]["code"], -32601)

    def test_terminal_escape(self):
        self.assertNotIn("\x1b", b.safe("\x1b[31m"))
        self.assertNotIn("\u202e", b.safe("\u202e malicious"))

    def test_stdio_transport_integration(self):
        script = """#!/usr/bin/env python3
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if m.get('method') == 'initialize':
        print(json.dumps({'id': m['id'], 'result': {'userAgent': 'fake'}}), flush=True)
    elif m.get('method') == 'account/login/start':
        print(json.dumps({'method': 'account/login/completed', 'params': {'loginId': 'x', 'success': True}}), flush=True)
        print(json.dumps({'id': m['id'], 'result': {'type': 'chatgptDeviceCode', 'loginId': 'x'}}), flush=True)
"""
        with tempfile.TemporaryDirectory() as d:
            executable = Path(d) / "fake-codex"
            executable.write_text(script)
            executable.chmod(0o700)
            rpc = b.RPC(str(executable), os.environ.copy(), d)
            try:
                rpc.initialize()
                self.assertEqual(rpc.call("account/login/start", {"type": "chatgptDeviceCode"})["loginId"], "x")
                self.assertTrue(rpc.wait("account/login/completed", lambda p: p["loginId"] == "x", 1)["success"])
            finally:
                rpc.close()


if __name__ == "__main__":
    unittest.main()
