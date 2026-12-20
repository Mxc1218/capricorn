"""Project generic runtime events back into Capricorn's task ledger."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from .core import ensure_core

ensure_core()

from agentlab.board import Board  # noqa: E402
from agentlab.tasks import TaskStore  # noqa: E402
from .intent_model import AttemptStore  # noqa: E402


class EventMapper:
    """Best-effort compatibility view; core_events.jsonl remains the source of truth."""

    def __init__(self, workdir: Path | str, started_at: float):
        self.workdir = Path(workdir)
        self.started_at = float(started_at)
        self.store = TaskStore(self.workdir / "tasks.jsonl")
        self.board = Board(self.workdir / "board.jsonl")
        self._current: dict[str, str] = {}
        self._last_answer: dict[str, str] = {}
        self._failed: set[str] = set()
        self._produced_by_event: dict[str, list[str]] = {}
        self._attempts = AttemptStore(self.workdir / "attempts.jsonl")

    def _abs(self, seconds: float) -> float:
        return self.started_at + max(0.0, float(seconds or 0.0))

    def _task(self, task_id: str):
        if not task_id:
            return None
        return self.store.get(task_id)

    def feed(self, event: Any) -> None:
        kind = str(getattr(event, "kind", "") or "")
        worker = getattr(event, "worker", None) or ""
        raw_task_id = str(getattr(event, "task", "") or "")
        task_id = raw_task_id.split(":", 1)[0]
        if kind == "claim":
            if not task_id:
                return
            if ":" in raw_task_id:
                self._attempts.start_attempt(raw_task_id)
            task = self._task(task_id)
            self._current[str(worker)] = task_id
            if task:
                task.worker = str(worker)
                task.status = "running"
                task.started_at = self._abs(getattr(event, "seconds", 0.0))
                task.ended_at = 0.0
                self.store.update(task)
            return
        if kind == "release":
            self._current.pop(str(worker), None)
            task = self._task(task_id)
            if task:
                task.ended_at = self._abs(getattr(event, "seconds", 0.0))
                if task.id not in self._failed:
                    if getattr(task, "requires_disposition", False) and not task.disposition:
                        if task.produced:
                            # The task already left usable facts (e.g. a negative
                            # result).  Do not turn it into a hard failure just
                            # because the final report was omitted.
                            task.status = "done"
                            task.result = "缺少结构化 disposition；保留已有事实，未标记为完成确认"
                        else:
                            task.status = "failed"
                            task.result = "缺少结构化 disposition，执行实例不得标记为已完成"
                    else:
                        task.status = "done"
                task.result = task.result or self._last_answer.get(task.id, "")
                task.produced = list(dict.fromkeys(
                    self._produced(task.id) + self._produced_by_event.get(task.id, [])))
                if not task.produced and not task.result:
                    task.result = "步骤结束，但无事实产出（仅观察/读取）"
                self.store.update(task)
                if ":" in raw_task_id:
                    self._attempts.close_attempt(
                        raw_task_id,
                        "done" if task.status == "done" else "failed",
                        str(task.result or ""), list(task.produced or []))
            return
        if kind in ("fact", "evidence"):
            key = str(getattr(event, "key", "") or "")
            if task_id and key.startswith("f"):
                produced = self._produced_by_event.setdefault(task_id, [])
                if key not in produced:
                    produced.append(key)
                # The review guard runs while the task is still running, so
                # expose produced facts immediately rather than waiting for
                # release.
                task = self._task(task_id)
                if task is not None:
                    task.produced = list(dict.fromkeys(
                        self._produced(task.id) + self._produced_by_event.get(task_id, [])))
                    self.store.update(task)
            return
        if kind == "action":
            value = getattr(event, "value", None)
            if task_id and isinstance(value, dict):
                call0 = value.get("call")
                cname = str(call0.get("name") or "") if isinstance(call0, dict) else ""
                if cname and cname not in {
                    "graph_read", "graph_propose_hypothesis", "graph_update_hypothesis",
                    "graph_propose_intent", "graph_declare_goal", "report_disposition",
                    "note", "recall", "read_fact", "read_evidence",
                }:
                    task = self._task(task_id)
                    if task is not None:
                        task.used_actions = int(getattr(task, "used_actions", 0) or 0) + 1
                        self.store.update(task)
                if value.get("done"):
                    answer = str(value.get("answer") or "")
                    if answer:
                        self._last_answer[task_id] = answer
                call = value.get("call")
                if isinstance(call, dict) and not self._last_answer.get(task_id) and call.get("name"):
                    self._last_answer[task_id] = "最后动作：" + str(call.get("name"))
            return
        if kind in ("failure", "error"):
            if not task_id:
                task_id = self._current.get(str(worker), "")
            task = self._task(task_id)
            if task:
                self._failed.add(task.id)
                task.status = "failed"
                task.ended_at = task.ended_at or self._abs(getattr(event, "seconds", 0.0))
                value = getattr(event, "value", None)
                if isinstance(value, dict):
                    task.result = str(value.get("reason") or value.get("type") or task.result or "")
                else:
                    task.result = str(value or task.result or "")
                task.produced = list(dict.fromkeys(
                    self._produced(task.id) + self._produced_by_event.get(task.id, [])))
                self.store.update(task)
            return
        if kind == "observation":
            # Keep a compact last-observation marker only if no answer exists.
            task = self._task(task_id)
            if task and not task.result:
                value = getattr(event, "value", None)
                if isinstance(value, dict) and "value" in value:
                    text = str(value.get("value") or "")[:300]
                    if text:
                        task.result = "观察：" + text
                        self.store.update(task)

    def _produced(self, task_id: str) -> list[str]:
        try:
            return [f.id for f in self.board.all() if getattr(f, "produced_by", "") == task_id]
        except Exception:
            return []

    def finish(self, result: Any) -> None:
        elapsed = float(getattr(result, "usage", None).seconds
                        if getattr(result, "usage", None) is not None else 0.0)
        end = self.started_at + elapsed
        reason = str(getattr(result, "reason", "") or "")
        for task in self.store.all():
            if task.ended_at:
                continue
            task.ended_at = end
            task.status = "done" if reason == "passed" else "failed"
            task.result = task.result or ("结束：" + (reason or "no_work"))
            task.produced = list(dict.fromkeys(
                self._produced(task.id) + self._produced_by_event.get(task.id, [])))
            self.store.update(task)

    def summary(self) -> dict[str, Any]:
        tasks = self.store.all()
        return {
            "total": len(tasks),
            "running": sum(1 for t in tasks if t.status == "running"),
            "done": sum(1 for t in tasks if t.status == "done"),
            "failed": sum(1 for t in tasks if t.status == "failed"),
        }
