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
    export_run_result,
)
from engine.runtime import (
    AgentRuntime, AgentSpec, Decision, Limits, ReadOnlySnapshot, Snapshot, Task, ToolCall,
)
from engine.runtime.goals import _freeze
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
                "researcher", ToolCall(name="read_file", arguments={"path": "hello.txt"}))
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


if __name__ == "__main__":
    unittest.main()
