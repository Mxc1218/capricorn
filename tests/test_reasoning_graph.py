import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentlab.reasoning_graph import ReasoningGraph
from viz.adapter import build_project


class ReasoningGraphTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = pathlib.Path(self.tmp.name)
        self.graph = ReasoningGraph(self.work, target="10.10.10.5", goal="user flag")

    def tearDown(self):
        self.tmp.cleanup()

    def test_claim_close_and_produced_edges(self):
        f1 = self.graph.board.add("host", "10.10.10.5 存活", source="agent")
        self.graph.read_snapshot("A")
        r = self.graph.claim_intent("A", "端口扫描", "nmap 全端口", [f1.id])
        self.assertTrue(r["ok"])
        self.assertEqual(r["intent"], "t001")
        self.assertEqual(self.graph.active_intent_id("A"), "t001")

        self.graph.read_snapshot("B")
        other = self.graph.claim_intent("B", "SSH 指纹", "banner", [])
        self.assertTrue(other["ok"])
        self.assertEqual(other["intent"], "t002")
        self.assertEqual([x["id"] for x in other["running_intents"]], ["t001"])
        self.assertEqual(other["running_intents"][0]["worker"], "A")

        again = self.graph.claim_intent("A", "再认领一条", "", [])
        self.assertFalse(again["ok"])
        self.assertEqual(again["active_intent"], "t001")

        f2 = self.graph.board.add("service", "22/tcp OpenSSH", source="agent",
                                  refs=[f1.id], produced_by="t001")
        closed = self.graph.close_intent("A", "t001", "开放 22/80", "effective")
        self.assertTrue(closed["ok"])
        self.assertEqual(closed["produced"], [f2.id])
        t = self.graph.store.get("t001")
        self.assertEqual(t.status, "done")
        self.assertGreater(t.ended_at, 0)
        self.assertIn("[verdict=effective]", t.result)
        self.assertEqual(self.graph.active_intent_id("A"), "")

        self.graph.read_snapshot("A")
        nxt = self.graph.claim_intent("A", "Web 目录", "", [f2.id])
        self.assertTrue(nxt["ok"])
        self.assertEqual(nxt["intent"], "t003")

    def test_b_reads_only_after_a_writes_intent(self):
        self.graph.acquire_turn("A")
        self.graph.read_snapshot("A")
        seen = {}

        def reader():
            seen["turn"] = self.graph.acquire_turn("B", timeout=5.0)
            seen["text"] = self.graph.read_snapshot("B")
            self.graph.release_turn("B")

        th = threading.Thread(target=reader)
        th.start()
        time.sleep(0.3)
        # A 还在想方向/写意图：B 的读图被挡在事务锁外面
        self.assertNotIn("turn", seen)
        self.assertEqual(self.graph.turn_owner(), "A")
        self.assertTrue(self.graph.claim_intent("A", "端口扫描", "", [])["ok"])
        th.join(3.0)
        self.assertFalse(th.is_alive())
        self.assertTrue(seen["turn"])
        self.assertIn("t001", seen["text"])
        self.assertEqual(self.graph.turn_owner(), "")

    def test_turn_acquire_times_out_while_held(self):
        self.graph.acquire_turn("A")
        self.assertFalse(self.graph.acquire_turn("B", timeout=0.2))
        self.assertTrue(self.graph.release_turn("A"))
        self.assertTrue(self.graph.acquire_turn("B", timeout=0.2))

    def test_claim_requires_fresh_read(self):
        r = self.graph.claim_intent("A", "x", "", [])
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("stale"))
        self.graph.read_snapshot("A")
        ok = self.graph.claim_intent("A", "x", "", [])
        self.assertTrue(ok["ok"])
        self.assertTrue(self.graph.close_intent("A", "t001", "done")["ok"])
        # 另一个 agent 写了事实 -> A 的已读版本过期
        self.graph.board.add("note", "别人写的新事实", source="agent")
        stale = self.graph.claim_intent("A", "y", "", [])
        self.assertFalse(stale["ok"])
        self.assertTrue(stale.get("stale"))
        self.graph.read_snapshot("A")
        ok2 = self.graph.claim_intent("A", "y", "", [])
        self.assertTrue(ok2["ok"])

    def test_unknown_from_facts_is_rejected(self):
        self.graph.read_snapshot("A")
        r = self.graph.claim_intent("A", "x", "", ["f999"])
        self.assertFalse(r["ok"])
        self.assertIn("f999", r["error"])
        self.assertEqual(self.graph.store.all(), [])

    def test_cannot_close_other_agents_intent(self):
        self.graph.read_snapshot("A")
        self.graph.claim_intent("A", "x", "", [])
        r = self.graph.close_intent("B", "t001", "done")
        self.assertFalse(r["ok"])

    def test_snapshot_contains_both_node_types(self):
        f1 = self.graph.board.add("host", "10.10.10.5 存活", source="agent")
        self.graph.read_snapshot("A")
        self.graph.claim_intent("A", "端口扫描", "", [f1.id])
        text = self.graph.snapshot_text()
        self.assertIn("f001", text)
        self.assertIn("t001", text)
        self.assertIn("worker=A", text)

    def test_open_intents_are_closed_at_shutdown(self):
        self.graph.read_snapshot("A")
        self.graph.claim_intent("A", "x", "", [])
        self.graph.read_snapshot("B")
        self.graph.claim_intent("B", "y", "", [])
        closed = self.graph.close_open_intents("预算结束")
        self.assertEqual(closed, 2)
        self.assertTrue(all(t.ended_at for t in self.graph.store.all()))

    def test_competition_tree_adapter_shows_graph(self):
        (self.work / "goal.txt").write_text("任务：user flag\n目标：10.10.10.5\n", encoding="utf-8")
        f1 = self.graph.board.add("host", "10.10.10.5 存活", source="agent")
        self.graph.read_snapshot("A")
        self.graph.claim_intent("A", "端口扫描", "nmap 全端口", [f1.id])
        f2 = self.graph.board.add("service", "22/tcp OpenSSH", source="agent",
                                  refs=[f1.id], produced_by="t001")
        self.graph.close_intent("A", "t001", "开放 22/80", "inconclusive")
        data = build_project({
            "project_id": "proj", "title": "proj",
            "board_path": str(self.work / "board.jsonl"),
            "tasks_path": str(self.work / "tasks.jsonl"),
            "live_dir": "",
        })
        fact_ids = {f["id"] for f in data["facts"]}
        self.assertIn(f1.id, fact_ids)
        self.assertIn(f2.id, fact_ids)
        intents = {i["id"]: i for i in data["intents"]}
        self.assertEqual(intents["t001"]["execution_state"], "closed")
        self.assertEqual(intents["t001"]["worker"], "A")
        edges = {(e["type"], e["from"], e["to"]) for e in data["edges"]}
        self.assertIn(("trigger", f1.id, "t001"), edges)
        self.assertIn(("produce", "t001", f2.id), edges)
        self.assertIn(("trigger", f1.id, f2.id), edges)


if __name__ == "__main__":
    unittest.main()
