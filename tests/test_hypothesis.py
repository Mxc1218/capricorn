import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentlab.hypothesis import ExpectedObservation, Hypothesis, HypothesisStore


def hyp(hid="h1", consumer="sales_admin", klass="consumer_verification"):
    return Hypothesis(
        id=hid,
        target="feature:svc-inq-sales",
        klass=klass,
        claim="后台会打开提交内容",
        action={"type": "submit_canary", "endpoint": "POST /svc-inq/svc-processing.php"},
        consumer=consumer,
        expected=ExpectedObservation(channel="http_callback", match="GET /token123", window_s=120, confidence=0.8),
        success_criteria="callback hit",
        kill_criteria=["120s no hit"],
        confidence=0.7,
        cost={"operator_calls": 1, "max_wall_s": 180},
    )


class HypothesisTests(unittest.TestCase):
    def test_requires_expected_observation(self):
        h = hyp()
        h.expected = ExpectedObservation(channel="", match="")
        self.assertTrue(any("channel" in e for e in h.validate()))

    def test_requires_kill_criteria(self):
        h = hyp()
        h.kill_criteria = []
        self.assertTrue(any("kill_criteria" in e for e in h.validate()))

    def test_rank_prefers_new_consumer(self):
        store = HypothesisStore()
        store.add(hyp("h1", consumer="sales_admin"))
        store.add(hyp("h2", consumer="browser_admin", klass="xss"))
        ranked = store.rank(covered_consumers={"sales_admin"})
        self.assertEqual(ranked[0][1].id, "h2")

    def test_failed_class_downgraded(self):
        h = hyp()
        base = h.score()
        failed = h.score(failed_keys={(h.target, h.klass)})
        self.assertLess(failed, base)

    def test_mark_and_open(self):
        store = HypothesisStore()
        store.add(hyp())
        self.assertEqual(len(store.open()), 1)
        store.mark("h1", "rejected", ["trace-1"])
        self.assertEqual(len(store.open()), 0)
        self.assertEqual(store.items["h1"].evidence, ["trace-1"])


if __name__ == "__main__":
    unittest.main()
