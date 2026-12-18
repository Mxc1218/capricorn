"""Expose a Capricorn run directory as the generic runtime environment view."""
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .core import ensure_core

ensure_core()

from engine.runtime import Snapshot  # noqa: E402


def _load_json(path: Path, default: Any) -> Any:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw
    except Exception:
        return default


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return rows
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except Exception:
            continue
        if isinstance(value, dict):
            rows.append(value)
    return rows


def _fold(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Latest record per id, preserving first-seen order."""
    folded: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row.get("id") or "")
        if not key:
            continue
        folded[key] = {**folded.get(key, {}), **row}
    return list(folded.values())


def _plain(value: Any) -> Any:
    """Convert frozen runtime mappings/tuples back to JSON-friendly values."""
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(v) for v in value]
    return value


def _text_file(path: Path, limit: int = 4000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def build_capricorn_snapshot(workdir: Path | str) -> dict[str, Any]:
    """Read the current shared state from a Capricorn work directory.

    The adapter is intentionally read-only: real actions remain tools and write
    their observations back to the same directory, so the next snapshot sees
    them.  No agent position or private session state is put in the snapshot.
    """
    workdir = Path(workdir)
    target = _load_json(workdir / "target.json", {}) or {}
    run = _load_json(workdir / "run.json", {}) or {}
    result = _load_json(workdir / "result.json", {}) or {}
    goal_state = _load_json(workdir / "goal.json", {}) or {}
    if not goal_state and isinstance(run.get("goal"), dict):
        goal_state = dict(run["goal"])

    facts = _read_jsonl(workdir / "board.jsonl")
    tasks = _fold(_read_jsonl(workdir / "tasks.jsonl"))
    hypotheses = _fold(_read_jsonl(workdir / "hypotheses.jsonl"))
    assets = _read_jsonl(workdir / "assets.jsonl")
    claims = _read_jsonl(workdir / "goal_claims.jsonl")

    compact_facts = [
        {
            "id": f.get("id", ""),
            "kind": f.get("kind", ""),
            "content": str(f.get("content", ""))[:4000],
            "refs": f.get("refs", []) or [],
            "produced_by": f.get("produced_by", ""),
            "evidence_status": f.get("evidence_status", "unverified"),
            "source": f.get("source", ""),
        }
        for f in facts
    ]
    compact_tasks = [
        {k: t.get(k) for k in ("id", "title", "detail", "status", "worker",
                               "from_facts", "hypothesis", "produced", "result",
                               "verdict", "created", "started_at", "ended_at", "updated")
         if k in t}
        for t in tasks
    ]
    compact_hyps = [
        {k: h.get(k) for k in ("id", "claim", "class", "status", "proposed_by",
                               "owner", "basis", "consumer", "test_plan",
                               "success_criteria", "kill_criteria", "created", "updated")
         if k in h}
        for h in hypotheses
    ]

    state = {
        "target": run.get("target") or result.get("target") or "",
        "goal": target.get("text") or result.get("goal") or "",
        "goal_state": goal_state,
        "finished": bool(run.get("finished")),
        "reason": run.get("reason") or "",
        "elapsed_s": run.get("elapsed_s") or result.get("elapsed_s") or 0,
        "counts": {
            "facts": len(facts),
            "tasks": len(tasks),
            "hypotheses": len(hypotheses),
            "assets": len(assets),
        },
    }
    evidence = {
        "target_spec": target,
        "goal_state": goal_state,
        "facts": compact_facts,
        "tasks": compact_tasks,
        "hypotheses": compact_hyps,
        "assets": assets,
        "goal_claims": claims[-50:],
        "flag_file": _text_file(workdir / "flag.txt"),
        "run": {
            "target": run.get("target") or "",
            "finished": bool(run.get("finished")),
            "reason": run.get("reason") or "",
            "elapsed_s": run.get("elapsed_s") or 0,
            "preflight": run.get("preflight") or {},
        },
        "result": {
            "goal": result.get("goal") or "",
            "flag": result.get("flag") or "",
            "flag_kind": result.get("flag_kind") or "",
            "decided_by": result.get("decided_by") or "",
            "goal_state": result.get("goal_state") or {},
            "timed_out": bool(result.get("timed_out")),
        },
    }
    return {"state": state, "evidence": evidence}


class CapricornEnvironment:
    """Minimal Environment implementation for the generic agent runtime."""

    def __init__(self, workdir: Path | str):
        self.workdir = Path(workdir)

    def snapshot(self) -> Snapshot:
        data = build_capricorn_snapshot(self.workdir)
        return Snapshot(state=data["state"], evidence=data["evidence"])
