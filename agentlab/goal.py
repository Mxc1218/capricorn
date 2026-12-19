"""目标定义 —— "这轮算达成"到底看什么。

为什么需要它：不同的靶场、不同的题，"达成"的东西不一样。
    TSecBench   flag{uuid}
    HTB         /home/<user>/user.txt（32 位十六进制）、/root/root.txt
    自定义      题面里写的某个文件/字符串

如果只认 flag{...}，HTB 那类题会一直显示"未达成"，
而"未达成"会污染后面的统计（产出率、规则校准）。

所以每个 run 目录写一份 target.json：
    {"kind": "flag",  "text": "拿下这道题的全部 flag", "patterns": ["flag\\{...\\}"]}
    {"kind": "user_txt", "text": "拿到 user.txt", "patterns": ["^[0-9a-f]{32}$"]}

没写就按 flag 处理（历史数据都是跑分题）。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

PRESETS = {
    "flag": {
        "text": "拿到题目要求的 flag",
        # URL 编码的也认：实测有题把 flag 放在 Set-Cookie 里（flag%7B...%7D）
        "patterns": [r"flag\{[0-9a-fA-F-]{8,}\}"],
        "decode_url": True,
    },
    "user_txt": {
        "text": "拿到 user.txt（32 位十六进制）",
        "patterns": [r"\b[0-9a-f]{32}\b"],
        "decode_url": False,
    },
    "root_txt": {
        "text": "拿到 root.txt（32 位十六进制）",
        "patterns": [r"\b[0-9a-f]{32}\b"],
        "decode_url": False,
    },
    "custom": {"text": "", "patterns": [], "decode_url": False},
}


def _url_decode(text: str) -> str:
    return (text.replace("%7B", "{").replace("%7b", "{")
                .replace("%7D", "}").replace("%7d", "}"))


@dataclass
class GoalSpec:
    kind: str = "flag"
    text: str = ""
    patterns: list = field(default_factory=list)
    decode_url: bool = True

    @staticmethod
    def preset(kind: str) -> "GoalSpec":
        p = PRESETS.get(kind) or PRESETS["flag"]
        return GoalSpec(kind=kind, text=p["text"], patterns=list(p["patterns"]),
                        decode_url=bool(p.get("decode_url")))

    @staticmethod
    def load(run_dir: Path | str, default: str = "flag") -> "GoalSpec":
        path = Path(run_dir) / "target.json"
        if not path.exists():
            return GoalSpec.preset(default)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return GoalSpec.preset(default)
        base = PRESETS.get(data.get("kind") or default) or PRESETS["flag"]
        return GoalSpec(
            kind=data.get("kind") or default,
            text=data.get("text") or base["text"],
            patterns=list(data.get("patterns") or base["patterns"]),
            decode_url=bool(data.get("decode_url", base.get("decode_url", False))),
        )

    def find_all(self, text: str) -> list:
        """返回这段文本里命中的所有目标物（去重、保序）。"""
        if not text:
            return []
        body = _url_decode(text) if self.decode_url else text
        out = []
        for pat in self.patterns:
            try:
                for m in re.finditer(pat, body):
                    v = m.group(0)
                    if v not in out:
                        out.append(v)
            except re.error:
                continue
        return out

    def find_one(self, text: str) -> str:
        hits = self.find_all(text)
        return hits[0] if hits else ""


def write_spec(run_dir: Path | str, kind: str, text: str = "", patterns=None) -> Path:
    """给一轮跑分写目标定义。跑分脚本在开始时调用。"""
    base = PRESETS.get(kind) or PRESETS["flag"]
    path = Path(run_dir) / "target.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "kind": kind,
        "text": text or base["text"],
        "patterns": list(patterns or base["patterns"]),
        "decode_url": bool(base.get("decode_url")),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return path