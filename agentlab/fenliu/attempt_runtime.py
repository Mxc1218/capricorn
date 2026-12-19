"""P2.1 core-Task = Attempt materialization.

The runtime switch still needs the Capricorn graph projection; this module
establishes the stable mapping and one-active-attempt invariant so the runner
can be cut over without re-inventing task identity.
"""
from __future__ import annotations

from .core import ensure_core

ensure_core()

from engine.runtime import Task  # noqa: E402

from .intent_model import ACTIVE_ATTEMPT, AttemptStore, IntentStore


def task_for_attempt(intent: dict, attempt) -> Task:
    return Task(
        id=str(attempt.id),
        payload={
            "kind": "attempt",
            "attempt_id": str(attempt.id),
            "intent_id": str(intent.get("id") if isinstance(intent, dict) else getattr(intent, "id", "")),
            "objective": str(intent.get("objective") if isinstance(intent, dict) else getattr(intent, "objective", "")),
            "method": str(attempt.method),
        },
        roles=frozenset({"executor"}),
    )


def ensure_attempt_task(intent_store: IntentStore, attempt_store: AttemptStore,
                        intent_id: str, method: str, max_actions: int = 4,
                        source_event_id: str = ""):
    intent = intent_store.get(intent_id)
    if intent is None:
        return None, {"result": "INTENT_NOT_FOUND"}
    out = attempt_store.ensure_attempt(intent_store, intent_id, method,
                                       max_actions=max_actions,
                                       source_event_id=source_event_id)
    if out.get("result") != "CREATED":
        return None, out
    return task_for_attempt(intent, out["attempt"]), out


def queued_attempt_tasks(intent_store: IntentStore, attempt_store: AttemptStore):
    tasks = []
    for attempt in attempt_store.all():
        if attempt.status != "queued":
            continue
        intent = intent_store.get(attempt.intent_id)
        if intent is None:
            continue
        tasks.append(task_for_attempt(intent, attempt))
    return tasks
