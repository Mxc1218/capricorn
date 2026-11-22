"""提示词记录器 —— 把每一次发给模型的完整请求落盘，供人查看和调优。

为什么需要：
    提示词工程靠"改一版、看效果"，但如果看不到实际发出去的东西，
    就只能靠猜 —— 占位符渲染错了、黑板太长把关键信息挤出窗口、
    上下文里混进上一轮的残留，这些都看不见。

落盘位置：<run_dir>/prompts/<序号>-<角色>.json
    {seq, role, model, temperature, messages, tools, response, usage, ts, duration}

为什么单独放文件而不是塞进 traces：
    trace 是"发生了什么"的流水，prompts 是"喂了什么"的快照，
    两者的保留策略和查看方式都不一样。而且提示词可能很大，塞进 trace 会淹没其它事件。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

MAX_CHARS = 200_000   # 单份快照上限，防止异常长的上下文把磁盘写爆


class PromptRecorder:
    """线程安全地记录每次模型调用。

    role 用来区分【规划者】和【执行者】：调提示词时通常只关心其中一类。
    """

    def __init__(self, out_dir: Path | str | None, role: str = "worker"):
        self.dir = Path(out_dir) if out_dir else None
        self.role = role
        self._lock = threading.Lock()
        self._seq = 0
        if self.dir:
            self.dir.mkdir(parents=True, exist_ok=True)
            # 续跑时接着编号，不要覆盖上一轮的记录
            existing = [int(p.name.split("-")[0]) for p in self.dir.glob("*.json")
                        if p.name.split("-")[0].isdigit()]
            self._seq = max(existing) if existing else 0

    def record(self, model: str, messages: list, response: str,
               usage=None, tools=None, duration: float = 0.0) -> Path | None:
        if not self.dir:
            return None
        with self._lock:
            self._seq += 1
            seq = self._seq
        path = self.dir / ("%04d-%s.json" % (seq, self.role))
        payload = {
            "seq": seq,
            "role": self.role,
            "model": model,
            "ts": time.time(),
            "duration_s": round(duration, 2),
            "messages": _trim(messages),
            "tools": [t.get("function", {}).get("name") for t in (tools or [])],
            "response": (response or "")[:MAX_CHARS],
            "usage": usage,
        }
        try:
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            return None
        return path


def _trim(messages: list) -> list:
    """单条消息过长时截断，但保留头尾 —— 中间通常是大段工具输出。

    ★ 截断要留标记：看的人必须知道"这里被我截了"，否则会误判模型漏读。
    """
    out = []
    for m in messages:
        content = m.get("content") or ""
        if len(content) > 8000:
            content = (content[:5000] +
                       "\n\n…（此处省略 %d 字符）…\n\n" % (len(content) - 6500) +
                       content[-1500:])
        item = {"role": m.get("role"), "content": content}
        if m.get("tool_calls"):
            item["tool_calls"] = [
                {"name": tc.get("function", {}).get("name"),
                 "arguments": (tc.get("function", {}).get("arguments") or "")[:2000]}
                for tc in m["tool_calls"]]
        out.append(item)
    return out