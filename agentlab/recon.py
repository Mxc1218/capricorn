"""Structured recon output and a minimal AssetStore.

Collector writes ReconBundle; AssetStore normalizes it into assets.json.
No planner/operator decisions are represented here.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

NODE_TYPES = (
    "Host", "Service", "Endpoint", "Identity",
    "Secret", "Artifact", "Evidence",
)
EDGE_TYPES = (
    "exposes", "serves", "has_input", "mentioned_in",
    "found_in", "supports", "related_to",
)
STATUSES = ("observed", "inferred", "hypothesis", "confirmed", "rejected", "unknown")


def _slug(s: Any) -> str:
    t = re.sub(r"[^a-zA-Z0-9_.-]+", "-", str(s)).strip("-").lower()
    return t[:80] or "item"


class ReconBundle:
    def __init__(self, path: Path, run_id: str = "", target: str = "", goal: str = ""):
        self.path = Path(path)
        self.run_id = run_id or self.path.stem
        self.target = target
        self.goal = goal
        self.nodes: list[dict[str, Any]] = []
        self.edges: list[dict[str, Any]] = []
        self.open_questions: list[dict[str, Any]] = []
        self.negative_results: list[dict[str, Any]] = []

    @classmethod
    def load(cls, path: Path) -> "ReconBundle":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        obj = cls(path, raw.get("run_id", ""), raw.get("target", ""), raw.get("goal", ""))
        obj.nodes = raw.get("nodes") or []
        obj.edges = raw.get("edges") or []
        obj.open_questions = raw.get("open_questions") or []
        obj.negative_results = raw.get("negative_results") or []
        return obj

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "schema_version": "0.1",
            "run_id": self.run_id,
            "target": self.target,
            "goal": self.goal,
            "nodes": self.nodes,
            "edges": self.edges,
            "open_questions": self.open_questions,
            "negative_results": self.negative_results,
        }
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def add_node(self, node_type: str, local_id: str, label: str, attributes: dict,
                 status: str = "observed", confidence: float = 0.5, evidence: str = "") -> dict:
        if node_type not in NODE_TYPES:
            raise ValueError("unknown node type: %s" % node_type)
        if status not in STATUSES:
            raise ValueError("unknown status: %s" % status)
        nid = local_id.strip() if local_id and local_id.strip() else node_type.lower() + ":" + _slug(label)
        existing = next((n for n in self.nodes if n.get("id") == nid), None)
        ev = _as_list(evidence)
        if existing:
            existing["attributes"].update(attributes or {})
            existing["label"] = label or existing.get("label", "")
            existing["status"] = status
            existing["confidence"] = float(confidence)
            existing["evidence"] = sorted(set(existing.get("evidence", []) + ev))
            node = existing
        else:
            node = {
                "id": nid,
                "type": node_type,
                "label": label or nid,
                "status": status,
                "confidence": float(confidence),
                "attributes": attributes or {},
                "evidence": ev,
                "provenance": {"agent": "collector", "run_id": self.run_id},
            }
            self.nodes.append(node)
        self.save()
        return node

    def add_edge(self, source: str, target: str, relation: str,
                 status: str = "inferred", confidence: float = 0.5, evidence: str = "") -> dict:
        if relation not in EDGE_TYPES:
            raise ValueError("unknown relation: %s" % relation)
        if status not in STATUSES:
            raise ValueError("unknown status: %s" % status)
        edge = {
            "source": source,
            "target": target,
            "type": relation,
            "status": status,
            "confidence": float(confidence),
            "evidence": _as_list(evidence),
        }
        if not any(e.get("source") == source and e.get("target") == target and e.get("type") == relation for e in self.edges):
            self.edges.append(edge)
            self.save()
        return edge

    def add_question(self, question: str, source_nodes: str = "") -> None:
        self.open_questions.append({
            "id": "q%03d" % (len(self.open_questions) + 1),
            "question": question,
            "source_nodes": _as_list(source_nodes),
            "status": "open",
        })
        self.save()

    def add_negative(self, direction: str, reason: str, evidence: str = "") -> None:
        self.negative_results.append({
            "id": "n%03d" % (len(self.negative_results) + 1),
            "direction": direction,
            "reason": reason,
            "evidence": _as_list(evidence),
        })
        self.save()


class ExplorationGraph:
    """Per-task reasoning/exploration graph.

    It is deliberately separate from the global asset graph:
    - Goal / Intent / Hypothesis / Action / Observation / Negative / OpenQuestion
    - execution outcomes and failed directions live here, not in assets.json
    """

    def __init__(self, path: Path, run_id: str = "", target: str = "", goal: str = ""):
        self.path = Path(path)
        self.run_id = run_id or self.path.parent.name
        self.target = target
        self.goal = goal
        self.nodes: list[dict[str, Any]] = []
        self.edges: list[dict[str, Any]] = []
        self._step_intent: dict[int, str] = {}

    @classmethod
    def load(cls, path: Path, run_id: str = "", target: str = "", goal: str = "") -> "ExplorationGraph":
        p = Path(path)
        if not p.exists():
            obj = cls(p, run_id, target, goal)
            obj.ensure_goal()
            return obj
        raw = json.loads(p.read_text(encoding="utf-8"))
        obj = cls(p, raw.get("run_id", run_id), raw.get("target", target), raw.get("goal", goal))
        obj.nodes = raw.get("nodes") or []
        obj.edges = raw.get("edges") or []
        return obj

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "schema_version": "0.1",
            "run_id": self.run_id,
            "target": self.target,
            "goal": self.goal,
            "nodes": self.nodes,
            "edges": self.edges,
            "stats": {
                "nodes": len(self.nodes),
                "edges": len(self.edges),
                "by_type": {t: sum(1 for n in self.nodes if n.get("type") == t) for t in sorted({n.get("type") for n in self.nodes})},
            },
        }
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _add(self, node: dict) -> dict:
        self.nodes.append(node)
        self.save()
        return node

    def _edge(self, source: str, target: str, etype: str, label: str = "") -> None:
        if not any(e.get("source") == source and e.get("target") == target and e.get("type") == etype for e in self.edges):
            self.edges.append({"source": source, "target": target, "type": etype, "label": label})
            self.save()

    def ensure_goal(self) -> None:
        if not any(n.get("id") == "goal" for n in self.nodes):
            self._add({
                "id": "goal", "type": "Goal", "label": self.goal or "goal",
                "status": "open", "confidence": 1.0,
                "attributes": {"goal": self.goal, "target": self.target},
                "evidence": [], "state": "open",
            })

    def add_question(self, question: str, source_nodes: str = "") -> dict:
        nid = "q%03d" % (sum(1 for n in self.nodes if n.get("type") == "OpenQuestion") + 1)
        return self._add({
            "id": nid, "type": "OpenQuestion", "label": question,
            "status": "open", "confidence": 0.5,
            "attributes": {"question": question, "source_nodes": _as_list(source_nodes)},
            "evidence": [], "state": "open",
        })

    def add_negative(self, direction: str, reason: str, evidence: str = "") -> dict:
        nid = "neg%03d" % (sum(1 for n in self.nodes if n.get("type") == "NegativeResult") + 1)
        return self._add({
            "id": nid, "type": "NegativeResult", "label": direction,
            "status": "blocked", "confidence": 0.7,
            "attributes": {"direction": direction, "reason": reason, "scope": "task-scoped"},
            "evidence": _as_list(evidence), "state": "blocked",
        })

    def add_plan(self, step: int, plan: dict) -> None:
        hid = "hyp%03d" % step
        iid = "intent%03d" % step
        k = 2
        while any(n.get("id") == iid for n in self.nodes):
            iid = "intent%03d-%d" % (step, k); k += 1
        k = 2
        while any(n.get("id") == hid for n in self.nodes):
            hid = "hyp%03d-%d" % (step, k); k += 1
        problem = plan.get("problem") or plan.get("task") or ""
        scheme = plan.get("scheme") or plan.get("task") or ""
        success = plan.get("success_criteria") or plan.get("verification") or []
        if isinstance(success, str):
            success = _as_list(success)
        soft = int(plan.get("soft_budget_s") or plan.get("budget_s") or 120)
        hard = int(plan.get("hard_budget_s") or (soft + 60))
        self._add({
            "id": hid, "type": "Hypothesis",
            "label": str(plan.get("hypothesis") or "")[:160],
            "status": "proposed", "confidence": 0.5,
            "attributes": {"hypothesis": plan.get("hypothesis") or "", "problem": problem, "scheme": scheme, "step": step},
            "evidence": [], "state": "open",
        })
        self._add({
            "id": iid, "type": "Intent",
            "label": str(plan.get("task") or "")[:160],
            "status": "running", "confidence": 0.5,
            "attributes": {
                "task": plan.get("task") or "",
                "verification": plan.get("verification") or "",
                "problem": problem,
                "scheme": scheme,
                "success_criteria": success,
                "soft_budget_s": soft,
                "hard_budget_s": hard,
                "step": step,
            },
            "evidence": [], "state": "running",
        })
        self._step_intent[step] = iid
        self._edge(iid, hid, "derived_from", "intent derived from hypothesis")
        self.save()

    def add_outcome(self, step: int, result: str, status: str = "done", verdict: str = "") -> None:
        iid = self._step_intent.get(step)
        if not iid:
            cands = [n for n in self.nodes if n.get("type") == "Intent" and (n.get("attributes") or {}).get("step") == step]
            iid = cands[-1]["id"] if cands else ("intent%03d" % step)
        aid = "action%03d" % step
        oid = "obs%03d" % step
        k = 2
        while any(n.get("id") == aid for n in self.nodes):
            aid = "action%03d-%d" % (step, k); k += 1
        k = 2
        while any(n.get("id") == oid for n in self.nodes):
            oid = "obs%03d-%d" % (step, k); k += 1
        if not verdict:
            verdict = "inconclusive" if "超时" in str(result or "") else "observed"
        self._add({
            "id": aid, "type": "Action", "label": "Operator #%d" % step,
            "status": status, "confidence": 0.8,
            "attributes": {"step": step, "verdict": verdict, "result_excerpt": str(result or "")[:500]},
            "evidence": [], "state": status,
        })
        self._add({
            "id": oid, "type": "Observation",
            "label": str(result or "")[:160],
            "status": "observed", "confidence": 0.8,
            "attributes": {"result": str(result or ""), "step": step, "verdict": verdict},
            "evidence": [], "state": "observed",
        })
        self._edge(iid, aid, "tests", "operator action")
        self._edge(aid, oid, "yields", "observation")
        # update intent state
        for n in self.nodes:
            if n.get("id") == iid:
                n["status"] = status
                n["state"] = status
                n.setdefault("attributes", {})["verdict"] = verdict
        self.save()

    def add_observation(self, summary: str, evidence: str = "", verdict: str = "inconclusive") -> dict:
        """Incremental observation written while an Operator is still running."""
        nid = "note%03d" % (sum(1 for n in self.nodes if n.get("id", "").startswith("note")) + 1)
        return self._add({
            "id": nid, "type": "Observation", "label": str(summary or "")[:160],
            "status": "observed", "confidence": 0.7,
            "attributes": {"summary": summary, "verdict": verdict, "source": "incremental"},
            "evidence": _as_list(evidence), "state": "observed",
        })

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "run_id": self.run_id,
            "target": self.target,
            "goal": self.goal,
            "nodes": self.nodes,
            "edges": self.edges,
            "stats": {
                "nodes": len(self.nodes),
                "edges": len(self.edges),
                "by_type": {t: sum(1 for n in self.nodes if n.get("type") == t) for t in sorted({n.get("type") for n in self.nodes})},
            },
        }


def seed_exploration(bundle_path: Path, exploration_path: Path | None = None) -> ExplorationGraph:
    b = ReconBundle.load(bundle_path)
    ep = Path(exploration_path) if exploration_path else Path(bundle_path).with_name("exploration.json")
    g = ExplorationGraph.load(ep, run_id=b.run_id, target=b.target, goal=b.goal)
    g.ensure_goal()
    for q in b.open_questions:
        g.add_question(str(q.get("question", "")), ",".join(q.get("source_nodes") or []))
    for n in b.negative_results:
        g.add_negative(str(n.get("direction", "")), str(n.get("reason", "")), ",".join(n.get("evidence") or []))
    g.save()
    return g


def _as_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        return [str(x) for x in value if str(x).strip()]
    return [x.strip() for x in str(value).split(",") if x.strip()]


def build_assets(bundle_path: Path) -> dict[str, Any]:
    b = ReconBundle.load(bundle_path)
    ids = {n["id"] for n in b.nodes}
    valid_edges = [e for e in b.edges if e.get("source") in ids and e.get("target") in ids]
    counts: dict[str, int] = {}
    for n in b.nodes:
        counts[n.get("type", "?")] = counts.get(n.get("type", "?"), 0) + 1
    return {
        "schema_version": "0.1",
        "run_id": b.run_id,
        "target": b.target,
        "goal": b.goal,
        "nodes": b.nodes,
        "edges": valid_edges,
        "stats": {"nodes": len(b.nodes), "edges": len(valid_edges), "by_type": counts},
        "source_bundle": str(bundle_path),
    }


def save_assets(bundle_path: Path, assets_path: Path | None = None) -> dict[str, Any]:
    assets = build_assets(bundle_path)
    out = Path(assets_path) if assets_path else Path(bundle_path).with_name("assets.json")
    out.write_text(json.dumps(assets, ensure_ascii=False, indent=2), encoding="utf-8")
    ep = out.with_name("exploration.json")
    if not ep.exists():
        seed_exploration(bundle_path, ep)
    return assets
