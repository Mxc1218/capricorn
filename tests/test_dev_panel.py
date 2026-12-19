import json
import pathlib
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from viz.dev_panel import project_summary, build_dev, run_detail


class DeveloperPanelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = pathlib.Path(self.tmp.name)
        now = time.time()
        (self.work / "board.jsonl").write_text(
            '{"id":"f001","ts":1,"kind":"host","content":"10.10.10.11 存活","source":"agent","tags":[],"refs":[],"produced_by":"t001","evidence_status":"accepted"}\n'
            '{"id":"f002","ts":2,"kind":"note","content":"销售页线索","source":"agent","tags":[],"refs":["f001"],"produced_by":"t001","evidence_status":"unverified"}\n',
            encoding="utf-8")
        (self.work / "tasks.jsonl").write_text(
            '{"id":"t001","title":"端口扫描","detail":"x","from_facts":["f001"],"status":"pending","result":"","produced":[],"created":1,"started_at":0,"ended_at":0,"updated":1,"worker":"","priority":2,"merged_into":"","merged_from":[]}\n'
            '{"id":"t001","title":"端口扫描","detail":"x","from_facts":["f001"],"status":"done","result":"开放 80","produced":["f002"],"created":1,"started_at":2,"ended_at":3,"updated":3,"worker":"A","priority":2,"merged_into":"","merged_from":[]}\n',
            encoding="utf-8")
        (self.work / "hypotheses.jsonl").write_text(
            json.dumps({"id": "h001", "class": "xss", "claim": "表单内容会被浏览器渲染", "status": "proposed",
                        "basis": ["f002"], "consumer": "浏览器", "action": {"plan": "POST payload"},
                        "expected": {"channel": "http_callback", "match": "/x", "window_s": 120}, "confidence": 0.5,
                        "success_criteria": "回调", "kill_criteria": ["无回调"], "evidence": [], "owner": "",
                        "tasks": [], "result": "", "created": now - 100, "updated": now - 50},
                       ensure_ascii=False) + "\n",
            encoding="utf-8")
        self.running = {"started_at": now - 60, "status": "running", "mode": "reasoning-graph",
                        "target": "10.10.10.11", "goal": "root flag", "hint": "", "agents": ["A", "B", "C"],
                        "budget": {"total_minutes": 30, "session_seconds": 600, "reserve_seconds": 45,
                                   "lease_ttl": 120, "stagger_seconds": 3}}
        (self.work / "run.json").write_text(json.dumps(self.running), encoding="utf-8")

    def test_running_summary(self):
        s = project_summary("vh-x", "t", self.work)
        self.assertEqual(s["status"], "running")
        self.assertTrue(s["active"])
        self.assertEqual(s["facts"], 2)
        self.assertEqual(s["intents"], 1)
        self.assertEqual(s["hypotheses"], 1)
        self.assertEqual(s["open_hypotheses"], 1)
        self.assertEqual(s["errors"], 0)
        self.assertFalse(s["has_usage"])
        self.assertGreater(s["remaining_s"], 0)

    def test_finished_summary_reads_result(self):
        result = {"flag": "abc123", "timed_out": False, "elapsed_s": 90, "reason": "flag captured",
                  "closed_open_intents": 0,
                  "token_usage": {"calls": 5, "input": 1000, "output": 200, "cached_input": 800,
                                  "reasoning_output": 20, "max_input_per_call": 300},
                  "errors": [{"agent": "A", "session": 1, "error": "LLM 调用失败: EOF"},
                             {"agent": "B", "session": 1, "error": "LLM 调用失败: EOF"}]}
        run = {"started_at": time.time() - 100, "ended_at": time.time() - 10, "finished": True,
               "reason": "flag captured", "mode": "reasoning-graph", "target": "10.10.10.11",
               "goal": "root flag", "hint": "", "agents": ["A", "B", "C"],
               "budget": {"total_minutes": 30}}
        (self.work / "run.json").write_text(json.dumps(run), encoding="utf-8")
        (self.work / "result.json").write_text(json.dumps(result), encoding="utf-8")
        s = project_summary("vh-x", "t", self.work)
        self.assertEqual(s["status"], "done")
        self.assertEqual(s["flag"], "abc123")
        self.assertEqual(s["errors"], 2)
        self.assertEqual(s["token_input"], 1000)
        self.assertEqual(s["token_output"], 200)
        self.assertTrue(s["has_usage"])
        self.assertFalse(s["active"])

    def test_run_detail_has_all_sections(self):
        d = run_detail("vh-x", self.work)
        for key in ("agents", "hypotheses", "facts", "tasks", "errors", "summary", "run"):
            self.assertIn(key, d)
        self.assertEqual(len(d["hypotheses"]), 1)
        self.assertEqual(len(d["facts"]), 2)
        self.assertEqual(len(d["tasks"]), 1)
        self.assertEqual(d["tasks"][0]["status"], "done")
        self.assertEqual(d["summary"]["status"], "running")
        self.assertEqual(len(d["agents"]), 3)
        self.assertEqual(d["errors"]["total"], 0)

    def test_old_running_dir_is_stale(self):
        s = project_summary("vh-x", "t", self.work, now=time.time() + 3600)
        self.assertEqual(s["status"], "stale")
        self.assertFalse(s["active"])
        self.assertTrue(s["stale"])

    def test_build_dev_overview(self):
        dev = build_dev([{"project_id": "vh-x", "title": "t", "board_path": str(self.work / "board.jsonl"),
                          "tasks_path": str(self.work / "tasks.jsonl")}], server_started=time.time() - 5)
        self.assertEqual(dev["totals"]["projects"], 1)
        self.assertEqual(dev["totals"]["running"], 1)
        self.assertEqual(dev["totals"]["facts"], 2)
        self.assertEqual(dev["totals"]["hypotheses"], 1)
        self.assertEqual(dev["projects"][0]["id"], "vh-x")
        self.assertIn("git", dev["server"])
        self.assertTrue(dev["server"]["project_root"].endswith("agentlab"))


if __name__ == "__main__":
    unittest.main()
