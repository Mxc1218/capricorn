import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agentlab.fenliu import (
    CapricornTaskSource,
    EventMapper,
    FindingBridge,
    build_capricorn_tools,
)
from agentlab.board import Board
from agentlab.tasks import TaskStore
from engine.runtime import Finding, ToolCall
from engine.runtime.tools import ToolRegistry
from agentlab.fenliu.runner import run as run_fenliu

USER_FLAG = "0123456789abcdef0123456789abcdef"


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def make_world(root, *, target_kind="user_txt", goal_state=None, facts=None, flag=""):
    write_json(root / "target.json", {
        "kind": target_kind, "text": "root flag" if target_kind == "root_txt" else "user flag",
        "patterns": [r"\b[0-9a-f]{32}\b"], "decode_url": False,
    })
    write_json(root / "run.json", {
        "target": "192.0.2.10", "goal": goal_state or {}, "finished": True,
        "reason": "test", "elapsed_s": 1.0,
    })
    (root / "goal.json").write_text(json.dumps(goal_state or {}, ensure_ascii=False), encoding="utf-8")
    (root / "board.jsonl").write_text("", encoding="utf-8")
    if facts:
        (root / "board.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in facts) + "\n", encoding="utf-8")


class TaskSourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_initial_fact_continuation_and_hypothesis_branch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="user_txt", goal_state={})
            board = Board(root / "board.jsonl")
            board.add("host", "target host", source="test")
            bridge = FindingBridge(root, target="192.0.2.10")
            hyp = bridge.handle_hypothesis("researcher", {
                "claim": "candidate branch", "class": "other", "basis": ["f001"],
                "consumer": "app", "test_plan": "probe", "expected_channel": "http",
                "expected_match": "marker", "success_criteria": "marker", "kill_criteria": "none",
            })
            self.assertTrue(hyp["ok"], hyp)
            source = CapricornTaskSource(root, roles={"executor"})
            parent = source.initial_task("192.0.2.10", "user flag")
            self.assertEqual(parent.id, "t001")
            self.assertEqual(TaskStore(root / "tasks.jsonl").get("t001").status, "pending")

            cont = await source.discover(parent, [Finding(kind="fact", key="f001", value={
                "kind": "host", "content": "target host"})])
            self.assertEqual(cont, [])

            htask = await source.discover(parent, [Finding(
                kind="hypothesis", key=parent.id,
                value={"hypothesis_id": "h001", "claim": "candidate branch"})])
            self.assertTrue(htask)
            self.assertEqual(htask[0].payload["kind"], "intent")
            self.assertEqual(htask[0].payload["hypothesis"], "h001")
            self.assertEqual(htask[0].payload["from_facts"], ["f001"])

            again = await source.discover(parent, [Finding(
                kind="hypothesis", key=parent.id,
                value={"hypothesis_id": "h001", "claim": "candidate branch"})])
            self.assertEqual(again, [])


class EventMapperTests(unittest.TestCase):
    def test_claim_action_release_updates_old_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = TaskStore(root / "tasks.jsonl")
            task = store.add("test", "detail")
            mapper = EventMapper(root, 1000.0)

            def ev(kind, **kw):
                base = dict(kind=kind, worker="A", task=task.id, seconds=0.0,
                            key=task.id, value=None)
                base.update(kw)
                return SimpleNamespace(**base)

            mapper.feed(ev("claim", seconds=1.0))
            running = store.get(task.id)
            self.assertEqual(running.status, "running")
            self.assertEqual(running.started_at, 1001.0)
            mapper.feed(ev("action", seconds=2.0, value={"call": {"name": "read_file"}}))
            mapper.feed(ev("action", seconds=3.0, value={"done": True, "answer": "done!"}))
            mapper.feed(ev("release", seconds=4.0))
            finished = store.get(task.id)
            self.assertEqual(finished.status, "done")
            self.assertEqual(finished.started_at, 1001.0)
            self.assertEqual(finished.ended_at, 1004.0)
            self.assertEqual(finished.result, "done!")

            task2 = store.add("fail", "detail")
            mapper.feed(SimpleNamespace(kind="claim", worker="B", task=task2.id,
                                        seconds=5.0, key=task2.id, value=True))
            mapper.feed(SimpleNamespace(kind="failure", worker="B", task=task2.id,
                                        seconds=6.0, key="failure",
                                        value={"reason": "tool failed"}))
            failed = store.get(task2.id)
            self.assertEqual(failed.status, "failed")
            self.assertIn("tool failed", failed.result)

            task3 = store.add("produce", "detail")
            mapper.feed(SimpleNamespace(kind="claim", worker="C", task=task3.id,
                                        seconds=7.0, key=task3.id, value=True))
            mapper.feed(SimpleNamespace(kind="fact", worker="C", task=task3.id,
                                        seconds=7.5, key="f009", value={"kind": "note"}))
            mapper.feed(SimpleNamespace(kind="release", worker="C", task=task3.id,
                                        seconds=8.0, key=task3.id, value=False))
            self.assertEqual(store.get(task3.id).produced, ["f009"])


class GoalToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_declare_goal_writes_goal_state_only_with_valid_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="user_txt", goal_state={})
            board = Board(root / "board.jsonl")
            board.add("flag", "user flag: " + USER_FLAG, source="test")
            tools, policies = build_capricorn_tools(root)
            registry = ToolRegistry(tools, policies)
            bad = await registry.execute("executor", ToolCall(
                name="graph_declare_goal",
                arguments={"flag": USER_FLAG, "flag_kind": "root", "evidence_fact": "f001"},
            ))
            self.assertIn('"ok": false', str(bad.value).lower())
            good = await registry.execute("executor", ToolCall(
                name="graph_declare_goal",
                arguments={"flag": USER_FLAG, "flag_kind": "user", "evidence_fact": "f001",
                           "declared_by": "A"},
            ))
            self.assertIn('"ok": true', str(good.value).lower())
            goal = json.loads((root / "goal.json").read_text(encoding="utf-8"))
            self.assertTrue(goal["achieved"])
            self.assertEqual(goal["flag_kind"], "user")
            self.assertEqual(goal["decided_by"], "agent")


class FakeRuntimeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.messages = []

    def chat(self, messages, **kwargs):
        self.messages.append(messages)
        content = self.replies.pop(0) if self.replies else json.dumps({"done": True})
        return SimpleNamespace(
            message={"role": "assistant", "content": content},
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, cached_tokens=0,
                                  reasoning_tokens=0, total=15),
            reasoning="",
        )


class RunnerSmokeTests(unittest.IsolatedAsyncioTestCase):
    async def test_runner_full_loop_note_goal_tool_and_result_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = SimpleNamespace(
                target="192.0.2.10", goal="user flag", work=str(root), agents=1,
                minutes=0.5, model="fake", base_url="http://invalid", no_preflight=True,
                preflight_timeout=1.0, total_tokens=100000, worker_tokens=50000,
                total_steps=20, worker_steps=10, max_tokens=4000, session_seconds=30.0,
            )
            note = {"call": {"name": "note", "arguments": {
                "kind": "flag", "content": "user flag: " + USER_FLAG,
                "status": "accepted"}}}
            declare = {"call": {"name": "graph_declare_goal", "arguments": {
                "flag": USER_FLAG, "flag_kind": "user", "evidence_fact": "f001",
                "declared_by": "A"}}}
            llm = FakeRuntimeLLM([json.dumps(note), json.dumps(declare)])
            rc = await run_fenliu(args, llm=llm)
            self.assertEqual(rc, 0)
            self.assertTrue((root / "result.json").exists())
            self.assertTrue((root / "core_run.json").exists())
            self.assertTrue((root / "goal.json").exists())
            goal = json.loads((root / "goal.json").read_text(encoding="utf-8"))
            self.assertTrue(goal["achieved"])
            result = json.loads((root / "result.json").read_text(encoding="utf-8"))
            self.assertTrue(result["flag"])
            self.assertEqual(result["agents"], ["A"])
            self.assertIn("t001", (root / "tasks.jsonl").read_text(encoding="utf-8"))


class GraphIntentMaterializerTests(unittest.IsolatedAsyncioTestCase):
    async def test_pending_intent_is_materialized_once_with_same_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="root_txt", goal_state={})
            board = Board(root / "board.jsonl")
            board.add("host", "target host", source="test")
            from agentlab.reasoning_graph import ReasoningGraph
            graph = ReasoningGraph(root)
            res = graph.propose_intent("agent", "读取公开配置", "检查目标配置",
                                       from_facts=["f001"])
            self.assertTrue(res["ok"], res)
            iid = res["intent"]
            source = CapricornTaskSource(root, roles={"executor"})
            made = await source.discover(source.initial_task("192.0.2.10", "goal"), ())
            self.assertEqual([t.id for t in made], [iid])
            self.assertEqual(made[0].payload["kind"], "intent")
            again = await source.discover(source.initial_task("192.0.2.10", "goal"), ())
            self.assertEqual(again, [])

    async def test_graph_intent_tool_returns_intent_finding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="root_txt", goal_state={})
            tools, policies = build_capricorn_tools(root)
            registry = ToolRegistry(tools, policies)
            obs = await registry.execute("executor", ToolCall(name="graph_propose_intent", arguments={
                "title": "读取公开配置", "detail": "检查目标配置", "from_facts": []}))
            self.assertEqual(obs.findings[0].key, "intent_proposed")
            data = json.loads(obs.value)
            self.assertTrue(data["ok"])
            self.assertTrue(data["intent"].startswith("t"))


class DispositionToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_report_disposition_commits_graph_and_marks_intent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="root_txt", goal_state={})
            Board(root / "board.jsonl").add("host", "observed host", source="test")
            source = CapricornTaskSource(root, roles={"executor"})
            parent = source.initial_task("192.0.2.10", "root flag")
            tools, policies = build_capricorn_tools(root)
            registry = ToolRegistry(tools, policies)
            obs = await registry.execute("executor", ToolCall(name="report_disposition", arguments={
                "kind": "propose", "reason": "observed host supports a newer direction",
                "evidence_fact_ids": ["f001"], "worker": "A", "intent_id": parent.id,
                "proposed_hypotheses": [{
                    "claim": "host has a hidden route", "class": "other", "basis": ["f001"],
                    "consumer": "worker", "expected_channel": "response",
                    "expected_match": "marker", "test_plan": "one bounded check",
                    "success_criteria": "observed marker", "kill_criteria": "timeout or no marker",
                }],
                "proposed_intents": [{
                    "title": "one bounded follow-up", "detail": "check the hidden route",
                    "from_facts": ["f001"], "hypothesis": "h001",
                }],
                "blockage": {"blocked_by": "resource", "reason": "wordlist absent",
                             "missing_resources": [{"resource": "wordlist",
                                                    "path": "/usr/share/wordlists/rockyou.txt"}]},
            }))
            self.assertEqual(obs.findings[0].key, "disposition")
            data = json.loads(obs.value)
            self.assertTrue(data["ok"], data)
            old = TaskStore(root / "tasks.jsonl").get(parent.id)
            self.assertEqual(old.disposition, "propose")
            self.assertTrue(old.requires_disposition)
            self.assertIn("h001", (root / "hypotheses.jsonl").read_text(encoding="utf-8"))
            self.assertIn("t002", (root / "tasks.jsonl").read_text(encoding="utf-8"))
            dispositions = (root / "dispositions.jsonl").read_text(encoding="utf-8")
            self.assertIn("wordlist absent", dispositions)

    async def test_duplicate_of_reuses_canonical_and_rewrites_intent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="root_txt", goal_state={})
            Board(root / "board.jsonl").add("host", "observed host", source="test")
            from agentlab.reasoning_graph import ReasoningGraph
            g = ReasoningGraph(root)
            out = g.propose_hypothesis("A", "existing hypothesis", target="192.0.2.10",
                klass="other", basis=["f001"], consumer="worker", test_plan="check",
                expected_channel="response", expected_match="marker",
                success_criteria="observed", kill_criteria="timeout")
            self.assertTrue(out["ok"], out)
            hid = out["hypothesis"]
            source = CapricornTaskSource(root, roles={"executor"})
            parent = source.initial_task("192.0.2.10", "root flag")
            tools, policies = build_capricorn_tools(root)
            registry = ToolRegistry(tools, policies)
            obs = await registry.execute("executor", ToolCall(name="report_disposition", arguments={
                "kind": "propose", "reason": "paraphrase", "evidence_fact_ids": ["f001"],
                "worker": "A", "intent_id": parent.id,
                "proposed_hypotheses": [{
                    "local_id": "new-1", "claim": "same thing said differently",
                    "duplicate_of": hid, "basis": ["f001"], "class": "other",
                    "consumer": "worker", "test_plan": "check", "expected_channel": "response",
                    "expected_match": "marker", "success_criteria": "observed",
                    "kill_criteria": "timeout",
                }],
                "proposed_intents": [{
                    "title": "follow-up", "detail": "check", "from_facts": ["f001"],
                    "hypothesis": "new-1",
                }],
            }))
            data = json.loads(obs.value)
            self.assertTrue(data["ok"], data)
            self.assertEqual(data["resolved_hypotheses"]["new-1"], hid)
            self.assertEqual(len(ReasoningGraph(root).hypotheses.all()), 1)
            self.assertIn("hypothesis_proposals.jsonl", [p.name for p in root.iterdir()])
            self.assertIn("hypothesis_relations.jsonl", [p.name for p in root.iterdir()])


class ReleaseDispositionTests(unittest.TestCase):
    def test_release_without_disposition_does_not_resolve(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = TaskStore(root / "tasks.jsonl")
            t = store.add("intent", "detail")
            t.requires_disposition = True
            t.worker = "A"
            t.status = "running"
            store.update(t)
            mapper = EventMapper(root, started_at=100.0)
            mapper.feed(SimpleNamespace(kind="release", worker="A", task=t.id,
                                        seconds=1.0, value=False))
            t2 = store.get(t.id)
            self.assertEqual(t2.status, "failed")
            self.assertIn("disposition", t2.result)


if __name__ == "__main__":
    unittest.main()
