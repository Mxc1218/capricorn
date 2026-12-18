"""Load the vendored Fenliu engine core.

The core is kept as an external dependency (vendor wheel).  This module only
makes the import reproducible in both the Windows workspace and WSL tests.
"""
from __future__ import annotations

import sys
import time
import traceback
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


def log_bridge_error(workdir, where: str, exc: BaseException) -> None:
    """Keep full adapter tracebacks private while the generic core only logs type."""
    try:
        path = Path(workdir) / "bridge_errors.log"
        with path.open("a", encoding="utf-8") as fh:
            fh.write("[%s] %s: %s\n%s\n" % (
                time.strftime("%Y-%m-%d %H:%M:%S"), where, type(exc).__name__,
                "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))))
    except Exception:
        pass
