import tempfile
import unittest
from pathlib import Path

from agentlab.fenliu.intent_model import AttemptStore


class AttemptModelTests(unittest.TestCase):
    def test_one_active_attempt_and_max_attempts(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = AttemptStore(Path(tmp) / "attempts.jsonl")
            a1 = store.ensure_legacy_attempt("t001", "method-a", max_attempts=2)
            self.assertEqual(a1["result"], "CREATED")
            self.assertEqual(a1["attempt_id"], "t001:1")
            a2 = store.ensure_legacy_attempt("t001", "method-b", max_attempts=2)
            self.assertEqual(a2["result"], "REUSED_ACTIVE")
            store.close_attempt(a1["attempt_id"], "done", "ok")
            a3 = store.ensure_legacy_attempt("t001", "method-b", max_attempts=2)
            self.assertEqual(a3["result"], "CREATED")
            self.assertEqual(a3["attempt_id"], "t001:2")
            store.close_attempt(a3["attempt_id"], "done", "ok")
            a4 = store.ensure_legacy_attempt("t001", "method-c", max_attempts=2)
            self.assertEqual(a4["result"], "MAX_ATTEMPTS")

    def test_active_is_reused_and_can_be_closed_for_continuation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = AttemptStore(Path(tmp) / "attempts.jsonl")
            a = store.ensure_legacy_attempt("t009", "paramiko")
            self.assertEqual(store.ensure_legacy_attempt("t009", "sshpass")["result"], "REUSED_ACTIVE")
            self.assertEqual(store.close_active_for_intent("t009", "continued", "next"), 1)
            b = store.ensure_legacy_attempt("t009", "sshpass")
            self.assertEqual(b["result"], "CREATED")
            self.assertEqual(b["attempt_id"], "t009:2")
