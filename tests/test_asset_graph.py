import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentlab.asset_graph import (
    AssetGraph, EvidenceStore, normalize_predicate, normalize_relation_direction,
    normalize_type,
)


class AssetGraphNormalizationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = pathlib.Path(self.tmp.name)
        self.evidence = EvidenceStore(self.work / "observations.jsonl")
        self.obs = self.evidence.add("A", 1, "run_shell", {"command": "nmap"}, "22/tcp open ssh")
        self.graph = AssetGraph(self.work)

    def tearDown(self):
        self.tmp.cleanup()

    def _commit(self, **args):
        args.setdefault("observation_refs", [self.obs])
        r = self.graph.commit("A", args, self.evidence)
        self.assertTrue(r["ok"], r)
        return r

    def _entities(self):
        return [
            {"ref": "h", "name": "10.10.10.5", "type": "host"},
            {"ref": "s", "name": "OpenSSH", "type": "service"},
            {"ref": "w", "name": "nyx site", "type": "web_application"},
            {"ref": "e", "name": "/key.php", "type": "web_endpoint"},
        ]

    def test_normalize_predicate_aliases_and_namespace(self):
        self.assertEqual(normalize_predicate("Runs On"), ("runs_on", False))
        self.assertEqual(normalize_predicate("hosts"), ("runs_on", True))
        self.assertEqual(normalize_predicate("served_by"), ("serves", True))
        self.assertEqual(normalize_predicate("installed_on"), ("runs_on", False))
        self.assertEqual(normalize_predicate("is vulnerable to"), ("ext.is_vulnerable_to", False))
        self.assertEqual(normalize_predicate("ext.Custom.Thing"), ("ext.custom_thing", False))
        self.assertEqual(normalize_type("WebApp"), "web_application")
        self.assertTrue(normalize_relation_direction("runs_on", "host", "service"))
        self.assertFalse(normalize_relation_direction("runs_on", "service", "host"))

    def test_runs_on_direction_is_repaired(self):
        self._commit(
            entities=self._entities(),
            relations=[{"source": "h", "predicate": "runs_on", "target": "s",
                        "description": "主机开放 22/tcp"}],
        )
        rel = self.graph.relations[0]
        self.assertEqual(rel["predicate"], "runs_on")
        self.assertEqual(self.graph.entities[rel["source"]]["type"], "service")
        self.assertEqual(self.graph.entities[rel["target"]]["type"], "host")
        self.assertTrue(rel.get("direction_normalized"))
        self.assertEqual(self.graph.entities[rel["target"]]["name"], "10.10.10.5")

    def test_alias_hosts_inverts_direction(self):
        self._commit(
            entities=self._entities(),
            relations=[{"source": "h", "predicate": "hosts", "target": "s"}],
        )
        rel = self.graph.relations[0]
        self.assertEqual(rel["predicate"], "runs_on")
        self.assertEqual(self.graph.entities[rel["source"]]["type"], "service")
        self.assertEqual(self.graph.entities[rel["target"]]["type"], "host")
        self.assertEqual(rel.get("raw_predicate"), "hosts")

    def test_serves_direction_is_repaired(self):
        self._commit(
            entities=self._entities(),
            relations=[{"source": "e", "predicate": "serves", "target": "s"}],
        )
        rel = self.graph.relations[0]
        self.assertEqual(self.graph.entities[rel["source"]]["type"], "service")
        self.assertEqual(self.graph.entities[rel["target"]]["type"], "web_endpoint")

    def test_unknown_predicate_is_namespaced(self):
        self._commit(
            entities=self._entities(),
            relations=[{"source": "s", "predicate": "is vulnerable to", "target": "h"}],
        )
        self.assertEqual(self.graph.relations[0]["predicate"], "ext.is_vulnerable_to")

    def test_duplicate_relation_is_deduped(self):
        r1 = self._commit(
            entities=self._entities(),
            relations=[{"source": "h", "predicate": "runs_on", "target": "s"}],
        )
        r2 = self._commit(
            entities=self._entities(),
            relations=[{"source": "h", "predicate": "runs_on", "target": "s"}],
        )
        self.assertEqual(len(self.graph.relations), 1)
        self.assertEqual(r1["normalizations"][0]["to"], "runs_on")
        self.assertTrue(r2["normalizations"][0].get("duplicate"))
        self.assertEqual(len(self.graph.relations), 1)

    def test_tree_uses_predicate_direction(self):
        self._commit(
            entities=self._entities(),
            relations=[
                {"source": "h", "predicate": "runs_on", "target": "s"},
                {"source": "h", "predicate": "contains", "target": "e"},
            ],
        )
        tree = self.graph.tree()
        host = [n for n in tree if n["id"] == "asset_0001"][0]
        child_types = sorted(c["type"] for c in host["children"])
        self.assertEqual(child_types, ["service", "web_endpoint"])

    def test_legacy_graph_is_migrated_on_load(self):
        legacy = {
            "entities": [
                {"id": "asset_0001", "name": "10.10.10.5", "type": "host",
                 "identifiers": [], "description": "", "properties": {}},
                {"id": "asset_0002", "name": "OpenSSH", "type": "service",
                 "identifiers": [], "description": "", "properties": {}},
            ],
            "relations": [
                {"id": "r_0001", "source": "asset_0001", "target": "asset_0002",
                 "predicate": "runs_on", "description": "", "evidence_refs": [], "agent": "A"},
                {"id": "r_0002", "source": "asset_0001", "target": "asset_0002",
                 "predicate": "runs_on", "description": "", "evidence_refs": [], "agent": "B"},
            ],
            "properties": [], "claims": [],
        }
        (self.work / "asset_graph.json").write_text(
            json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
        graph = AssetGraph(self.work)
        self.assertEqual(len(graph.relations), 1)
        rel = graph.relations[0]
        self.assertEqual((rel["source"], rel["target"]), ("asset_0002", "asset_0001"))
        on_disk = json.loads((self.work / "asset_graph.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["relations"][0]["source"], "asset_0002")


if __name__ == "__main__":
    unittest.main()
