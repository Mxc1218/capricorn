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
from .intent_model import AttemptStore  # noqa: E402
from .granularity import load as _gran  # noqa: E402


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
    def __init__(self, workdir: Path | str, *, roles: set[str] | None = None,
                 attempts: bool = False):
        self.workdir = Path(workdir)
        self.store = TaskStore(self.workdir / "tasks.jsonl")
        self.graph = ReasoningGraph(self.workdir)
        self.roles = frozenset(roles or {"executor"})
        self.scheduled_hypotheses: set[str] = set()
        self.materialized: set[str] = set()
        self.attempts = bool(attempts)
        self.attempt_store = AttemptStore(self.workdir / "attempts.jsonl")

    # -- task factories ------------------------------------------------------
    def new_task(self, title: str, detail: str, *, from_facts=None,
                 hypothesis: str = "", kind: str = "intent",
                 roles: set[str] | None = None, parent: str = "") -> Task:
        from_facts = [str(x) for x in (from_facts or []) if str(x).strip()]
        old = self.store.add(title, detail, from_facts, source="task_source")
        self.materialized.add(old.id)
        old.requires_disposition = True
        self.store.update(old)
        payload = {
            "title": title, "detail": detail, "from_facts": from_facts,
            "hypothesis": str(hypothesis or ""), "kind": kind,
            "parent": str(parent or ""), "intent": old.id,
        }
        if self.attempts:
            out = self.attempt_store.ensure_legacy_attempt(
                old.id, "initial" if kind == "bootstrap" else kind,
                max_attempts=int(_gran(self.workdir).get("intent_max_attempts") or 3))
            if out.get("result") == "CREATED":
                a = out["attempt"]
                return Task(id=a.id, payload={
                    **payload, "intent": old.id, "intent_id": old.id,
                    "attempt_id": a.id, "method": a.method,
                }, roles=frozenset(roles) if roles is not None else self.roles)
            return Task(id=old.id, payload=payload,
                        roles=frozenset(roles) if roles is not None else self.roles)
        return Task(id=old.id, payload=payload,
                    roles=frozenset(roles) if roles is not None else self.roles)

    def initial_task(self, target: str, goal: str, label: str = "") -> Task:
        facts = self._recent_fact_ids(5)
        title = "初始基线 intent %s%s" % (target or "对象", (" " + label) if label else "")
        detail = (
            "这是正式 bootstrap intent。先 graph_read；最多执行少量有界行动并用 note 记录事实；"
            "然后进入 review，用 report_disposition 提交结构化推理处置（提出 hypothesis 或具体 intent）。"
            "目标：%s。拿到目标证据后写 flag 并用 graph_declare_goal 声明。"
        ) % (goal or "")
        return self.new_task(title, detail, from_facts=facts, kind="bootstrap")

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
        made: list[Task] = []
        for finding in findings or []:
            kind = str(getattr(finding, "kind", ""))
            key = str(getattr(finding, "key", "") or "")
            value = _parse(getattr(finding, "value", None))
            if kind == "hypothesis":
                self._hypothesis_intent(value)
            if kind == "evidence" and key == "disposition" and isinstance(value, dict):
                task = self._continuation_task(value)
                if task is not None:
                    made.append(task)
        # Any tool may have proposed a pending intent.  Also make sure an
        # open hypothesis that has no active verification intent is not lost
        # just because the model omitted proposed_intents in its disposition.
        for h in HypothesisStore(self.workdir / "hypotheses.jsonl").all():
            if h.status not in ("proposed", "running", "inconclusive"):
                continue
            # One automatic verification intent per hypothesis.  After an
            # attempt has run, retries are explicit and must stay inside the
            # same objective instead of the materializer spawning a new
            # crack intent for every inconclusive result.
            if not (h.tasks or []):
                self._hypothesis_intent({"hypothesis_id": h.id})
        made.extend(self._materialize_pending())
        return made

    def _continuation_task(self, value: dict):
        if not self.attempts:
            return None
        action = str(value.get("next_action") or "").strip().lower()
        if action not in ("continue", "retry", "change_method"):
            return None
        intent_id = str(value.get("intent_id") or value.get("intent") or "").strip()
        if not intent_id:
            return None
        spec = value.get("next_attempt") if isinstance(value.get("next_attempt"), dict) else {}
        method = str(spec.get("method") or action)
        cfg = _gran(self.workdir)
        old0 = self.store.get(intent_id)
        if old0 is not None and int(getattr(old0, "used_actions", 0) or 0) >= int(cfg.get("intent_max_total_actions") or 12):
            return None
        out = self.attempt_store.ensure_legacy_attempt(
            intent_id, method, max_actions=int(spec.get("max_actions") or 4),
            max_attempts=int(cfg.get("intent_max_attempts") or 3))
        if out.get("result") != "CREATED":
            return None
        a = out["attempt"]
        old = self.store.get(intent_id) or {}
        title = str(getattr(old, "title", "") or intent_id)
        detail = str(getattr(old, "detail", "") or title)
        return Task(
            id=a.id,
            payload={"title": title, "detail": detail,
                     "from_facts": list(getattr(old, "from_facts", []) or []),
                     "hypothesis": "", "kind": "attempt", "intent": intent_id,
                     "intent_id": intent_id, "attempt_id": a.id,
                     "method": method, "max_actions": a.max_actions,
                     "next_action": action},
            roles=frozenset(self.roles),
        )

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
            if self.attempts:
                out = self.attempt_store.ensure_legacy_attempt(
                    old.id, "intent",
                    max_attempts=int(_gran(self.workdir).get("intent_max_attempts") or 3))
                if out.get("result") != "CREATED":
                    continue
                a = out["attempt"]
                made.append(Task(
                    id=a.id,
                    payload={"title": old.title, "detail": old.detail,
                             "from_facts": list(old.from_facts or []),
                             "hypothesis": hid, "kind": "attempt", "intent": old.id,
                             "intent_id": old.id, "attempt_id": a.id,
                             "method": a.method},
                    roles=frozenset(self.roles),
                ))
            else:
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
