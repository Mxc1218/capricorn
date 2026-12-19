"""Bridge-level granularity policy (P1/P2 hard constraints)."""
from __future__ import annotations

import json
from pathlib import Path

DEFAULTS = {
    "attempt_max_actions": 4,
    "intent_max_attempts": 3,
    "intent_max_total_actions": 12,
    "max_intent_depth": 2,
    "max_active_intents": 6,
    "max_new_intents_per_review": 1,
    "max_active_attempts_per_intent": 1,
}


def load(workdir) -> dict:
    cfg = dict(DEFAULTS)
    try:
        raw = json.loads((Path(workdir) / "granularity.json").read_text(
            encoding="utf-8", errors="replace"))
        for key in cfg:
            if isinstance(raw, dict) and key in raw:
                cfg[key] = raw[key]
    except Exception:
        pass
    return cfg
