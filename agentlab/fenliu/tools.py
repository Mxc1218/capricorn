"""Tool adapter for the Capricorn work directory.

Only metadata, permissions and generic tool protocol are adapted here.  Real
Capricorn tools are expected to be replaced/extended as the bridge grows.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Any

from .core import ensure_core, log_bridge_error

ensure_core()

from engine.runtime import Capability, Finding, Observation, RolePolicy  # noqa: E402

from agentlab.board import Board  # noqa: E402
from agentlab.tools import Tool as CapricornTool  # noqa: E402
from agentlab.tools import board_registry  # noqa: E402

ROLES = ("researcher", "executor", "verifier")


def _clean_arguments(parameters: dict, arguments: dict[str, Any]) -> dict[str, Any]:
    props = (parameters or {}).get("properties") or {}
    if not isinstance(arguments, dict):
        return {}
    if not props:
        return dict(arguments)
    return {k: v for k, v in arguments.items() if k in props}


class CapricornToolAdapter:
    """Adapt a synchronous Capricorn tool to the async generic Tool protocol."""

    def __init__(self, tool: CapricornTool, risk: str, workdir: Path | None = None):
        self.name = tool.name
        self.description = tool.description
        self.parameters = tool.parameters
        self.risk = risk
        self.allowed_roles = frozenset(ROLES)
        self.capability = (Capability.INVESTIGATE.value if risk == "read"
                           else Capability.EXECUTE.value)
        self._tool = tool
        self._workdir = workdir

    async def execute(self, arguments: dict[str, Any]) -> Observation:
        try:
            value = await asyncio.to_thread(
                self._tool.call, _clean_arguments(self.parameters, dict(arguments)))
        except Exception as exc:
            log_bridge_error(self._workdir, "tool:" + self.name, exc)
            raise
        findings: list[Finding] = []
        if self.name == "note":
            match = re.search(r"已记入黑板\s+(f\d+)", str(value))
            if match:
                findings.append(Finding(
                    kind="fact", key=match.group(1),
                    value={
                        "kind": arguments.get("kind", "note"),
                        "content": arguments.get("content", ""),
                        "refs": arguments.get("refs", ""),
                        "status": arguments.get("status", "unverified"),
                    },
                ))
        return Observation(value=value, findings=findings)


class CapricornFunctionTool:
    """Small adapter for bridge tools with arguments but no worker object."""

    def __init__(self, name: str, description: str, parameters: dict, fn, *, risk: str = "write",
                 workdir: Path | None = None, finding_factory=None):
        self.name = name
        self.description = description
        self.parameters = parameters
        self.risk = risk
        self.allowed_roles = frozenset(ROLES)
        self.capability = (Capability.INVESTIGATE.value if risk == "read"
                           else Capability.EXECUTE.value)
        self._fn = fn
        self._workdir = workdir
        self._finding_factory = finding_factory

    async def execute(self, arguments: dict[str, Any]) -> Observation:
        clean = _clean_arguments(self.parameters, dict(arguments))
        try:
            value = await asyncio.to_thread(self._fn, clean)
        except Exception as exc:
            log_bridge_error(self._workdir, "tool:" + self.name, exc)
            raise
        findings = []
        if self._finding_factory is not None:
            try:
                findings = list(self._finding_factory(clean, value) or [])
            except Exception as exc:
                log_bridge_error(self._workdir, "tool_findings:" + self.name, exc)
        return Observation(value=value, findings=findings)


def _plan_tool(workdir: Path):
    def plan(arguments: dict[str, Any]) -> str:
        out = []
        for item in arguments.get("tasks") or []:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            detail = str(item.get("detail") or title).strip()
            if not title:
                continue
            out.append({
                "title": title[:160],
                "detail": detail[:1200],
                "kind": str(item.get("kind") or "planned"),
                "from_facts": [str(x) for x in (item.get("from_facts") or []) if str(x).strip()],
            })
        return json.dumps({"ok": True, "count": len(out)}, ensure_ascii=False)

    def findings(arguments, value):
        return [Finding(
            kind="evidence", key="plan_recon",
            value={"type": "plan", "tasks": arguments.get("tasks") or []},
        )]

    schema = {
        "type": "object",
        "properties": {
            "tasks": {
                "type": "array", "minItems": 1, "maxItems": 12,
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "具体任务名，如 TCP 全端口扫描"},
                        "detail": {"type": "string", "description": "命令/目标/成功判据"},
                        "kind": {"type": "string", "description": "如 tcp_scan/udp_scan/service_scripts/web_scan"},
                        "from_facts": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["title", "detail"],
                },
            },
        },
        "required": ["tasks"],
    }
    return CapricornFunctionTool(
        "plan_recon",
        "把侦察方向拆成可并行的具体任务。首轮必须至少覆盖 TCP 全端口扫描、UDP top ports、"
        "默认脚本/服务版本；后续分析任务则提交 Web/FTP/服务深入/漏洞验证等具体任务。每个 task 必须有 title/detail；"
        "该工具只提交任务，不会执行扫描。调用后空闲 worker 会领取这些任务。",
        schema, plan, risk="write", workdir=workdir, finding_factory=findings,
    )


def _goal_tool(workdir: Path):
    def declare(arguments: dict[str, Any]) -> str:
        from agentlab.goal import GoalSpec
        from agentlab.reasoning_graph import ReasoningGraph
        from agentlab.reasoning_agents import _validate_goal_claim

        flag = str(arguments.get("flag") or "").strip()
        flag_kind = str(arguments.get("flag_kind") or "").strip().lower()
        evidence_fact = str(arguments.get("evidence_fact") or "").strip()
        note = str(arguments.get("note") or "")
        declared_by = str(arguments.get("declared_by") or "agent")
        spec = GoalSpec.load(workdir)
        goal_text = spec.text
        try:
            run = json.loads((workdir / "run.json").read_text(encoding="utf-8"))
            if isinstance(run.get("goal"), str):
                goal_text = str(run.get("goal"))
        except Exception:
            pass
        graph = ReasoningGraph(workdir)
        ok, reason, info = _validate_goal_claim(spec, goal_text, graph, flag,
                                                flag_kind, evidence_fact)
        now = time.time()
        rec = {"ok": bool(ok), "reason": reason, "flag": flag,
               "flag_kind": flag_kind, "evidence_fact": evidence_fact,
               "declared_by": declared_by, "note": note, "ts": now}
        try:
            with (workdir / "goal_claims.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass
        if ok:
            goal_path = workdir / "goal.json"
            current = {}
            try:
                current = json.loads(goal_path.read_text(encoding="utf-8"))
            except Exception:
                pass
            if current.get("achieved"):
                return json.dumps({"ok": False, "reason": "已有其他 agent 完成目标声明"},
                                  ensure_ascii=False)
            record = {
                "achieved": True, "flag": info.get("flag", flag),
                "flag_kind": info.get("flag_kind", flag_kind),
                "goal_kind": spec.kind,
                "expected_flag_kind": info.get("expected_flag_kind", ""),
                "evidence_fact": info.get("evidence_fact", evidence_fact),
                "decided_by": "agent", "declared_by": declared_by,
                "note": note, "ts": now,
            }
            goal_path.write_text(json.dumps(record, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
            (workdir / "goal_declared.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            return json.dumps({"ok": True, **record}, ensure_ascii=False)
        return json.dumps(rec, ensure_ascii=False)

    return CapricornFunctionTool(
        "graph_declare_goal",
        "声明目标已达成。flag 填原文；flag_kind 只能是 user 或 root，必须与目标要求和 "
        "evidence_fact 内容一致；evidence_fact 填包含该 flag 原文的事实 id。"
        "拿到 flag 后：先把原文写入 flag.txt，note 一条 kind=flag、status=accepted 的事实，"
        "再调用本工具（declared_by 填自己的 worker 名）。格式/级别/证据不通过会被拒绝并返回原因。",
        {"type": "object", "properties": {
            "flag": {"type": "string"},
            "flag_kind": {"type": "string", "enum": ["user", "root"]},
            "evidence_fact": {"type": "string", "description": "包含 flag 原文的事实 id，如 f022"},
            "note": {"type": "string"},
            "declared_by": {"type": "string", "description": "声明者 worker 名，如 A"},
        }, "required": ["flag", "flag_kind", "evidence_fact"]},
        declare,
        risk="write",
        workdir=workdir,
    )


def build_capricorn_tools(workdir: Path | str):
    """Return (tools, policies) for the generic AgentRuntime."""
    workdir = Path(workdir)
    board = Board(workdir / "board.jsonl")
    registry = board_registry(workdir, board)
    tools = []
    for item in registry.all():
        if item.name == "finish":
            continue
        risk = "read" if item.risk == "read" else "write"
        tools.append(CapricornToolAdapter(item, risk, workdir=workdir))
    tools.append(_plan_tool(workdir))
    tools.append(_goal_tool(workdir))

    read_names = frozenset(t.name for t in tools if t.risk == "read")
    all_names = frozenset(t.name for t in tools)
    policies = {
        "researcher": RolePolicy(
            tools=read_names, capabilities=frozenset({Capability.INVESTIGATE}), read_only=True),
        "executor": RolePolicy(
            tools=all_names, capabilities=frozenset({Capability.EXECUTE}), read_only=False),
        "verifier": RolePolicy(
            tools=read_names, capabilities=frozenset({Capability.VERIFY}), read_only=True),
    }
    return tools, policies
