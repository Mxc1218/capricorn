"""作业纪律片段：按相位加载，来自 Lucy/Cairn 的 reason/explore 契约（已压缩）。"""
from pathlib import Path

DIR = Path(__file__).resolve().parent


def load(phase: str) -> str:
    p = DIR / (phase + ".md")
    try:
        return p.read_text(encoding="utf-8").strip()
    except Exception:
        return ""
