"""Export a generic runtime result into Capricorn-owned artifacts.

The first pass writes a separate core_* namespace so old result.json and board
files stay untouched until the adapter's event mapping is complete.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .core import ensure_core

ensure_core()


def export_run_result(workdir: Path | str, result: Any) -> dict[str, Any]:
    workdir = Path(workdir)
    data = result.model_dump(mode="json")
    events = data.pop("events", []) or []
    (workdir / "core_run.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    with (workdir / "core_events.jsonl").open("w", encoding="utf-8") as fh:
        for event in events:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    summary = {
        "success": bool(data.get("success")),
        "reason": data.get("reason") or "",
        "schema_version": data.get("schema_version") or "",
        "final": data.get("final") or {},
        "usage": data.get("usage") or {},
        "workers": data.get("workers") or [],
        "events": len(events),
    }
    (workdir / "core_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
