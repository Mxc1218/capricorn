"""Raw tool observations kept separate from model-written facts.

A fact is a model's interpretation of evidence.  Tool stdout/stderr remains
raw evidence so it can be reopened without bloating the reasoning graph.
"""
from __future__ import annotations

import json
import time
from pathlib import Path


class EvidenceStore:
    def __init__(self, workdir):
        self.workdir = Path(workdir)
        self.path = self.workdir / "evidence.jsonl"

    def add(self, *, tool: str, arguments, output: str, task_id: str = "") -> str:
        rows = []
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if row.get("id"):
                    rows.append(str(row["id"]))
        nums = [int(x[1:]) for x in rows if x.startswith("e") and x[1:].isdigit()]
        eid = "e%03d" % ((max(nums) + 1) if nums else 1)
        row = {"id": eid, "ts": time.time(), "tool": tool, "task": task_id,
               "arguments": arguments, "output": str(output or "")}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return eid

    def get(self, eid: str):
        if not self.path.exists():
            return None
        for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
            except Exception:
                continue
            if str(row.get("id")) == str(eid):
                return row
        return None
