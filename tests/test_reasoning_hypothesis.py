import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentlab.reasoning_graph import ReasoningGraph
from agentlab.hypothesis import HypothesisStore


def H(claim="提交内容会被浏览器渲染执行", klass="xss"):
    return dict(
        claim=claim, klass=klass, consumer="销售后台浏览器",
        test_plan="POST 带外 <script> 并起监听", expected_channel="http_callback",
        expected_match="GET /x.js", window_s=240, success_criteria="收到回调",
        kill_criteria="240s 无回调且页面转义",
    )


class ReasoningHypothesisTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = pathlib.Path(self.tmp.name)
        self.graph = ReasoningGraph(self.work, target="10.10.10.11", goal="root flag")
        self.f1 = self.graph.board.add("vuln", "响应注释提到销售页", source="agent")

    def tearDown(self):
        self.tmp.cleanup()

    def propose(self, agent="A", basis=None, **kw):
        args = H()
        args.update(kw)
        return self.graph.propose_hypothesis(agent, basis=basis if basis is not None else self.f1.id, **args)

    def test_propose_requires_basis(self):
        r = self.propose(basis=[])
        self.assertFalse(r["ok"])
        self.assertIn("basis", r["error"])
        r2 = self.propose(basis="f999")
        self.assertFalse(r2["ok"])
        self.assertIn("f999", r2["error"])
        self.assertEqual(self.graph.hypotheses.all(), [])

    def test_propose_allows_light_branch_without_plan(self):
        # 猜想 = 暂时没精力验证的分支；只写 claim+basis 也能留下。
        self.graph.read_snapshot("A")
        r = self.graph.propose_hypothesis("A", "可能存在未发现的隐藏入口", basis=self.f1.id)
        self.assertTrue(r["ok"], r)
        h = self.graph.hypotheses.get(r["hypothesis"])
        self.assertTrue(h.draft)
        self.assertEqual(h.status, "proposed")
        self.assertEqual(h.basis, [self.f1.id])
        self.assertEqual(self.graph.hypotheses.all(), [h])

    def test_propose_records_and_shows_in_snapshot(self):
        r = self.propose()
        self.assertTrue(r["ok"])
        self.assertEqual(r["hypothesis"], "h001")
        self.assertEqual(r["status"], "proposed")
        h = self.graph.hypotheses.get("h001")
        self.assertEqual(h.basis, [self.f1.id])
        self.assertEqual(h.expected.window_s, 240)
        self.assertTrue((self.work / "hypotheses.jsonl").exists())
        text = self.graph.snapshot_text()
        self.assertIn("猜想节点", text)
        self.assertIn("h001 [proposed]", text)
        self.assertIn("basis=f001", text)
        self.assertIn("http_callback", text)
        # 追加式文件：重新构造 store 能读回
        store2 = HypothesisStore(self.work / "hypotheses.jsonl")
        self.assertEqual(store2.get("h001").claim, h.claim)

    def test_duplicate_claim_rejected(self):
        self.assertTrue(self.propose()["ok"])
        dup = self.propose(claim="提交内容会被 浏览器 渲染执行！")
        self.assertFalse(dup["ok"])
        self.assertEqual(dup["existing"], "h001")
        self.assertEqual(len(self.graph.hypotheses.all()), 1)

    def test_claim_links_hypothesis_and_blocks_other_owner(self):
        self.propose()
        self.graph.read_snapshot("A")
        c = self.graph.claim_intent("A", "验证 XSS", "", [self.f1.id], hypothesis="h001")
        self.assertTrue(c["ok"])
        self.assertEqual(c["hypothesis"], "h001")
        self.assertEqual(c["hypothesis_status"], "running")
        h = self.graph.hypotheses.get("h001")
        self.assertEqual(h.status, "running")
        self.assertEqual(h.owner, "A")
        self.assertEqual(h.tasks, ["t001"])
        self.graph.read_snapshot("B")
        other = self.graph.claim_intent("B", "也测 XSS", "", [], hypothesis="h001")
        self.assertFalse(other["ok"])
        self.assertIn("A", other["error"])
        self.assertEqual(len(self.graph.store.all()), 1)

    def test_update_requires_note_or_evidence_and_closes(self):
        self.propose()
        self.assertEqual(self.graph.update_hypothesis("A", "h001", "dropped")["ok"], False)
        self.assertTrue(self.graph.update_hypothesis("A", "h001", "dropped", note="本轮不测")["ok"])
        h = self.graph.hypotheses.get("h001")
        self.assertEqual(h.status, "dropped")
        # 已结的猜想不能再认领/改状态
        self.graph.read_snapshot("A")
        bad = self.graph.claim_intent("A", "x", "", [], hypothesis="h001")
        self.assertFalse(bad["ok"])
        self.assertIn("dropped", bad["error"])
        self.assertFalse(self.graph.update_hypothesis("A", "h001", "confirmed", note="x")["ok"])

    def test_confirmed_needs_evidence_or_note_and_unknown_evidence_rejected(self):
        self.assertTrue(self.propose()["ok"])
        self.assertFalse(self.graph.update_hypothesis("A", "h001", "confirmed")["ok"])
        bad = self.graph.update_hypothesis("A", "h001", "confirmed", evidence="f999")
        self.assertFalse(bad["ok"])
        f2 = self.graph.board.add("vuln", "172.29.225.160:8081 收到回调 GET /x.js", source="agent")
        ok = self.graph.update_hypothesis("A", "h001", "confirmed", evidence=f2.id, note="收到浏览器 UA 回调")
        self.assertTrue(ok["ok"])
        h = self.graph.hypotheses.get("h001")
        self.assertEqual(h.status, "confirmed")
        self.assertEqual(h.evidence, [f2.id])
        self.assertIn("收到浏览器 UA", h.result)

    def test_hypothesis_update_makes_other_agent_stale(self):
        self.assertTrue(self.propose()["ok"])
        self.graph.read_snapshot("B")
        self.assertTrue(self.graph.update_hypothesis("A", "h001", "inconclusive", note="没等到")["ok"])
        stale = self.graph.claim_intent("B", "y", "", [])
        self.assertFalse(stale["ok"])
        self.assertTrue(stale.get("stale"))
        self.graph.read_snapshot("B")
        self.assertTrue(self.graph.claim_intent("B", "y", "", [])["ok"])

    def test_graph_snapshot_lists_closed_hypotheses(self):
        self.propose()
        f2 = self.graph.board.add("note", "无回连", source="agent")
        self.assertTrue(self.graph.update_hypothesis("A", "h001", "rejected", evidence=f2.id, note="240s 无回调且页面转义")["ok"])
        text = self.graph.snapshot_text()
        self.assertIn("h001 [rejected]", text)
        self.assertIn("evidence=f002", text)

    def test_graph_tools_are_wired(self):
        from agentlab.reasoning_agents import _add_graph_tools
        from agentlab.tools import board_registry
        reg = board_registry(self.work, self.graph.board, task_id="")
        _add_graph_tools(reg, self.graph, "A")
        self.assertTrue({"graph_propose_hypothesis", "graph_update_hypothesis"} <= set(reg.names()))
        out = json.loads(reg.get("graph_propose_hypothesis").call({
            "claim": "表单内容被浏览器渲染", "klass": "xss", "basis": self.f1.id,
            "consumer": "浏览器", "test_plan": "POST script 并监听",
            "expected_channel": "http_callback", "expected_match": "/x.js",
            "success_criteria": "收到回调", "kill_criteria": "240s 无回调",
        }))
        self.assertTrue(out["ok"])
        self.assertEqual(out["hypothesis"], "h001")
        upd = json.loads(reg.get("graph_update_hypothesis").call({
            "hypothesis_id": "h001", "status": "dropped", "note": "本轮不测",
        }))
        self.assertTrue(upd["ok"])
        self.assertEqual(self.graph.hypotheses.get("h001").status, "dropped")


if __name__ == "__main__":
    unittest.main()
