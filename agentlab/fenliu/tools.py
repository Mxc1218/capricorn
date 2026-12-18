"""Tool adapter for the Capricorn work directory.

Only metadata, permissions and generic tool protocol are adapted here.  Real
Capricorn tools are expected to be replaced/extended as the bridge grows.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from .core import ensure_core

ensure_core()

from engine.runtime import Capability, Finding, Observation, RolePolicy  # noqa: E402

from agentlab.board import Board  # noqa: E402
from agentlab.tools import Tool as CapricornTool  # noqa: E402
from agentlab.tools import board_registry  # noqa: E402

ROLES = ("researcher", "executor", "verifier")


class CapricornToolAdapter:
    """Adapt a synchronous Capricorn tool to the async generic Tool protocol."""

    def __init__(self, tool: CapricornTool, risk: str):
        self.name = tool.name
        self.description = tool.description
        self.parameters = tool.parameters
        self.risk = risk
        self.allowed_roles = frozenset(ROLES)
        self.capability = (Capability.INVESTIGATE.value if risk == "read"
                           else Capability.EXECUTE.value)
        self._tool = tool

    async def execute(self, arguments: dict[str, Any]) -> Observation:
        value = await asyncio.to_thread(self._tool.call, dict(arguments))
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
        tools.append(CapricornToolAdapter(item, risk))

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
