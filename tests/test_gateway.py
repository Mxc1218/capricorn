import json
import pathlib
import sys
import threading
import unittest
import urllib.request
from urllib.parse import urlparse

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gateway.core import CapabilityRegistry, GatewayError, ensure_target
from gateway.server import make_server


class GatewayTests(unittest.TestCase):
    def test_scope_rejects_outside_target(self):
        with self.assertRaises(GatewayError):
            ensure_target("127.0.0.1")

    def test_echo_capability(self):
        reg = CapabilityRegistry()
        reg.register_builtins()
        self.assertEqual(reg.call("echo", {"x": 1})["echo"], {"x": 1})

    def test_callback(self):
        reg = CapabilityRegistry()
        reg.register_builtins()
        started = reg.call("callback.start", {"token": "abc123"})
        url = started["url"]
        with urllib.request.urlopen(url, timeout=3) as response:
            self.assertEqual(response.status, 200)
        hits = reg.call("callback.hits", {"token": "abc123"})
        self.assertGreaterEqual(hits["count"], 1)
        reg.call("callback.stop", {})

    def test_http_health_and_call(self):
        reg = CapabilityRegistry()
        reg.register_builtins()
        server = make_server(reg, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=3) as r:
                health = json.loads(r.read())
            self.assertTrue(health["ok"])
            req = urllib.request.Request(
                "http://127.0.0.1:%d/call" % port,
                data=json.dumps({"capability": "echo", "args": {"hello": "world"}}).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=3) as r:
                result = json.loads(r.read())
            self.assertEqual(result["echo"], {"hello": "world"})
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
