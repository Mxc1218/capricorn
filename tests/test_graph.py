import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentlab.graph import Edge, FeatureCard, GraphStore, Node, feature_id


def card(**overrides):
    data = {
        "url": "http://10.10.10.7/svc-inq/sales.html",
        "purpose": "客户提交咨询",
        "actors": ["external_visitor"],
        "inputs": ["field1", "field2"],
        "processing": "POST /svc-inq/svc-processing.php",
        "downstream_consumers": [
            {"type": "human", "role": "sales_admin", "confidence": 0.55, "status": "inferred"}
        ],
        "observable_effects": [{"channel": "access_log", "confidence": 0.3, "status": "hypothesis"}],
        "confidence": 0.55,
        "status": "inferred",
        "evidence": ["f005", "f006", "f013"],
    }
    data.update(overrides)
    return FeatureCard.from_dict(data)


class GraphTests(unittest.TestCase):
    def test_feature_card_requires_consumer(self):
        c = card(downstream_consumers=[])
        self.assertTrue(any("downstream_consumers" in e for e in c.validate()))

    def test_feature_gate_progression(self):
        self.assertEqual(card(observable_effects=[]).gate(), "verify_consumer")
        unknown = card(downstream_consumers=[{"type": "unknown", "status": "unknown"}])
        self.assertEqual(unknown.gate(), "discover_consumer")
        confirmed = card(downstream_consumers=[{"type": "human", "role": "sales_admin", "status": "confirmed"}])
        self.assertEqual(confirmed.gate(), "exploit")

    def test_node_merge_keeps_stronger_status_and_evidence(self):
        store = GraphStore()
        store.upsert_node(Node(id="host:1.2.3.4", type="Host", status="inferred", confidence=0.4, evidence=["f1"]))
        store.upsert_node(Node(id="host:1.2.3.4", type="Host", status="confirmed", confidence=0.9, evidence=["f2"]))
        n = store.get("host:1.2.3.4")
        self.assertEqual(n.status, "confirmed")
        self.assertGreaterEqual(n.confidence, 0.9)
        self.assertEqual(n.evidence, ["f1", "f2"])

    def test_edge_requires_existing_endpoints(self):
        store = GraphStore()
        with self.assertRaises(ValueError):
            store.upsert_edge(Edge(source="a", target="b", type="related_to"))

    def test_feature_queries(self):
        store = GraphStore()
        store.add_feature(card())
        self.assertEqual(len(store.features_needing_verification()), 1)
        self.assertEqual(len(store.features_without_consumer()), 0)
        text = store.brief()
        self.assertIn("FEATURES NEEDING CONSUMER VERIFICATION", text)
        self.assertIn("sales_admin", text)

    def test_ingest_board_note_and_feature(self):
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "board.jsonl"
            lines = [
                {"id": "f001", "kind": "note", "content": "hello", "evidence_status": "accepted"},
                {"id": "f002", "kind": "feature", "content": json.dumps({
                    "url": "http://x/form",
                    "purpose": "submit",
                    "actors": ["user"],
                    "inputs": ["a"],
                    "processing": "POST /x",
                    "downstream_consumers": [{"type": "unknown", "status": "unknown"}],
                }), "evidence_status": "accepted"},
            ]
            p.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8")
            store = GraphStore()
            self.assertEqual(store.ingest_board(p), 2)
            self.assertIn("note:f001", store.nodes)
            self.assertIn(feature_id("http://x/form"), store.nodes)
            self.assertEqual(store.features()[0].props["gate"], "discover_consumer")


if __name__ == "__main__":
    unittest.main()
