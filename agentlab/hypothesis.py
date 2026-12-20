"""Hypothesis engine primitives.

A hypothesis is a falsifiable claim about a state transition, not a vague task.
Every hypothesis must carry an expected observation, a consumer, and kill
criteria; otherwise it cannot be executed.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentlab.graph import Node


VALID_STATUS = {"proposed", "running", "confirmed", "rejected", "inconclusive", "dropped"}


@dataclass
class ExpectedObservation:
    channel: str
    match: str
    window_s: int = 0
    confidence: float = 0.5

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.channel:
            errors.append("channel is required")
        if not self.match:
            errors.append("match is required")
        if self.window_s < 0:
            errors.append("window_s must be >= 0")
        if not (0.0 <= self.confidence <= 1.0):
            errors.append("confidence must be 0..1")
        return errors

    def to_dict(self) -> dict[str, Any]:
        return {"channel": self.channel, "match": self.match,
                "window_s": self.window_s, "confidence": self.confidence}


@dataclass
class Hypothesis:
    id: str
    target: str
    klass: str
    claim: str
    action: dict[str, Any]
    consumer: str
    expected: ExpectedObservation
    success_criteria: str
    kill_criteria: list[str]
    preconditions: list[str] = field(default_factory=list)
    cost: dict[str, float] = field(default_factory=dict)
    confidence: float = 0.5
    status: str = "proposed"
    evidence: list[str] = field(default_factory=list)
    # ── 主线推理图接入（2026-12-17）：依据、负责人、测试任务、结论与时间 ──
    basis: list[str] = field(default_factory=list)
    proposed_by: str = ""
    owner: str = ""
    tasks: list[str] = field(default_factory=list)
    result: str = ""
    merged_into: str = ""
    summary: str = ""
    created: float = 0.0
    updated: float = 0.0

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.id:
            errors.append("id is required")
        if not self.target:
            errors.append("target is required")
        if not self.klass:
            errors.append("class is required")
        if not self.claim:
            errors.append("claim is required")
        if not self.action:
            errors.append("action is required")
        if not self.consumer:
            errors.append("consumer is required")
        errors.extend(self.expected.validate())
        if not self.success_criteria:
            errors.append("success_criteria is required")
        if not self.kill_criteria:
            errors.append("kill_criteria is required")
        if self.status not in VALID_STATUS:
            errors.append("bad status: %s" % self.status)
        return errors

    def score(self, covered_consumers: set[str] | None = None,
              failed_keys: set[str] | None = None) -> float:
        covered_consumers = covered_consumers or set()
        failed_keys = failed_keys or set()
        gain = max(0.05, self.confidence) * (1.0 + (0.5 if self.consumer not in covered_consumers else 0.0))
        novelty = 0.25 if (self.target, self.klass) in failed_keys else 1.0
        calls = float(self.cost.get("operator_calls") or 1)
        wall = float(self.cost.get("max_wall_s") or 60) / 60.0
        token = float(self.cost.get("token_cost") or 0.0)
        return round(gain * novelty / (1.0 + calls + wall + token), 4)

    def to_node(self) -> Node:
        return Node(
            id=self.id,
            type="Hypothesis",
            props={
                "target": self.target,
                "class": self.klass,
                "claim": self.claim,
                "action": self.action,
                "consumer": self.consumer,
                "expected": self.expected.to_dict(),
                "success_criteria": self.success_criteria,
                "kill_criteria": self.kill_criteria,
                "preconditions": self.preconditions,
                "cost": self.cost,
            },
            confidence=self.confidence,
            status=self.status,
            evidence=self.evidence,
            source="hypothesis_engine",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "target": self.target,
            "class": self.klass,
            "claim": self.claim,
            "action": self.action,
            "consumer": self.consumer,
            "expected": self.expected.to_dict(),
            "success_criteria": self.success_criteria,
            "kill_criteria": self.kill_criteria,
            "preconditions": self.preconditions,
            "cost": self.cost,
            "confidence": self.confidence,
            "status": self.status,
            "evidence": self.evidence,
            "basis": self.basis,
            "proposed_by": self.proposed_by,
            "owner": self.owner,
            "tasks": self.tasks,
            "result": self.result,
            "merged_into": self.merged_into,
            "created": self.created,
            "updated": self.updated,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Hypothesis":
        expected = data.get("expected") or {}
        return cls(
            id=str(data.get("id") or ""),
            target=str(data.get("target") or ""),
            klass=str(data.get("class") or ""),
            claim=str(data.get("claim") or ""),
            action=dict(data.get("action") or {}),
            consumer=str(data.get("consumer") or ""),
            expected=ExpectedObservation(
                channel=str(expected.get("channel") or ""),
                match=str(expected.get("match") or ""),
                window_s=int(expected.get("window_s") or 0),
                confidence=float(expected.get("confidence") or 0.5),
            ),
            success_criteria=str(data.get("success_criteria") or ""),
            kill_criteria=list(data.get("kill_criteria") or []),
            preconditions=list(data.get("preconditions") or []),
            cost=dict(data.get("cost") or {}),
            confidence=float(data.get("confidence") or 0.5),
            status=str(data.get("status") or "proposed"),
            evidence=list(data.get("evidence") or []),
            basis=list(data.get("basis") or []),
            proposed_by=str(data.get("proposed_by") or ""),
            owner=str(data.get("owner") or ""),
            tasks=list(data.get("tasks") or []),
            result=str(data.get("result") or ""),
            merged_into=str(data.get("merged_into") or ""),
            created=float(data.get("created") or 0.0),
            updated=float(data.get("updated") or 0.0),
        )


class HypothesisStore:
    """假设存储。path 为空时只在内存里（旧测试/独立引擎）；给 path 时追加式 JSONL，
    读时按 id 折叠（后写的覆盖先写的），与 Board/TaskStore 同一套哲学。"""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else None
        self.items: dict[str, Hypothesis] = {}
        self._lock = threading.RLock()
        if self.path and self.path.exists():
            try:
                for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        h = Hypothesis.from_dict(json.loads(line))
                    except Exception:
                        continue
                    if h.id:
                        self.items[h.id] = h
            except OSError:
                pass

    def _persist(self, hypothesis: Hypothesis) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(hypothesis.to_dict(), ensure_ascii=False) + "\n")

    def add(self, hypothesis: Hypothesis) -> Hypothesis:
        with self._lock:
            errors = hypothesis.validate()
            if errors:
                raise ValueError("invalid hypothesis: " + "; ".join(errors))
            now = time.time()
            if not hypothesis.created:
                hypothesis.created = now
            hypothesis.updated = now
            self.items[hypothesis.id] = hypothesis
            self._persist(hypothesis)
            return hypothesis

    def update(self, hypothesis: Hypothesis) -> Hypothesis:
        with self._lock:
            errors = hypothesis.validate()
            if errors:
                raise ValueError("invalid hypothesis: " + "; ".join(errors))
            hypothesis.updated = time.time()
            self.items[hypothesis.id] = hypothesis
            self._persist(hypothesis)
            return hypothesis

    def mark(self, hypothesis_id: str, status: str, evidence: list[str] | None = None) -> Hypothesis:
        with self._lock:
            if status not in VALID_STATUS:
                raise ValueError("bad status: %s" % status)
            h = self.items[hypothesis_id]
            h.status = status
            for ev in evidence or []:
                if ev not in h.evidence:
                    h.evidence.append(ev)
            h.updated = time.time()
            self._persist(h)
            return h

    def get(self, hypothesis_id: str) -> Hypothesis | None:
        with self._lock:
            return self.items.get(hypothesis_id)

    def all(self) -> list[Hypothesis]:
        with self._lock:
            return list(self.items.values())

    def next_id(self) -> str:
        with self._lock:
            nums = []
            for h in self.items.values():
                tail = h.id[1:] if str(h.id).startswith("h") else ""
                if tail.isdigit():
                    nums.append(int(tail))
            return "h%03d" % ((max(nums) + 1) if nums else 1)

    def rank(self, covered_consumers: set[str] | None = None,
             failed_keys: set[str] | None = None) -> list[tuple[float, Hypothesis]]:
        ranked = [(h.score(covered_consumers, failed_keys), h) for h in self.items.values()
                  if h.status in ("proposed", "inconclusive")]
        return sorted(ranked, key=lambda item: (-item[0], item[1].id))

    def open(self) -> list[Hypothesis]:
        return [h for h in self.items.values() if h.status in ("proposed", "running", "inconclusive")]
