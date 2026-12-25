import hashlib
import json
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from remote_gateway import Gateway, Session

TOKEN = "test-key-only-" + "z" * 45
FAKE = """
import json, sys
print(json.dumps({"kind":"text","text":"ready"}), flush=True)
print(json.dumps({"kind":"prompt","text":"task> ","approval":False}), flush=True)
line=json.loads(sys.stdin.readline())
print(json.dumps({"kind":"text","text":"echo:"+line}), flush=True)
print(json.dumps({"kind":"prompt","text":"Allow? ","approval":True}), flush=True)
line=json.loads(sys.stdin.readline())
print(json.dumps({"kind":"text","text":"approval:"+line}), flush=True)
"""


class GatewayTest(unittest.TestCase):
    def setUp(self):
        self.g = Gateway(("127.0.0.1", 0), hashlib.sha256(TOKEN.encode()).hexdigest(),
                         lambda: Session([sys.executable, "-u", "-c", FAKE]))
        self.url = "http://127.0.0.1:%s" % self.g.server_port
        self.thread = threading.Thread(target=self.g.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        if self.g.session:
            self.g.session.close()
        self.g.shutdown()
        self.g.server_close()

    def request(self, path, body, key=TOKEN):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
              headers={"Authorization":"Bearer "+key, "Content-Type":"application/json"})
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.load(e)

    def test_auth_and_session(self):
        self.assertEqual(self.request("/v1/open", {}, "wrong")[0], 401)
        status, result = self.request("/v1/open", {})
        self.assertEqual(status, 200)
        sid = result["session"]
        self.assertEqual(self.request("/v1/open", {})[0], 409)
        self.assertEqual(self.request("/v1/poll", {"session":"bogus","after":0})[0], 404)
        self.assertEqual(self.request("/v1/input", {"session":sid,"prompt":999,"value":"yes"})[0], 409)
        self.assertEqual(self.request("/v1/poll", {"session":sid,"after":999})[0], 400)
        def wait_events(after):
            for _ in range(80):
                status, result = self.request("/v1/poll", {"session":sid,"after":after})
                self.assertEqual(status, 200)
                events = result["events"]
                if len(events) >= 2 or (events and result["closed"]):
                    return events
                time.sleep(.02)
            self.fail("terminal events not delivered")
        events = wait_events(0)
        self.assertEqual([e["kind"] for e in events], ["text","prompt"])
        self.assertEqual(events[0]["text"], "ready")
        self.assertFalse(events[1]["approval"])
        self.assertEqual(wait_events(0), events)  # retained until acknowledged
        p = events[1]["id"]
        self.assertEqual(self.request("/v1/input", {"session":sid,"prompt":p,"value":"hello"})[0], 200)
        self.assertEqual(self.request("/v1/input", {"session":sid,"prompt":p,"value":"yes"})[0], 409)
        events = wait_events(p)
        self.assertEqual(events[0]["text"], "echo:hello")
        self.assertTrue(events[1]["approval"])
        p = events[1]["id"]
        self.assertEqual(self.request("/v1/input", {"session":sid,"prompt":p,"value":"no"})[0], 200)
        events = wait_events(p)
        self.assertEqual(events[0]["text"], "approval:no")
        self.assertEqual(self.request("/v1/close", {"session":sid})[0], 200)
        self.assertEqual(self.request("/v1/poll", {"session":sid,"after":0})[0], 404)
