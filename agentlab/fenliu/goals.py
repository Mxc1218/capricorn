"""Independent goal validation for the Capricorn adapter.

This is deliberately outside the generic core: it reads only the frozen
snapshot and applies Capricorn's target-level rules.  A user-level artifact is
never accepted for a root-level goal.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from .core import ensure_core

ensure_core()

from engine.runtime import GoalSpec, Snapshot, Verdict  # noqa: E402

from agentlab.goal import GoalSpec as CapricornGoalSpec  # noqa: E402


def build_capricorn_goal(workdir: Path | str, goal_id: str = "capricorn-goal") -> GoalSpec:
    spec = CapricornGoalSpec.load(workdir)
    return GoalSpec(id=goal_id, description=spec.text or "目标达成", final=True)


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(v) for v in value]
    return value


def expected_flag_kind(spec: CapricornGoalSpec, goal_text: str) -> str:
    if spec.kind == "root_txt":
        return "root"
    if spec.kind == "user_txt":
        return "user"
    text = (goal_text or "").lower()
    has_root = bool(re.search(r"\broot\s+flag\b", text))
    has_user = bool(re.search(r"\buser\s+flag\b", text))
    if has_root and not has_user:
        return "root"
    if has_user and not has_root:
        return "user"
    return ""


def _matches(spec: CapricornGoalSpec, value: str) -> bool:
    value = (value or "").strip()
    if not value or len(value) > 256 or re.search(r"\s", value):
        return False
    try:
        hits = spec.find_all(value)
    except Exception:
        hits = []
    if value in hits:
        return True
    return spec.kind in ("root_txt", "user_txt") and bool(re.fullmatch(r"[0-9a-fA-F]{32}", value))


class _FactStub:
    def __init__(self, content: str):
        self.content = content


class _BoardStub:
    def __init__(self, facts: list[dict[str, Any]]):
        self._facts = {str(f.get("id", "")): f for f in facts}

    def get(self, fid: str):
        fact = self._facts.get(str(fid or ""))
        if fact is None:
            return None
        return _FactStub(str(fact.get("content", "")))


class _GraphStub:
    def __init__(self, facts: list[dict[str, Any]]):
        self.board = _BoardStub(facts)


class CapricornGoalEvaluator:
    """GoalEvaluator protocol implementation using only the read-only snapshot."""

    def evaluate(self, goal: GoalSpec, snapshot: Snapshot) -> Verdict:
        evidence = _plain(snapshot.evidence)
        target_spec = evidence.get("target_spec") or {}
        facts = evidence.get("facts") or []
        goal_state = evidence.get("goal_state") or {}
        spec = capricorn_spec(target_spec)
        goal_text = str((evidence.get("run") or {}).get("target") or "")
        expected = expected_flag_kind(spec, str(target_spec.get("text") or goal.description or ""))

        flag = str(goal_state.get("flag") or "").strip()
        flag_kind = str(goal_state.get("flag_kind") or "").strip().lower()
        decided_by = str(goal_state.get("decided_by") or "").strip()
        evidence_fact = str(goal_state.get("evidence_fact") or "").strip()
        achieved = bool(goal_state.get("achieved"))

        base_evidence = {
            "goal_id": goal.id,
            "flag": flag,
            "flag_kind": flag_kind,
            "expected_flag_kind": expected,
            "decided_by": decided_by,
            "evidence_fact": evidence_fact,
            "achieved": achieved,
        }

        if not achieved:
            return _verdict("partial", "目标尚未声明达成", base_evidence)
        if not flag:
            return _verdict("partial", "目标已声明达成，但没有 flag 值", base_evidence)
        if not _matches(spec, flag):
            return _verdict("partial", "flag 格式不符合 target.json 的目标模式", base_evidence)
        if flag_kind not in ("user", "root"):
            return _verdict("partial", "flag_kind 必须是 user 或 root", base_evidence)
        if expected and flag_kind != expected:
            return _verdict("partial", f"目标要求 {expected} flag，但当前是 {flag_kind} flag",
                            base_evidence)

        if decided_by == "agent" or evidence_fact:
            from agentlab.reasoning_agents import _validate_goal_claim
            ok, reason, info = _validate_goal_claim(
                spec, str(target_spec.get("text") or ""), _GraphStub(facts),
                flag, flag_kind, evidence_fact,
            )
            if not ok:
                return _verdict("partial", reason, base_evidence)
            passed_evidence = {**base_evidence, **info}
            return _verdict("passed", "flag 格式、目标级别和证据事实校验通过", passed_evidence)

        if decided_by == "system_fallback":
            # The old runner accepts a fallback flag.  We keep parity for a
            # correctly-levelled flag, but never let a user flag satisfy a root
            # target (the old runner's known failure mode).
            return _verdict("passed", "flag 由系统 fallback 识别，格式和目标级别匹配",
                            {**base_evidence, "proof": "system_fallback"})

        return _verdict("partial", "还没有独立声明或可验证的证据事实", base_evidence)


def _verdict(status: str, reason: str, evidence: dict[str, Any]) -> Verdict:
    return Verdict(status=status, reason=reason, evidence=evidence)


def capricorn_spec(data: Mapping[str, Any]) -> CapricornGoalSpec:
    base = CapricornGoalSpec.preset(str(data.get("kind") or "flag"))
    return CapricornGoalSpec(
        kind=str(data.get("kind") or base.kind),
        text=str(data.get("text") or base.text),
        patterns=list(data.get("patterns") or base.patterns),
        decode_url=bool(data.get("decode_url", base.decode_url)),
    )
