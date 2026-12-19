import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentlab.assets import AssetStore
from agentlab.preflight import _parse_nmap_grep


class AssetStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = AssetStore(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_dedup_and_link(self):
        host = self.store.add("host", "10.10.10.9", details="预跑", refs="f001", source="preflight")
        svc1 = self.store.add("service", "10.10.10.9:80/tcp", details="http", refs=["f002"])
        svc2 = self.store.add("service", "10.10.10.9:80/tcp", details="Apache", refs=["f003"])
        self.assertEqual(host["id"], "a001")
        self.assertEqual(svc1["id"], svc2["id"])
        self.assertEqual(len(self.store.all_nodes()), 2)
        merged = self.store.all_nodes()[1]
        self.assertIn("http", merged["details"])
        self.assertIn("Apache", merged["details"])
        self.assertEqual(sorted(merged["refs"]), ["f002", "f003"])
        r1 = self.store.link(host["id"], svc1["id"], "opens", refs=["f002"])
        r2 = self.store.link(host["id"], svc1["id"], "opens", refs=["f004"])
        self.assertTrue(r1["ok"])
        self.assertTrue(r2["ok"])
        self.assertEqual(len(self.store.all_edges()), 1)
        self.assertEqual(sorted(self.store.all_edges()[0]["refs"]), ["f002", "f004"])
        self.assertFalse(self.store.link("a999", svc1["id"], "x")["ok"])

    def test_snapshot_text(self):
        self.store.add("host", "10.10.10.9", details="预跑", refs=["f001"])
        text = self.store.snapshot_text()
        self.assertIn("资产节点", text)
        self.assertIn("10.10.10.9", text)


class PreflightParseTest(unittest.TestCase):
    def test_parse_nmap_grep(self):
        out = "Host: 10.10.10.9 () Ports: 80/open/tcp//http//Apache httpd 2.4.10/, 22/open/tcp//ssh//OpenSSH 7.9p1/"
        ports = _parse_nmap_grep(out)
        self.assertEqual([p["port"] for p in ports], [22, 80])
        self.assertEqual(ports[1]["service"], "http")
        self.assertIn("Apache", ports[1]["version"])


if __name__ == "__main__":
    unittest.main()
