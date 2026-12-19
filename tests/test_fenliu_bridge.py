import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agentlab.fenliu import (
    CapricornEnvironment,
    CapricornGoalEvaluator,
    build_capricorn_goal,
    build_capricorn_snapshot,
    build_capricorn_tools,
    CapricornEnvironment,
    CapricornModel,
    export_run_result,
    FindingBridge,
    HypothesisBridge,
)
from engine.runtime import (
    AgentRuntime, AgentSpec, Decision, Finding, Limits, ReadOnlySnapshot, Snapshot, Task, ToolCall,
)
from engine.runtime.goals import _freeze

from agentlab.board import Board
from engine.runtime.tools import ToolRegistry

USER_FLAG = "0123456789abcdef0123456789abcdef"
ROOT_FLAG = "fedcba9876543210fedcba9876543210"


def write_json(path: Path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def write_jsonl(path: Path, rows):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")


def make_world(root: Path, *, target_kind="user_txt", goal_state=None, facts=None, flag=""):
    write_json(root / "target.json", {
        "kind": target_kind,
        "text": "root flag" if target_kind == "root_txt" else "user flag",
        "patterns": [r"\b[0-9a-f]{32}\b"],
        "decode_url": False,
    })
    write_json(root / "run.json", {
        "target": "192.0.2.10",
        "goal": goal_state or {},
        "finished": True,
        "reason": "bridge test",
        "elapsed_s": 12.5,
        "preflight": {"ok": True, "open_ports": 2},
    })
    (root / "result.json").write_text(json.dumps({
        "goal": "root flag" if target_kind == "root_txt" else "user flag",
        "flag": (goal_state or {}).get("flag", ""),
        "flag_kind": (goal_state or {}).get("flag_kind", ""),
        "decided_by": (goal_state or {}).get("decided_by", ""),
        "goal_state": goal_state or {},
    }, ensure_ascii=False), encoding="utf-8")
    (root / "goal.json").write_text(json.dumps(goal_state or {}, ensure_ascii=False), encoding="utf-8")
    write_jsonl(root / "board.jsonl", facts or [])
    write_jsonl(root / "tasks.jsonl", [
        {"id": "t001", "title": "test", "status": "done", "worker": "A", "created": 1.0},
    ])
    write_jsonl(root / "hypotheses.jsonl", [
        {"id": "h001", "claim": "test", "status": "running", "created": 1.0},
    ])
    write_jsonl(root / "assets.jsonl", [
        {"op": "node", "id": "a001", "kind": "host", "name": "192.0.2.10"},
    ])
    if flag:
        (root / "flag.txt").write_text(flag, encoding="utf-8")


def frozen_snapshot(env):
    raw = env.snapshot()
    return ReadOnlySnapshot(_freeze(raw.state), _freeze(raw.evidence))


class BridgeEnvironmentTests(unittest.TestCase):
    def test_snapshot_reads_shared_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, goal_state={
                "achieved": True, "flag": USER_FLAG, "flag_kind": "user",
                "decided_by": "system_fallback",
            }, facts=[{"id": "f001", "kind": "host", "content": "192.0.2.10"}], flag=USER_FLAG)
            data = build_capricorn_snapshot(root)
            self.assertEqual(data["state"]["target"], "192.0.2.10")
            self.assertEqual(data["state"]["counts"]["facts"], 1)
            self.assertEqual(data["evidence"]["target_spec"]["kind"], "user_txt")
            self.assertEqual(data["evidence"]["facts"][0]["id"], "f001")
            json.dumps(data)  # must be JSON-only
            snap = CapricornEnvironment(root).snapshot()
            self.assertIsInstance(snap, Snapshot)
            self.assertEqual(snap.evidence["flag_file"], USER_FLAG)

    def test_missing_files_are_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap = CapricornEnvironment(Path(tmp)).snapshot()
            self.assertEqual(snap.state["counts"]["facts"], 0)
            self.assertEqual(snap.evidence["target_spec"], {})


class BridgeGoalTests(unittest.TestCase):
    def test_user_fallback_passes_for_user_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            goal = {"achieved": True, "flag": USER_FLAG, "flag_kind": "user",
                    "decided_by": "system_fallback"}
            make_world(root, target_kind="user_txt", goal_state=goal)
            verdict = CapricornGoalEvaluator().evaluate(
                build_capricorn_goal(root), frozen_snapshot(CapricornEnvironment(root)))
            self.assertEqual(verdict.status, "passed")

    def test_user_flag_does_not_pass_root_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            goal = {"achieved": True, "flag": USER_FLAG, "flag_kind": "user",
                    "decided_by": "system_fallback"}
            make_world(root, target_kind="root_txt", goal_state=goal)
            verdict = CapricornGoalEvaluator().evaluate(
                build_capricorn_goal(root), frozen_snapshot(CapricornEnvironment(root)))
            self.assertEqual(verdict.status, "partial")
            self.assertIn("root", verdict.reason)

    def test_agent_claim_with_evidence_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            facts = [{"id": "f001", "kind": "flag", "content": f"user flag: {USER_FLAG}"}]
            goal = {"achieved": True, "flag": USER_FLAG, "flag_kind": "user",
                    "decided_by": "agent", "evidence_fact": "f001"}
            make_world(root, target_kind="user_txt", goal_state=goal, facts=facts)
            verdict = CapricornGoalEvaluator().evaluate(
                build_capricorn_goal(root), frozen_snapshot(CapricornEnvironment(root)))
            self.assertEqual(verdict.status, "passed")

    def test_agent_claim_without_evidence_does_not_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            goal = {"achieved": True, "flag": USER_FLAG, "flag_kind": "user",
                    "decided_by": "agent"}
            make_world(root, target_kind="user_txt", goal_state=goal)
            verdict = CapricornGoalEvaluator().evaluate(
                build_capricorn_goal(root), frozen_snapshot(CapricornEnvironment(root)))
            self.assertEqual(verdict.status, "partial")

    def test_agent_claim_with_wrong_evidence_does_not_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            facts = [{"id": "f001", "kind": "note", "content": "no flag here"}]
            goal = {"achieved": True, "flag": USER_FLAG, "flag_kind": "user",
                    "decided_by": "agent", "evidence_fact": "f001"}
            make_world(root, target_kind="user_txt", goal_state=goal, facts=facts)
            verdict = CapricornGoalEvaluator().evaluate(
                build_capricorn_goal(root), frozen_snapshot(CapricornEnvironment(root)))
            self.assertEqual(verdict.status, "partial")

    def test_missing_flag_is_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="user_txt", goal_state={"achieved": False})
            verdict = CapricornGoalEvaluator().evaluate(
                build_capricorn_goal(root), frozen_snapshot(CapricornEnvironment(root)))
            self.assertEqual(verdict.status, "partial")


class BridgeToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_tool_permissions_and_note_finding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "hello.txt").write_text("hello bridge", encoding="utf-8")
            tools, policies = build_capricorn_tools(root)
            registry = ToolRegistry(tools, policies)

            read = await registry.execute(
                "researcher", ToolCall(name="read_file",
                                       arguments={"path": "hello.txt", "timeout": 5}))
            self.assertIn("hello bridge", str(read.value))

            with self.assertRaises(PermissionError):
                await registry.execute(
                    "researcher", ToolCall(name="write_file",
                                           arguments={"path": "x.txt", "content": "x"}))

            write = await registry.execute(
                "executor", ToolCall(name="write_file",
                                     arguments={"path": "x.txt", "content": "written"}))
            self.assertIn("x.txt", str(write.value))
            self.assertEqual((root / "x.txt").read_text(encoding="utf-8"), "written")

            with self.assertRaises(PermissionError):
                await registry.execute(
                    "verifier", ToolCall(name="write_file",
                                         arguments={"path": "y.txt", "content": "y"}))

            noted = await registry.execute(
                "executor", ToolCall(name="note", arguments={
                    "kind": "note", "content": "a bridge fact", "status": "candidate",
                }))
            self.assertTrue(noted.findings)
            self.assertEqual(noted.findings[0].kind, "fact")
            self.assertIn("a bridge fact", (root / "board.jsonl").read_text(encoding="utf-8"))


class BridgeExportTests(unittest.TestCase):
    def test_export_writes_separate_namespace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = SimpleNamespace(model_dump=lambda mode="json": {
                "schema_version": "1.1", "success": True, "reason": "ok",
                "final": {"status": "passed"}, "usage": {"tokens": 1},
                "workers": [], "events": [{"seq": 1, "kind": "stop"}],
            })
            summary = export_run_result(root, fake)
            self.assertEqual(summary["events"], 1)
            self.assertTrue((root / "core_run.json").exists())
            self.assertTrue((root / "core_events.jsonl").exists())
            self.assertFalse((root / "result.json").exists())


class BridgeRuntimeSmokeTests(unittest.IsolatedAsyncioTestCase):
    async def test_runtime_runs_real_tool_and_goal_evaluator(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="user_txt", goal_state={})
            env = CapricornEnvironment(root)
            goal = build_capricorn_goal(root)
            tools, policies = build_capricorn_tools(root)

            class Model:
                async def decide(self, ctx):
                    if not ctx.history:
                        return Decision(tokens=1, call=ToolCall(name="write_file", arguments={
                            "path": "goal.json",
                            "content": json.dumps({
                                "achieved": True, "flag": USER_FLAG,
                                "flag_kind": "user", "decided_by": "system_fallback",
                            }),
                        }))
                    return Decision(tokens=1, done=True)

            runtime = AgentRuntime(
                environment=env, goals=[goal], evaluator=CapricornGoalEvaluator(),
                tools=tools, policies=policies,
                budget=Limits(tokens=100, steps=5, seconds=30),
            )
            worker = AgentSpec(
                name="w1", role="executor", model=Model(),
                limits=Limits(tokens=100, steps=5, seconds=30), max_tokens=50,
            )
            result = await runtime.run([worker], [Task(id="t1", roles=frozenset({"executor"}))])
            self.assertTrue(result.success)
            self.assertEqual(result.final.status, "passed")
            self.assertTrue(any(e.kind == "tool_call" for e in result.events))
            self.assertTrue(any(e.kind == "observation" for e in result.events))
            self.assertIn(USER_FLAG, (root / "goal.json").read_text(encoding="utf-8"))


class BridgeHypothesisTests(unittest.TestCase):
    def test_full_hypothesis_propose_update_and_dedupe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bridge = HypothesisBridge(root, target="192.0.2.10")
            bridge.graph.board.add("host", "target host", source="test")
            payload = {
                "claim": "the form is consumed by a browser",
                "class": "consumer_verification",
                "basis": ["f001"],
                "consumer": "browser bot",
                "test_plan": "submit a marker and wait for callback",
                "expected_channel": "http callback",
                "expected_match": "marker",
                "window_s": 60,
                "success_criteria": "callback observed",
                "kill_criteria": "no callback within window",
                "preconditions": ["form reachable"],
            }
            out = bridge.handle_decision_hypothesis("researcher", json.dumps(payload))
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["hypothesis"], "h001")
            record = bridge.graph.hypotheses.get("h001")
            self.assertEqual(record.status, "proposed")
            self.assertEqual(record.basis, ["f001"])
            self.assertEqual(record.consumer, "browser bot")

            dup = bridge.handle_hypothesis("executor", payload)
            self.assertFalse(dup["ok"])
            self.assertIn("已有同题猜想", dup["error"])

            update = bridge.handle_hypothesis("researcher", {
                "hypothesis_id": "h001", "status": "confirmed",
                "evidence": ["f001"], "note": "callback observed",
            })
            self.assertTrue(update["ok"], update)
            self.assertEqual(bridge.graph.hypotheses.get("h001").status, "confirmed")
            self.assertIn("h001", (root / "hypotheses.jsonl").read_text(encoding="utf-8"))

    def test_incomplete_or_plain_string_hypothesis_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = HypothesisBridge(Path(tmp))
            bad = bridge.handle_decision_hypothesis("researcher", "maybe the form is xss")
            self.assertFalse(bad["ok"])
            self.assertIn("结构化 JSON", bad["error"])
            partial = bridge.handle_hypothesis("researcher", {"claim": "only a claim"})
            self.assertFalse(partial["ok"])
            self.assertEqual(bridge.graph.hypotheses.all(), [])

    def test_finding_fact_write_and_existing_key_dedupe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bridge = HypothesisBridge(root)
            created = bridge.handle(Finding(kind="fact", key="new-fact", value={
                "kind": "note", "content": "hello from core", "status": "candidate",
            }), worker="researcher", task_id="t009")
            self.assertTrue(created["ok"], created)
            self.assertEqual(created["fact"], "f001")
            fact = bridge.graph.board.get("f001")
            self.assertEqual(fact.content, "hello from core")
            self.assertEqual(fact.produced_by, "t009")

            existing = bridge.handle(Finding(kind="fact", key="f001", value={
                "kind": "note", "content": "must not duplicate",
            }), worker="researcher")
            self.assertTrue(existing["ok"])
            self.assertTrue(existing.get("existing"))
            self.assertEqual(len(bridge.graph.board.all()), 1)

    def test_finding_hypothesis_is_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = HypothesisBridge(Path(tmp), target="192.0.2.10")
            bridge.graph.board.add("vuln", "candidate issue", source="test")
            payload = {
                "claim": "candidate issue can be triggered",
                "class": "other", "basis": ["f001"], "consumer": "app",
                "test_plan": "send probe", "expected_channel": "http response",
                "expected_match": "marker", "success_criteria": "marker appears",
                "kill_criteria": "no marker",
            }
            result = bridge.handle(Finding(kind="hypothesis", key="task-x", value=payload),
                                   worker="executor", task_id="t002")
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["hypothesis"], "h001")


class BridgeModelTests(unittest.IsolatedAsyncioTestCase):
    async def test_decision_call_uses_tool_and_token_usage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="user_txt", goal_state={})
            llm = FakeLLM([json.dumps({"call": {"name": "read_file", "arguments": {"path": "x"}}})])
            model = CapricornModel(llm, root, target="192.0.2.10")
            ctx = make_context(root)
            decision = await model.decide(ctx)
            self.assertEqual(decision.call.name, "read_file")
            self.assertEqual(decision.call.arguments, {"path": "x"})
            self.assertEqual(decision.tokens, 17)
            self.assertIn("read_file", llm.messages[-1][1]["content"])

    async def test_decision_plain_text_falls_back_to_done(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="user_txt", goal_state={})
            llm = FakeLLM(["I am stuck."])
            model = CapricornModel(llm, root, target="192.0.2.10")
            decision = await model.decide(make_context(root))
            self.assertTrue(decision.done)
            self.assertIsNone(decision.call)

    async def test_structured_hypothesis_is_written_to_real_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="user_txt", goal_state={})
            Board(root / "board.jsonl").add("host", "target host", source="test")
            payload = {
                "call": {"name": "read_file", "arguments": {"path": "x"}},
                "hypothesis": {
                    "claim": "the form is consumed by a browser",
                    "class": "consumer_verification",
                    "basis": ["f001"], "consumer": "browser bot",
                    "test_plan": "submit marker and wait for callback",
                    "expected_channel": "http callback", "expected_match": "marker",
                    "success_criteria": "callback observed", "kill_criteria": "no callback",
                },
            }
            llm = FakeLLM([json.dumps(payload)])
            model = CapricornModel(llm, root, target="192.0.2.10")
            decision = await model.decide(make_context(root))
            self.assertEqual(decision.call.name, "read_file")
            self.assertIsNotNone(decision.hypothesis)
            self.assertIn("h001", (root / "hypotheses.jsonl").read_text(encoding="utf-8"))
            self.assertIn("browser bot", (root / "hypotheses.jsonl").read_text(encoding="utf-8"))

    async def test_invalid_hypothesis_is_rejected_and_fed_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="user_txt", goal_state={})
            llm = FakeLLM([json.dumps({"done": True, "answer": "x", "hypothesis": "plain text"}),
                           json.dumps({"done": True, "answer": "x"})])
            model = CapricornModel(llm, root, target="192.0.2.10")
            first = await model.decide(make_context(root))
            self.assertIsNone(first.hypothesis)
            self.assertEqual(len(model.findings.graph.hypotheses.all()), 1)
            self.assertNotIn("plain text", (root / "hypotheses.jsonl").read_text(encoding="utf-8"))
            await model.decide(make_context(root))
            self.assertIn("结构化 JSON", llm.messages[-1][1]["content"])


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.messages = []

    def chat(self, messages, **kwargs):
        self.messages.append(messages)
        content = self.replies.pop(0) if self.replies else "{}"
        return SimpleNamespace(
            message={"role": "assistant", "content": content},
            usage=SimpleNamespace(total=17),
            reasoning="",
        )


def make_context(root):
    env = CapricornEnvironment(root)
    snap = env.snapshot()
    return SimpleNamespace(
        worker="w1", role="researcher",
        task=Task(id="t1", roles=frozenset({"researcher"})),
        goal=SimpleNamespace(description="user flag"),
        snapshot=snap,
        tools=[SimpleNamespace(name="read_file", risk="read", parameters={"type": "object"},
                               allowed_roles=frozenset({"researcher"}),
                               capability="investigate")],
        history=[], shared=[], token_limit=100,
    )


class BridgeModelNormalizationTests(unittest.IsolatedAsyncioTestCase):
    async def test_extra_and_numeric_string_args_are_normalized(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="user_txt", goal_state={})
            ctx = make_context(root)
            ctx.tools = [SimpleNamespace(
                name="read_file", risk="read",
                parameters={"type": "object", "required": ["path"], "properties": {
                    "path": {"type": "string"}, "timeout": {"type": "integer"}}},
                allowed_roles=frozenset({"researcher"}), capability="investigate")]
            llm = FakeLLM([json.dumps({"call": {"name": "read_file", "arguments": {
                "path": "x", "timeout": "5", "extra": "ignored"}}})])
            model = CapricornModel(llm, root, target="192.0.2.10")
            decision = await model.decide(ctx)
            self.assertEqual(decision.call.name, "read_file")
            self.assertEqual(decision.call.arguments, {"path": "x", "timeout": 5})

    async def test_invalid_arguments_end_task_instead_of_failing_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="user_txt", goal_state={})
            ctx = make_context(root)
            ctx.tools = [SimpleNamespace(
                name="read_file", risk="read",
                parameters={"type": "object", "required": ["path"],
                            "properties": {"path": {"type": "string"}}},
                allowed_roles=frozenset({"researcher"}), capability="investigate")]
            llm = FakeLLM([json.dumps({"call": {"name": "read_file", "arguments": {}}})])
            model = CapricornModel(llm, root, target="192.0.2.10")
            decision = await model.decide(ctx)
            self.assertTrue(decision.done)
            self.assertIsNone(decision.call)
            self.assertIn("bridge_invalid_calls.jsonl", [p.name for p in root.iterdir()])
            self.assertIn("参数无效", "\n".join(model._feedback.get("w1", [])))


class BridgeModelInitialPlanTests(unittest.IsolatedAsyncioTestCase):
    async def test_initial_task_forces_plan_recon_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="root_txt", goal_state={})
            ctx = make_context(root)
            ctx.task = Task(id="t001", payload={"kind": "initial", "title": "recon"})
            ctx.tools = [SimpleNamespace(name="plan_recon", risk="write",
                                         parameters={"type": "object"},
                                         allowed_roles=frozenset({"researcher"}),
                                         capability="execute")]
            llm = FakeLLM(["I will start with reconnaissance."])
            model = CapricornModel(llm, root, target="192.0.2.10")
            decision = await model.decide(ctx)
            self.assertEqual(decision.call.name, "plan_recon")
            tasks = decision.call.arguments["tasks"]
            titles = [t["title"] for t in tasks]
            self.assertIn("TCP 全端口扫描", titles)
            self.assertIn("UDP top ports 扫描", titles)
            self.assertIn("服务版本与默认脚本", titles)


class BridgeModelNoOutputTests(unittest.IsolatedAsyncioTestCase):
    async def test_done_without_fact_forces_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="root_txt", goal_state={})
            ctx = make_context(root)
            ctx.task = Task(id="t002", payload={"kind": "tcp_scan", "title": "TCP 全端口扫描"})
            ctx.tools = [SimpleNamespace(name="note", risk="write",
                                         parameters={"type": "object"},
                                         allowed_roles=frozenset({"executor"}),
                                         capability="execute")]
            llm = FakeLLM([json.dumps({"done": True, "answer": "开放 21/80/65507"})])
            model = CapricornModel(llm, root, target="192.0.2.10")
            decision = await model.decide(ctx)
            self.assertEqual(decision.call.name, "note")
            self.assertIn("开放 21/80/65507", decision.call.arguments["content"])
            self.assertFalse(decision.done)

    async def test_invalid_call_forces_note_when_note_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_world(root, target_kind="root_txt", goal_state={})
            ctx = make_context(root)
            ctx.task = Task(id="t002", payload={"kind": "tcp_scan", "title": "TCP 全端口扫描"})
            ctx.tools = [
                SimpleNamespace(name="read_file", risk="read",
                                parameters={"type": "object", "required": ["path"],
                                            "properties": {"path": {"type": "string"}}},
                                allowed_roles=frozenset({"executor"}), capability="investigate"),
                SimpleNamespace(name="note", risk="write",
                                parameters={"type": "object", "required": ["kind", "content"],
                                            "properties": {"kind": {"type": "string"},
                                                           "content": {"type": "string"}}},
                                allowed_roles=frozenset({"executor"}), capability="execute"),
            ]
            llm = FakeLLM([json.dumps({"call": {"name": "read_file", "arguments": {}}})])
            model = CapricornModel(llm, root, target="192.0.2.10")
            decision = await model.decide(ctx)
            self.assertEqual(decision.call.name, "note")


if __name__ == "__main__":
    unittest.main()
