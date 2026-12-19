"""Bridge generic runtime findings to Capricorn's board and hypothesis store.

The generic core intentionally models a hypothesis as a keyed finding/message.
Capricorn's UIs and review rules need the full hNNN record (basis, consumer,
test plan, expected observation, success/kill criteria, status, evidence).
This adapter keeps that richer representation private and validates every
write through ReasoningGraph.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .core import ensure_core

ensure_core()

from engine.runtime import Finding  # noqa: E402

from agentlab.board import Board, KINDS, STATUSES  # noqa: E402
from agentlab.reasoning_graph import ReasoningGraph  # noqa: E402


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            pass
        return [x.strip() for x in re.split(r"[,;；\n]+", text) if x.strip()]
    if isinstance(value, (list, tuple)):
        return [str(x).strip() for x in value if str(x).strip()]
    return [str(value).strip()]


def _parse_payload(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("{") or text.startswith("["):
            try:
                return json.loads(text)
            except Exception:
                return value
        return value
    return value


class FindingBridge:
    """Translate generic Finding/Decision.hypothesis payloads into Capricorn data."""

    def __init__(self, workdir: Path | str, target: str = "", goal: str = ""):
        self.workdir = Path(workdir)
        if not target:
            try:
                run = json.loads((self.workdir / "run.json").read_text(encoding="utf-8"))
                target = str(run.get("target") or "")
            except Exception:
                target = ""
        if not target:
            target = "unknown"
        self.graph = ReasoningGraph(self.workdir, target=target, goal=goal)

    # -- generic entry points ------------------------------------------------
    def handle_decision_hypothesis(self, worker: str, text: Any) -> dict[str, Any]:
        """Handle Decision.hypothesis (core publishes it as a hypothesis event)."""
        return self.handle_hypothesis(worker, text)

    def handle(self, finding: Finding, worker: str = "", task_id: str = "") -> dict[str, Any]:
        value = _parse_payload(finding.value)
        kind = str(finding.kind or "")
        if kind == "hypothesis":
            return self.handle_hypothesis(worker, value)
        if kind in ("fact", "evidence"):
            return self.handle_fact(worker, value, key=finding.key, task_id=task_id, finding_kind=kind)
        return {"ok": False, "error": "unsupported finding kind: %s" % kind}

    def handle_many(self, findings: Any, worker: str = "",
                    task_id: str = "") -> list[dict[str, Any]]:
        results = []
        for item in findings or []:
            if isinstance(item, dict):
                try:
                    item = Finding.model_validate(item)
                except Exception as exc:
                    results.append({"ok": False, "error": "invalid finding: %s" % exc})
                    continue
            results.append(self.handle(item, worker=worker, task_id=task_id))
        return results

    # -- hypotheses ----------------------------------------------------------
    def handle_hypothesis(self, worker: str, value: Any) -> dict[str, Any]:
        data = _parse_payload(value)
        if not isinstance(data, dict):
            return {
                "ok": False,
                "error": "猜想必须是结构化 JSON 对象（claim/basis/consumer/test_plan/"
                         "expected/success_criteria/kill_criteria）；仅传一句字符串不会落成 hNNN",
            }
        worker = str(worker or data.get("proposed_by") or data.get("worker") or "agent")

        # update: {"hypothesis_id": "h003", "status": "confirmed", "evidence": [...], "note": "..."}
        if "status" in data and ("hypothesis_id" in data or "id" in data):
            hid = str(data.get("hypothesis_id") or data.get("id") or "")
            return self.graph.update_hypothesis(
                worker, hid, str(data.get("status") or ""),
                evidence=data.get("evidence") or data.get("evidence_fact") or "",
                note=str(data.get("note") or data.get("result") or ""),
            )

        # proposal
        expected = data.get("expected") if isinstance(data.get("expected"), dict) else {}
        plan = data.get("test_plan") or data.get("plan") or ""
        action = data.get("action")
        if not plan and isinstance(action, dict):
            plan = action.get("plan") or ""
        if not plan:
            plan = data.get("detail") or ""
        return self.graph.propose_hypothesis(
            worker,
            claim=str(data.get("claim") or ""),
            klass=str(data.get("klass") or data.get("class") or "other"),
            basis=data.get("basis") or data.get("from_facts") or "",
            consumer=str(data.get("consumer") or ""),
            test_plan=str(plan or ""),
            expected_channel=str(data.get("expected_channel") or expected.get("channel") or ""),
            expected_match=str(data.get("expected_match") or expected.get("match") or ""),
            window_s=int(data.get("window_s") or expected.get("window_s") or 0),
            confidence=float(data.get("confidence", expected.get("confidence", 0.5))),
            success_criteria=str(data.get("success_criteria") or ""),
            kill_criteria=data.get("kill_criteria") or "",
            preconditions=data.get("preconditions") or "",
            target=str(data.get("target") or ""),
        )

    # -- facts / evidence ----------------------------------------------------
    def handle_fact(self, worker: str, value: Any, *, key: str = "",
                    task_id: str = "", finding_kind: str = "fact") -> dict[str, Any]:
        data = _parse_payload(value)
        if not isinstance(data, dict):
            data = {"content": str(value or "")}
        # A note tool already wrote the fact and returned its id as the finding key.
        if key and self.graph.board.get(key) is not None:
            return {"ok": True, "fact": key, "existing": True, "origin": finding_kind}
        fid = str(data.get("id") or data.get("fact_id") or "")
        if fid and self.graph.board.get(fid) is not None:
            return {"ok": True, "fact": fid, "existing": True, "origin": finding_kind}

        kind = str(data.get("kind") or "note")
        if kind not in KINDS:
            return {"ok": False, "error": "bad fact kind: %s" % kind}
        content = str(data.get("content") or data.get("text") or "").strip()
        if not content:
            return {"ok": False, "error": "fact content 不能为空"}
        status = str(data.get("evidence_status") or data.get("status") or "unverified")
        if status not in STATUSES:
            status = "unverified"
        refs = _as_list(data.get("refs"))
        try:
            fact = self.graph.board.add(
                kind, content, source=str(worker or data.get("source") or "agent"),
                refs=refs, produced_by=str(data.get("produced_by") or task_id or ""),
                evidence_status=status,
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "fact": fact.id, "kind": fact.kind,
                "content": fact.content, "origin": finding_kind}


# A clearer alias for call sites that mostly work with hypotheses.
HypothesisBridge = FindingBridge
