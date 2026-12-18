"""Load the vendored Fenliu engine core.

The core is kept as an external dependency (vendor wheel).  This module only
makes the import reproducible in both the Windows workspace and WSL tests.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WHEEL = REPO_ROOT / "vendor" / "fenliu_agent_engine-0.4.0-py3-none-any.whl"


def ensure_core() -> None:
    if WHEEL.exists():
        value = str(WHEEL)
        if value not in sys.path:
            sys.path.insert(0, value)
    try:
        import engine.runtime  # noqa: F401
    except ImportError as exc:  # pragma: no cover - defensive message
        raise ImportError(
            "fenliu core is unavailable; keep the vendored wheel in vendor/ "
            "or install fenliu-agent-engine==0.4.0"
        ) from exc
