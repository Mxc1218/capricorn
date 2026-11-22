"""看提示词 —— 每一轮到底发了什么。

用法：
    python -m agentlab.prompts --run bench/runs/a-05            # 列出所有快照
    python -m agentlab.prompts --run bench/runs/a-05 --show 3    # 看第 3 份
    python -m agentlab.prompts --run bench/runs/a-05 --show 3 --full   # 不截断
    python -m agentlab.prompts --run bench/runs/a-05 --role planner     # 只看规划者
    python -m agentlab.prompts --run bench/runs/a-05 --diff 2 3         # 比较两轮
    python -m agentlab.prompts --templates                       # 看模板本体
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def load(run_dir: Path) -> list[dict]:
    pdir = run_dir / "prompts"
    if not pdir.exists():
        return []
    out = []
    for f in sorted(pdir.glob("*.json")):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            pass
    return out


def summarize(rec: dict) -> str:
    msgs = rec.get("messages") or []
    total = sum(len(m.get("content") or "") for m in msgs)
    u = rec.get("usage") or {}
    first_user = next((m for m in msgs if m.get("role") == "user"), {})
    head = (first_user.get("content") or "").strip().splitlines()
    title = head[0][:60] if head else ""
    return "%4d  %-8s %6d 字  %5.1fs  prompt=%s  | %s" % (
        rec.get("seq", 0), rec.get("role", "?"), total, rec.get("duration_s", 0),
        u.get("prompt", "?"), title)


def show(rec: dict, full: bool = False, limit: int = 3000) -> None:
    print("=" * 78)
    print("序号 %s | 角色 %s | 模型 %s | 耗时 %.1fs | usage %s"
          % (rec.get("seq"), rec.get("role"), rec.get("model"),
             rec.get("duration_s", 0), rec.get("usage")))
    if rec.get("tools"):
        print("工具：%s" % ", ".join(rec["tools"]))
    print("=" * 78)
    for i, m in enumerate(rec.get("messages") or []):
        role = m.get("role")
        content = m.get("content") or ""
        print("\n--- [%d] %s (%d 字) ---" % (i, role, len(content)))
        if not full and len(content) > limit:
            print(content[:limit])
            print("\n…（还有 %d 字，加 --full 看全部）…" % (len(content) - limit))
        else:
            print(content)
        for tc in (m.get("tool_calls") or []):
            print("  → 调用 %s(%s)" % (tc.get("name"), (tc.get("arguments") or "")[:200]))
    print("\n--- 模型回复 ---")
    print(rec.get("response") or "(空)")


def diff(a: dict, b: dict) -> None:
    ma = "\n".join((m.get("content") or "") for m in a.get("messages") or [])
    mb = "\n".join((m.get("content") or "") for m in b.get("messages") or [])
    print("序号 %s vs %s：%d 字 vs %d 字（差 %+d）"
          % (a.get("seq"), b.get("seq"), len(ma), len(mb), len(mb) - len(ma)))
    import difflib

    for line in list(difflib.unified_diff(ma.splitlines(), mb.splitlines(),
                                          lineterm="", n=1))[:200]:
        print(line[:200])


def templates() -> None:
    from .planner import PROMPT

    print("=" * 78)
    print("规划者模板（planner.PROMPT）—— {goal} {board} {tasks} {max_new} 是占位符")
    print("=" * 78)
    print(PROMPT)
    print()
    print("=" * 78)
    print("执行者 brief 模板在 orchestrator._run_task 里（内联字符串）")
    print("system prompt 模板在 loop.py 的 _env_block / run 方法里")
    print("=" * 78)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="看每一轮实际发给模型的提示词")
    ap.add_argument("--run", default="", help="跑分目录，如 bench/runs/a-05")
    ap.add_argument("--show", type=int, default=0, help="看第几号快照")
    ap.add_argument("--role", default="", help="只列某个角色：planner / worker")
    ap.add_argument("--diff", nargs=2, type=int, metavar=("A", "B"))
    ap.add_argument("--full", action="store_true", help="不截断")
    ap.add_argument("--templates", action="store_true", help="打印模板本体")
    args = ap.parse_args(argv)

    if args.templates:
        templates()
        return 0

    if not args.run:
        ap.print_help()
        return 0

    recs = load(Path(args.run))
    if not recs:
        print("%s/prompts 里没有快照。跑一轮就会有。" % args.run)
        return 1

    if args.role:
        recs = [r for r in recs if r.get("role") == args.role]

    if args.diff:
        byseq = {r.get("seq"): r for r in recs}
        a, b = byseq.get(args.diff[0]), byseq.get(args.diff[1])
        if a and b:
            diff(a, b)
        else:
            print("找不到这两个序号")
        return 0

    if args.show:
        rec = next((r for r in recs if r.get("seq") == args.show), None)
        if rec:
            show(rec, full=args.full)
        else:
            print("找不到序号 %d" % args.show)
        return 0

    print("%4s  %-8s %8s %7s  %s" % ("序号", "角色", "长度", "耗时", "prompt tokens | 开头"))
    for r in recs:
        print(summarize(r))
    print("\n共 %d 份快照。用 --show N 看详情，--diff A B 比较两轮。" % len(recs))
    return 0


if __name__ == "__main__":
    sys.exit(main())