import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentlab.reasoning_graph import ReasoningGraph


class HypothesisRoundTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.graph = ReasoningGraph(self.tmp.name, target="10.10.10.9", goal="root flag")
        self.f1 = self.graph.board.add("service", "80/tcp http", evidence_status="accepted")

    def tearDown(self):
        self.tmp.cleanup()

    def propose(self, agent="A", claim="站点可能存在隐藏目录"):
        self.graph.read_snapshot(agent)
        return self.graph.propose_hypothesis(
            agent, claim, klass="collection",
            basis=self.f1.id, consumer="web server",
            test_plan="跑一轮目录枚举", expected_channel="response_diff",
            expected_match="新的 200 路径", success_criteria="找到新路径",
            kill_criteria="枚举无结果")

    def test_claim_and_round_end(self):
        r = self.propose("A")
        self.assertTrue(r["ok"], r)
        hid = r["hypothesis"]
        self.graph.read_snapshot("A")
        c = self.graph.claim_hypothesis("A", hid)
        self.assertTrue(c["ok"], c)
        self.assertEqual(self.graph.active_hypothesis("A").id, hid)
        # 其他人不能抢正在验证的猜想
        self.graph.read_snapshot("B")
        c2 = self.graph.claim_hypothesis("B", hid)
        self.assertFalse(c2["ok"])
        self.assertIn("正由", c2["error"])
        # A 不能同时开第二条
        r2 = self.propose("A", claim="登录入口可能存在 SQL 注入")
        self.graph.read_snapshot("A")
        c3 = self.graph.claim_hypothesis("A", r2["hypothesis"])
        self.assertFalse(c3["ok"])
        self.assertIn("正在验证的猜想", c3["error"])
        # 更新为非 running = 结束本轮并释放
        u = self.graph.update_hypothesis("A", hid, "confirmed", evidence=self.f1.id, note="找到新路径")
        self.assertTrue(u["ok"], u)
        self.assertIsNone(self.graph.active_hypothesis("A"))
        # 已结不能再改/认领
        self.graph.read_snapshot("B")
        c4 = self.graph.claim_hypothesis("B", hid)
        self.assertFalse(c4["ok"])

    def test_claim_requires_latest_read(self):
        # A 写猜想后，B 的读图版本必须保持最新
        r = self.propose("A")
        self.graph.read_snapshot("B")
        # A 更新状态使图变化
        self.graph.update_hypothesis("A", r["hypothesis"], "dropped", note="不测")
        c = self.graph.claim_hypothesis("B", "h999")
        self.assertFalse(c["ok"])


if __name__ == "__main__":
    unittest.main()
