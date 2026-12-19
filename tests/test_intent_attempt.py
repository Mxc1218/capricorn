import tempfile
import unittest
from pathlib import Path

from agentlab.fenliu.intent_model import AttemptStore, IntentStore


class IntentAttemptModelTests(unittest.TestCase):
    def test_same_objective_reuses_intent_ignoring_title_tool_hypothesis(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = IntentStore(root / "intents.jsonl")
            spec = {"scope_id": "run1", "operation": "produce_summary",
                    "subject_ref": "dataset-1", "input_contract": "csv-v1",
                    "output_contract": "summary-v1", "completion_criteria": ["rows match"],
                    "required_checks": ["count"]}
            a = store.ensure_intent({**spec, "objective": "生成摘要", "hypothesis_ids": ["h1"],
                                     "title": "方法A", "tool": "csv_parser"}, "e1")
            b = store.ensure_intent({**spec, "objective": "生成摘要", "hypothesis_ids": ["h2"],
                                     "title": "方法B", "tool": "json_parser"}, "e2")
            self.assertEqual(a["result"], "CREATED")
            self.assertEqual(b["result"], "REUSED")
            self.assertEqual(a["intent_id"], b["intent_id"])
            self.assertEqual(len(store.all()), 1)

    def test_source_event_and_active_attempt_constraints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            intents = IntentStore(root / "intents.jsonl")
            attempts = AttemptStore(root / "attempts.jsonl")
            out = intents.ensure_intent({"scope_id": "run1", "operation": "summarize",
                                         "subject_ref": "data", "objective": "生成摘要"},
                                        "e1")
            iid = out["intent_id"]
            self.assertEqual(out["result"], "CREATED")
            self.assertEqual(intents.ensure_intent({"scope_id": "run1", "operation": "summarize",
                                                    "subject_ref": "data", "objective": "生成摘要"},
                                                   "e1")["result"], "IDEMPOTENT")
            a1 = attempts.ensure_attempt(intents, iid, "method-a", source_event_id="a1")
            a2 = attempts.ensure_attempt(intents, iid, "method-b", source_event_id="a2")
            self.assertEqual(a1["result"], "CREATED")
            self.assertEqual(a2["result"], "REUSED_ACTIVE")
            self.assertEqual(a2["attempt_id"], a1["attempt_id"])
            attempts.close_attempt(a1["attempt_id"], "failed", "no result")
            a3 = attempts.ensure_attempt(intents, iid, "method-b", source_event_id="a3")
            self.assertEqual(a3["result"], "CREATED")
            self.assertEqual(a3["attempt"].attempt_no, 2)
