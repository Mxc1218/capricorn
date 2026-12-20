"""Attempt records for the single-source-of-truth runtime.

Intent = legacy TaskStore task (tNNN).
Attempt = execution unit (tNNN:1), and core Task id is the Attempt id.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

ACTIVE_ATTEMPT = {"queued", "running", "reviewing"}
_MODEL_LOCK = threading.RLock()


@dataclass
class Attempt:
    id: str
    intent_id: str
    attempt_no: int
    method: str
    status: str = "queued"
    max_actions: int = 4
    result: str = ""
    produced_facts: list[str] = field(default_factory=list)
    source_event_id: str = ""
    created: float = 0.0
    started: float = 0.0
    ended: float = 0.0


class AttemptStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _load(self):
        out = {}
        if not self.path.exists():
            return out
        for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
                obj = Attempt(**row)
            except Exception:
                continue
            out[obj.id] = obj
        return out

    def _write(self, obj):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(obj), ensure_ascii=False) + "\n")

    def get(self, oid):
        return self._load().get(oid)

    def all(self):
        return list(self._load().values())

    def ensure_legacy_attempt(self, intent_id: str, method: str,
                              max_actions: int = 4,
                              source_event_id: str = "",
                              max_attempts: int = 3) -> dict:
        """Create the next attempt for a legacy intent; one active at a time."""
        with _MODEL_LOCK, self._lock:
            rows = self._load()
            if source_event_id:
                for a in rows.values():
                    if a.source_event_id == source_event_id:
                        return {"result": "IDEMPOTENT", "attempt": a,
                                "attempt_id": a.id, "intent_id": intent_id}
            for a in rows.values():
                if a.intent_id == intent_id and a.status in ACTIVE_ATTEMPT:
                    return {"result": "REUSED_ACTIVE", "attempt": a,
                            "attempt_id": a.id, "intent_id": intent_id}
            nos = [a.attempt_no for a in rows.values() if a.intent_id == intent_id]
            if len(nos) >= int(max_attempts or 3):
                return {"result": "MAX_ATTEMPTS", "attempt": None, "intent_id": intent_id}
            no = (max(nos) + 1) if nos else 1
            a = Attempt(id="%s:%d" % (intent_id, no), intent_id=intent_id,
                        attempt_no=no, method=str(method or "unspecified"),
                        max_actions=int(max_actions or 4), status="queued",
                        source_event_id=str(source_event_id or ""),
                        created=time.time())
            self._write(a)
            return {"result": "CREATED", "attempt": a, "attempt_id": a.id,
                    "intent_id": intent_id}

    def close_active_for_intent(self, intent_id: str, status: str = "done",
                                result: str = "") -> int:
        n = 0
        with _MODEL_LOCK, self._lock:
            for a in self._load().values():
                if a.intent_id == intent_id and a.status in ACTIVE_ATTEMPT:
                    a.status = status
                    a.result = str(result or "")
                    a.ended = time.time()
                    self._write(a)
                    n += 1
        return n

    def start_attempt(self, attempt_id: str) -> Attempt | None:
        with self._lock:
            a = self._load().get(attempt_id)
            if a is None:
                return None
            if a.status == "queued":
                a.status = "running"
                a.started = time.time()
                self._write(a)
            return a

    def close_attempt(self, attempt_id: str, status: str, result: str = "",
                      produced_facts=None) -> Attempt | None:
        with self._lock:
            a = self._load().get(attempt_id)
            if a is None:
                return None
            a.status = status
            a.result = str(result or "")
            a.produced_facts = list(produced_facts or [])
            a.ended = time.time()
            self._write(a)
            return a
