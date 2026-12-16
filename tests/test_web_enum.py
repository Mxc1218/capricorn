import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentlab.tools import _parse_http_enum, default_registry


class WebEnumToolTest(unittest.TestCase):
    def test_parse_http_enum_output(self):
        raw = """Starting Nmap 7.98 ( https://nmap.org ) at 2026-12-16 12:52 +0800
Nmap scan report for 192.0.2.10
PORT   STATE SERVICE
80/tcp open  http
| http-enum:
|_  /0123456789abcdef0123456789abcdef.php: Legacy appliance admin console
|   /admin/: Possible admin folder
"""
        hits = _parse_http_enum(raw)
        self.assertEqual(hits[0]["path"], "/0123456789abcdef0123456789abcdef.php")
        self.assertIn("Legacy appliance admin console", hits[0]["fingerprint"])
        self.assertEqual(hits[1]["path"], "/admin/")

    def test_registry_exposes_web_enum(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        reg = default_registry(pathlib.Path(tmp.name))
        self.assertIn("web_enum", reg.names())
        out = reg.get("web_enum").call({"url": ""})
        self.assertIn("需要 url", out)


if __name__ == "__main__":
    unittest.main()
