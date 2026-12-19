import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentlab.llm import Reply, Usage
from agentlab.loop import Agent
from agentlab.reasoning_agents import _add_graph_tools, _require_intent_for_work
from agentlab.reasoning_graph import ReasoningGraph
from agentlab.tools import board_registry


class FakeLLM:
    model = "fake"

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def chat(self, messages, tools=None):
        self.requests.append({"messages": list(messages), "tools": tools})
        if not self.replies:
            raise AssertionError("FakeLLM 的脚本用完了")
        return self.replies.pop(0)


def _reply(name, args):
    return Reply(
        message={"role": "assistant", "content": "", "tool_calls": [{
            "id": "call_" + name, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
        }]},
        usage=Usage(prompt_tokens=10, completion_tokens=5),
        reasoning="",
    )


class ReasoningAgentIntegrationTest(unittest.TestCase):
    def test_work_tools_require_claimed_intent(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = pathlib.Path(tmp.name)
        graph = ReasoningGraph(work, target="10.10.10.5", goal="user flag")
        reg = board_registry(work, graph.board, task_id=lambda: graph.active_intent_id("A"))
        _add_graph_tools(reg, graph, "A")
        _require_intent_for_work(reg, graph, "A")
        out = reg.get("run_shell").call({"command": "echo should-not-run"})
        self.assertIn("未认领意图", out)
        out_web = reg.get("web_enum").call({"url": "http://127.0.0.1/"})
        self.assertIn("未认领意图", out_web)
        self.assertEqual(graph.board.all(), [])
        graph.read_snapshot("A")
        self.assertTrue(graph.claim_intent("A", "端口扫描", "", [])["ok"])
        out2 = reg.get("note").call({"kind": "service", "content": "22/tcp 开放"})
        self.assertIn("已记入黑板", out2)
        self.assertEqual(graph.board.all()[-1].produced_by, "t001")

    def test_checkpoint_conclude_message_and_allowed_tool(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = pathlib.Path(tmp.name)
        graph = ReasoningGraph(work, target="10.10.10.5", goal="user flag")
        replies = [
            _reply("graph_close_intent", {"intent_id": "t999", "result": "x"}),
            _reply("finish", {"answer": "ok"}),
        ]
        llm = FakeLLM(replies)
        reg = board_registry(work, graph.board, task_id="")
        _add_graph_tools(reg, graph, "A")
        agent = Agent(llm, reg, max_steps=5, trace_dir=None, board=graph.board,
                      task_id="A", deadline_s=-1, deadline_conclude=True,
                      conclude_message="CHECKPOINT-X",
                      conclude_allow=("note", "finish", "graph_close_intent"))
        result = agent.run("go")
        self.assertTrue(result.finished)
        self.assertEqual(result.steps[0].tool, "graph_close_intent")
        self.assertIn("CHECKPOINT-X", str(llm.requests[0]["messages"][-1]["content"]))

    def test_agent_claims_intent_writes_fact_and_closes(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = pathlib.Path(tmp.name)
        graph = ReasoningGraph(work, target="10.10.10.5", goal="user flag")

        replies = [
            _reply("graph_read", {"limit": 20}),
            _reply("graph_claim_intent", {"title": "端口扫描", "detail": "nmap 全端口", "from_facts": ""}),
            _reply("note", {"kind": "service", "content": "22/tcp OpenSSH",
                            "status": "accepted"}),
            _reply("graph_close_intent", {"intent_id": "t001", "result": "开放 22/tcp",
                                          "verdict": "inconclusive"}),
            _reply("finish", {"answer": "本轮结束"}),
        ]
        llm = FakeLLM(replies)
        reg = board_registry(work, graph.board,
                             task_id=lambda: graph.active_intent_id("A"))
        _add_graph_tools(reg, graph, "A")
        agent = Agent(llm, reg, max_steps=10, trace_dir=None, board=graph.board, task_id="A-s01")
        result = agent.run("go")

        self.assertTrue(result.finished)
        self.assertTrue(all(r["tools"] is not None for r in llm.requests))
        tool_names = {t["function"]["name"] for r in llm.requests for t in (r["tools"] or [])}
        self.assertTrue({"graph_read", "graph_claim_intent", "graph_close_intent"} <= tool_names)

        tasks = graph.store.all()
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].status, "done")
        facts = graph.board.all()
        self.assertEqual(len(facts), 1)
        self.assertEqual(facts[0].produced_by, "t001")
        self.assertEqual(tasks[0].produced, [facts[0].id])
        self.assertEqual(graph.active_intent_id("A"), "")


if __name__ == "__main__":
    unittest.main()
