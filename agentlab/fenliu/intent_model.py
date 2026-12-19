"""P1 Intent/Attempt model, independent of Fenliu core Task lifecycle.

This module is deliberately additive.  The current runtime still maps a core
Task to an intent while the new model is validated through tests and replay;
switching the runtime to core Task = Attempt is a separate step.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

ACTIVE_ATTEMPT = {"queued", "running", "reviewing"}
_MODEL_LOCK = threading.RLock()
TERMINAL_INTENT = {"resolved", "inconclusive", "failed", "cancelled"}


@dataclass
class Intent:
    id: str
    objective: str
    completion_criteria: list[str] = field(default_factory=list)
    hypothesis_ids: list[str] = field(default_factory=list)
    from_facts: list[str] = field(default_factory=list)
    scope_id: str = ""
    canonical_key: str = ""
    status: str = "pending"
    max_attempts: int = 3
    max_total_actions: int = 10
    attempt_count: int = 0
    source_event_id: str = ""
    created: float = 0.0
    updated: float = 0.0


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


def _norm(value) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def canonical_key(spec: dict) -> str:
    """Stable target identity; deliberately excludes title/tools/hypothesis ids."""
    checks = spec.get("required_checks") or []
    fields = {
        "scope_id": _norm(spec.get("scope_id")),
        "operation": _norm(spec.get("operation") or spec.get("objective")),
        "subject_ref": _norm(spec.get("subject_ref")),
        "input_contract": _norm(spec.get("input_contract")),
        "output_contract": _norm(spec.get("output_contract")),
        "required_checks": sorted(_norm(x) for x in checks if str(x).strip()),
        "completion_criteria": sorted(_norm(x) for x in (spec.get("completion_criteria") or []) if str(x).strip()),
    }
    import hashlib
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class _Store:
    def __init__(self, path, cls):
        self.path = Path(path)
        self.cls = cls
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _load(self):
        out = {}
        if not self.path.exists():
            return out
        for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
                obj = self.cls(**row)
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


class IntentStore(_Store):
    def __init__(self, path):
        super().__init__(path, Intent)

    def _next_id(self, rows):
        nums = []
        for i in rows:
            tail = i.id[1:] if i.id.startswith("I") else ""
            if tail.isdigit():
                nums.append(int(tail))
        return "I%03d" % ((max(nums) + 1) if nums else 1)

    def ensure_intent(self, spec: dict, source_event_id: str = "") -> dict:
        objective = str(spec.get("objective") or "").strip()
        if not objective:
            raise ValueError("objective is required")
        key = canonical_key(spec)
        with _MODEL_LOCK, self._lock:
            rows = self._load()
            if source_event_id:
                for i in rows.values():
                    if i.source_event_id == source_event_id:
                        return {"result": "IDEMPOTENT", "intent": i,
                                "intent_id": i.id, "canonical_key": i.canonical_key}
            for i in rows.values():
                if i.canonical_key != key:
                    continue
                if i.status == "resolved":
                    return {"result": "ALREADY_RESOLVED", "intent": i,
                            "intent_id": i.id, "canonical_key": key}
                if i.status == "exhausted":
                    return {"result": "ALREADY_EXHAUSTED", "intent": i,
                            "intent_id": i.id, "canonical_key": key}
                return {"result": "REUSED", "intent": i,
                        "intent_id": i.id, "canonical_key": key}
            now = time.time()
            intent = Intent(
                id=self._next_id(rows), objective=objective,
                completion_criteria=[str(x) for x in (spec.get("completion_criteria") or [])],
                hypothesis_ids=[str(x) for x in (spec.get("hypothesis_ids") or [])],
                from_facts=[str(x) for x in (spec.get("from_facts") or [])],
                scope_id=str(spec.get("scope_id") or ""),
                canonical_key=key,
                max_attempts=int(spec.get("max_attempts") or 3),
                max_total_actions=int(spec.get("max_total_actions") or 10),
                source_event_id=str(source_event_id or ""),
                status="pending", created=now, updated=now,
            )
            self._write(intent)
            return {"result": "CREATED", "intent": intent,
                    "intent_id": intent.id, "canonical_key": key}

    def set_status(self, intent_id: str, status: str) -> Intent | None:
        with self._lock:
            i = self._load().get(intent_id)
            if i is None:
                return None
            i.status = status
            i.updated = time.time()
            self._write(i)
            return i


class AttemptStore(_Store):
    def __init__(self, path):
        super().__init__(path, Attempt)

    def _ensure_attempt(self, intent: Intent, method: str, max_actions: int,
                        source_event_id: str, rows: dict) -> dict:
        if source_event_id:
            for a in rows.values():
                if a.source_event_id == source_event_id:
                    return {"result": "IDEMPOTENT", "attempt": a,
                            "attempt_id": a.id, "intent_id": intent.id}
        for a in rows.values():
            if a.intent_id == intent.id and a.status in ACTIVE_ATTEMPT:
                return {"result": "REUSED_ACTIVE", "attempt": a,
                        "attempt_id": a.id, "intent_id": intent.id}
        if intent.status in TERMINAL_INTENT:
            return {"result": "INTENT_CLOSED", "attempt": None, "intent_id": intent.id}
        if intent.attempt_count >= intent.max_attempts:
            return {"result": "MAX_ATTEMPTS", "attempt": None, "intent_id": intent.id}
        no = intent.attempt_count + 1
        a = Attempt(id="%s:%d" % (intent.id, no), intent_id=intent.id,
                    attempt_no=no, method=str(method or "unspecified"),
                    max_actions=int(max_actions or 4),
                    status="queued", source_event_id=str(source_event_id or ""),
                    created=time.time())
        return {"result": "CREATED", "attempt": a, "attempt_id": a.id,
                "intent_id": intent.id}

    def ensure_attempt(self, intent_store: IntentStore, intent_id: str,
                       method: str, max_actions: int = 4,
                       source_event_id: str = "") -> dict:
        """Atomically create at most one active attempt for an intent."""
        # Both stores are bridged under a single process lock in the first
        # version; the JSONL files remain the source of truth.
        with _MODEL_LOCK, self._lock:
            intent = intent_store.get(intent_id)
            if intent is None:
                return {"result": "INTENT_NOT_FOUND", "attempt": None}
            rows = self._load()
            out = self._ensure_attempt(intent, method, max_actions, source_event_id, rows)
            if out["result"] == "CREATED":
                self._write(out["attempt"])
                intent.attempt_count += 1
                intent.updated = time.time()
                intent_store._write(intent)
            return out

    def ensure_legacy_attempt(self, intent_id: str, method: str,
                              max_actions: int = 4,
                              source_event_id: str = "",
                              max_attempts: int = 3) -> dict:
        """Create an attempt for a legacy (TaskStore) intent.

        Used by the runner cut-over before the whole graph is migrated to
        IntentStore.  The one-active-attempt invariant is still enforced.
        """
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
        """Close the active attempt before a continuation is materialized."""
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
