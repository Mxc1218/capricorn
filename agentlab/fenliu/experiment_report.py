"""Deterministic per-run experiment report."""
from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path


def _json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def _rows(path):
    out = []
    try:
        for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    except OSError:
        pass
    return out


def _fold(rows):
    d = {}
    for r in rows:
        if r.get("id"):
            d[r["id"]] = {**d.get(r["id"], {}), **r}
    return d


def report(workdir: Path):
    work = Path(workdir)
    run = _json(work / "run.json", {})
    meta = _json(work / "run_metadata.json", {})
    result = _json(work / "result.json", {})
    goal = _json(work / "goal.json", {})
    gran = _json(work / "granularity.json", {})
    tasks = _fold(_rows(work / "tasks.jsonl"))
    hyps = _fold(_rows(work / "hypotheses.jsonl"))
    attempts = _fold(_rows(work / "attempts.jsonl"))
    facts = _rows(work / "board.jsonl")
    lines = []
    lines.append("# 实验报告：%s" % work.name)
    lines.append("")
    lines.append("生成时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    lines.append("")
    lines.append("## 运行配置")
    lines.append("")
    goal_text = ""
    try:
        goal_text = (work / "goal.txt").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        pass
    if not goal_text:
        g = run.get("goal")
        goal_text = g if isinstance(g, str) else (g.get("text") if isinstance(g, dict) else "")
    lines.append("- 目标：%s" % goal_text)
    lines.append("- 目标值：%s" % (run.get("target") or result.get("target") or ""))
    lines.append("- Agent 数：%s" % len(run.get("agents") or []))
    lines.append("- Agent：%s" % ", ".join(run.get("agents") or []))
    lines.append("- 模型：%s" % (run.get("model") or meta.get("model") or ""))
    lines.append("- 预算分钟：%s" % ((run.get("budget") or {}).get("total_minutes") or ""))
    lines.append("- 结束原因：%s" % (run.get("reason") or ""))
    lines.append("- 用时（秒）：%s" % (run.get("elapsed_s") or ""))
    lines.append("- 粒度快照：%s" % json.dumps(gran, ensure_ascii=False))
    lines.append("")
    lines.append("## 结果")
    lines.append("")
    lines.append("- 目标达成：%s" % bool(goal.get("achieved")))
    lines.append("- flag：%s" % (goal.get("flag") or result.get("flag") or ""))
    lines.append("")
    lines.append("## 任务与推理图")
    lines.append("")
    lines.append("- Intent / legacy task：%d" % len(tasks))
    lines.append("- 状态：%s" % dict(Counter(t.get("status") for t in tasks.values())))
    lines.append("- 创建来源：%s" % dict(Counter(t.get("source") or "unknown" for t in tasks.values())))
    lines.append("- Attempt 记录：%d" % len(attempts))
    lines.append("- facts：%d" % len(facts))
    lines.append("- hypotheses：%d" % len(hyps))
    lines.append("")
    lines.append("## 任务列表")
    lines.append("")
    lines.append("| ID | 状态 | Worker | 来源 | 标题 |")
    lines.append("|---|---|---|---|---|")
    for t in tasks.values():
        lines.append("| %s | %s | %s | %s | %s |" % (
            t.get("id"), t.get("status"), t.get("worker") or "",
            t.get("source") or "", str(t.get("title") or "")[:90].replace("|", "/")))
    lines.append("")
    lines.append("## 主要问题")
    lines.append("")
    if run.get("reason") == "adapter_error":
        lines.append("- 运行因 adapter_error 提前结束；需检查 bridge_errors.log 中最后异常。")
    if any(t.get("status") == "failed" for t in tasks.values()):
        lines.append("- 存在 failed 任务，见上表。")
    if not goal.get("achieved"):
        lines.append("- 目标未达成。")
    lines.append("")
    return "\n".join(lines)


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("usage: python -m agentlab.fenliu.experiment_report <workdir> [...]")
        return 2
    for item in args:
        work = Path(item)
        out = work / "experiment_report.md"
        out.write_text(report(work), encoding="utf-8")
        print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
