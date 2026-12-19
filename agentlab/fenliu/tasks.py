"""Intent-backed tasks for the Fenliu runtime.

An intent is created in Capricorn's ReasoningGraph as a pending task.  This
source materializes pending intents into core Tasks with the *same* id, so a
core claim/release is also the intent's claim/release.  A worker task is
therefore one small intent, not a generic "continue" loop.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .core import ensure_core, log_bridge_error

ensure_core()

from engine.runtime import Finding, Task  # noqa: E402

from agentlab.hypothesis import HypothesisStore  # noqa: E402
from agentlab.reasoning_graph import ReasoningGraph  # noqa: E402
from agentlab.tasks import TaskStore  # noqa: E402


def _parse(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("{"):
            try:
                return json.loads(text)
            except Exception:
                return value
        return value
    return value


class CapricornTaskSource:
    def __init__(self, workdir: Path | str, *, roles: set[str] | None = None):
        self.workdir = Path(workdir)
        self.store = TaskStore(self.workdir / "tasks.jsonl")
        self.graph = ReasoningGraph(self.workdir)
        self.roles = frozenset(roles or {"executor"})
        self.scheduled_hypotheses: set[str] = set()
        self.materialized: set[str] = set()
        self._bootstrapped: set[str] = set()

    # -- task factories ------------------------------------------------------
    def new_task(self, title: str, detail: str, *, from_facts=None,
                 hypothesis: str = "", kind: str = "intent",
                 roles: set[str] | None = None, parent: str = "") -> Task:
        from_facts = [str(x) for x in (from_facts or []) if str(x).strip()]
        old = self.store.add(title, detail, from_facts)
        self.materialized.add(old.id)
        payload = {
            "title": title, "detail": detail, "from_facts": from_facts,
            "hypothesis": str(hypothesis or ""), "kind": kind,
            "parent": str(parent or ""), "intent": old.id,
        }
        return Task(id=old.id, payload=payload,
                    roles=frozenset(roles) if roles is not None else self.roles)

    def initial_task(self, target: str, goal: str, label: str = "") -> Task:
        facts = self._recent_fact_ids(5)
        title = "自主推理：初始基线 %s%s" % (target or "对象", (" " + label) if label else "")
        detail = (
            "你与另外两个对等 agent 共享一张推理图。这是初始基线任务：先 graph_read 看当前图；"
            "然后用 graph_propose_intent 提交第一个具体的小意图（由调度器交给空闲 agent 执行）；"
            "不要自己调用 run_shell；提交意图并写一条计划事实后结束。之后的工作由各 agent 在意图中完成。"
            "不要提交“继续调查”这类空意图；一个意图只做一件小而具体的事。"
            "目标：%s。拿到目标证据后写 flag 并用 graph_declare_goal 声明。"
        ) % (goal or "")
        return self.new_task(title, detail, from_facts=facts, kind="initial")

    def idle_task(self) -> Task:
        facts = self._recent_fact_ids(5)
        return self.new_task(
            "审查推理图并推进一个未结方向",
            "查看最新事实和未结猜想，选择一个新的小步继续；如无有效方向，说明并结束。",
            from_facts=facts, kind="review",
        )

    # -- generic runtime hook ------------------------------------------------
    async def discover(self, parent: Task, findings: tuple[Finding, ...]):
        try:
            return self._discover(parent, findings)
        except Exception as exc:
            log_bridge_error(self.workdir, "task_source", exc)
            raise

    def _discover(self, parent: Task, findings: tuple[Finding, ...]):
        for finding in findings or []:
            kind = str(getattr(finding, "kind", ""))
            value = _parse(getattr(finding, "value", None))
            if kind == "hypothesis":
                self._hypothesis_intent(value)
        # If the bootstrap task ended without proposing an intent, create one
        # generic baseline intent (never a scan-specific or "continue" loop).
        parent_kind = str((parent.payload or {}).get("kind") or "")
        if parent_kind == "initial" and parent.id not in self._bootstrapped:
            self._bootstrapped.add(parent.id)
            pending = [x for x in self.store.all()
                       if not x.ended_at and x.status in ("pending", "running")]
            if not pending:
                ReasoningGraph(self.workdir).propose_intent(
                    "agent", "首轮基线信息收集",
                    "读取共享推理图，做一次有界基线检查；note 事实后提出/更新 hypothesis，"
                    "并用 graph_propose_intent 提交下一步具体意图。",
                    from_facts=self._recent_fact_ids(5),
                )
        # Any tool may have proposed a pending intent.  Materialize all
        # unclaimed intents; never create a generic continuation.
        return self._materialize_pending()

    def _hypothesis_intent(self, value: Any) -> None:
        data = value if isinstance(value, dict) else {}
        hid = str(data.get("hypothesis_id") or data.get("id") or "")
        if not hid or hid in self.scheduled_hypotheses:
            return
        h = HypothesisStore(self.workdir / "hypotheses.jsonl").get(hid)
        if h is None or h.status not in ("proposed", "running", "inconclusive"):
            return
        if any(self.store.get(tid) and not self.store.get(tid).ended_at
               and self.store.get(tid).status in ("pending", "running") for tid in (h.tasks or [])):
            self.scheduled_hypotheses.add(hid)
            return
        self.scheduled_hypotheses.add(hid)
        plan = str((h.action or {}).get("plan") or "")
        detail = "%s\n成功：%s\n停止：%s" % (
            plan, h.success_criteria, "; ".join(h.kill_criteria or []))
        res = ReasoningGraph(self.workdir).propose_intent(
            "agent", "验证 %s：%s" % (h.id, h.claim[:80]), detail,
            from_facts=h.basis, hypothesis=hid, priority=2,
        )
        if not res.get("ok"):
            log_bridge_error(self.workdir, "task_source:hypothesis_intent", RuntimeError(str(res)))

    def _materialize_pending(self) -> list[Task]:
        made: list[Task] = []
        hyps = HypothesisStore(self.workdir / "hypotheses.jsonl").all()
        for old in self.store.all():
            if old.id in self.materialized:
                continue
            if old.ended_at or old.worker or old.status != "pending":
                continue
            self.materialized.add(old.id)
            hid = next((h.id for h in hyps if old.id in (h.tasks or [])), "")
            made.append(Task(
                id=old.id,
                payload={
                    "title": old.title, "detail": old.detail,
                    "from_facts": list(old.from_facts or []),
                    "hypothesis": hid, "kind": "intent", "intent": old.id,
                },
                roles=frozenset(self.roles),
            ))
        return made

    def _recent_fact_ids(self, limit: int = 5) -> list[str]:
        try:
            lines = (self.workdir / "board.jsonl").read_text(
                encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        ids = []
        for line in lines[-limit:]:
            try:
                fact = json.loads(line)
            except Exception:
                continue
            if fact.get("id"):
                ids.append(str(fact["id"]))
        return ids
