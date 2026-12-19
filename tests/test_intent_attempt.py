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

    def test_core_task_id_is_attempt_id_and_retry_gets_new_task(self):
        from agentlab.fenliu.attempt_runtime import ensure_attempt_task
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            intents = IntentStore(root / "intents.jsonl")
            attempts = AttemptStore(root / "attempts.jsonl")
            iid = intents.ensure_intent({"scope_id": "run1", "operation": "summarize",
                                         "subject_ref": "data", "objective": "生成摘要"})["intent_id"]
            task, out = ensure_attempt_task(intents, attempts, iid, "method-a")
            self.assertEqual(out["result"], "CREATED")
            self.assertEqual(task.id, iid + ":1")
            self.assertEqual(task.payload["intent_id"], iid)
            task2, out2 = ensure_attempt_task(intents, attempts, iid, "method-b")
            self.assertIsNone(task2)
            self.assertEqual(out2["result"], "REUSED_ACTIVE")
            attempts.close_attempt(task.id, "failed", "no result")
            task3, out3 = ensure_attempt_task(intents, attempts, iid, "method-b")
            self.assertEqual(task3.id, iid + ":2")
            self.assertEqual(out3["result"], "CREATED")

