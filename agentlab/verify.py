"""验证者（代码版）—— 只做确定性检查，不打分、不猜。

为什么先做代码版：
    一个任务"成没成"有 4/5 是确定性判断（依据存在吗、产出归属对不对、
    flag 格式合法吗、标题重复吗）。这些用代码做零错误、零成本、毫秒级；
    交给模型反而引入不确定性 —— 而验证者的标签会喂给规则表，
    标签错 = 规则错 = 调度错，是一条污染链。

剩下那 1/5（"这段证据支持这条结论吗"）留给模型，等代码版的数据干净了再说。

产出：<run_dir>/verdicts.jsonl，一行一个任务的判定。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

FLAG_RE = re.compile(r"^[A-Za-z0-9_]{2,20}\{[^}\n]{2,}\}$")
EMPTY_RESULTS = {"", "(无结论)", "无结论"}


def _load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    return out


def fold(rows: list[dict]) -> dict:
    d = {}
    for r in rows:
        d[r.get("id")] = r
    return d


def verify_task(task: dict, facts: dict, seen_titles: dict) -> dict:
    """对一条任务做确定性检查，返回判定记录。"""
    tid = task.get("id", "")
    checks = []

    # 1) 依据的事实必须真实存在
    refs = task.get("from_facts") or []
    missing = [r for r in refs if r not in facts]
    checks.append({"name": "refs_exist", "ok": not missing,
                   "detail": ("缺失: " + ",".join(missing)) if missing else "全部存在"})

    # 2) 产出的归属必须是自己（★ 这是今天修的 bug 的正面检查）
    produced = task.get("produced") or []
    mine = [p for p in produced if facts.get(p, {}).get("produced_by") == tid]
    foreign = [p for p in produced if facts.get(p, {}).get("produced_by") not in (tid, "")]
    checks.append({"name": "attribution", "ok": not foreign,
                   "detail": ("有 %d 条其实属于别的任务" % len(foreign)) if foreign else "归属正确"})

    # 3) 结果字段不能是空的
    result = (task.get("result") or "").strip()
    checks.append({"name": "result_present", "ok": result not in EMPTY_RESULTS,
                   "detail": result[:60] or "结果为空"})

    # 4) 标题不该和更早的任务完全一样（重复派发）
    title = (task.get("title") or "").strip()
    dup = seen_titles.get(title)
    checks.append({"name": "no_duplicate_title", "ok": dup is None,
                   "detail": ("与 %s 同名" % dup) if dup else "唯一"})
    if title and dup is None:
        seen_titles[title] = tid

    # 5) flag 事实的格式要合法
    bad_flags = []
    for p in mine:
        f = facts.get(p) or {}
        if f.get("kind") == "flag":
            body = (f.get("content") or "").split(" ")[0].strip()
            if not FLAG_RE.match(body):
                bad_flags.append(body[:40])
    checks.append({"name": "flag_format", "ok": not bad_flags,
                   "detail": ("可疑: " + ", ".join(bad_flags)) if bad_flags else "无 flag 或格式正常"})

    # -- 判定 --
    status = task.get("status", "")
    failed_checks = [c["name"] for c in checks if not c["ok"]]

    if "refs_exist" in failed_checks:
        verdict, reason = "unsupported", "依据里引用了不存在的事实"
    elif status == "done" and not mine:
        verdict, reason = "unsupported", "标记完成，但黑板里没有它产出的事实"
    elif status == "failed" and not mine:
        verdict, reason = "unsupported", "失败且无产出"
    elif status == "failed" and mine:
        verdict, reason = "partially_supported", "标记失败，但产出了 %d 条事实（可能是超时前拿到的）" % len(mine)
    elif failed_checks:
        verdict, reason = "uncertain", "有检查项未通过：" + ", ".join(failed_checks)
    else:
        verdict, reason = "supported", "完成且产出了 %d 条自己的事实" % len(mine)

    return {
        "ts": time.time(),
        "task_id": tid,
        "title": title,
        "status": status,
        "verdict": verdict,
        "reason": reason,
        "facts_own": mine,
        "facts_foreign": foreign,
        "checks": checks,
        "verifier": "code-v1",
    }


def verify_run(run_dir: Path) -> list[dict]:
    run_dir = Path(run_dir)
    facts = fold(_load_jsonl(run_dir / "board.jsonl"))
    tasks_rows = _load_jsonl(run_dir / "tasks.jsonl")
    tasks = fold(tasks_rows)

    seen_titles: dict = {}
    out = []
    for tid in sorted(tasks):
        out.append(verify_task(tasks[tid], facts, seen_titles))

    p = run_dir / "verdicts.jsonl"
    with p.open("w", encoding="utf-8") as fh:
        for rec in out:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return out


def summarize(verdicts: list[dict]) -> str:
    from collections import Counter

    c = Counter(v["verdict"] for v in verdicts)
    lines = ["任务 %d 条：" % len(verdicts)]
    for k in ("supported", "partially_supported", "uncertain", "unsupported"):
        if c.get(k):
            lines.append("  %-20s %d" % (k, c[k]))
    bad = [v for v in verdicts if v["verdict"] == "unsupported"]
    if bad:
        lines.append("")
        lines.append("  unsupported 的原因：")
        for v in bad[:8]:
            lines.append("    %-6s %-24s %s" % (v["task_id"], v["title"][:22], v["reason"]))
    return "\n".join(lines)


def main(argv=None) -> int:
    import argparse
    import sys

    ap = argparse.ArgumentParser(description="代码验证者：对一轮的任务做确定性判定")
    ap.add_argument("run_dir")
    args = ap.parse_args(argv)

    run_dir = Path(args.run_dir)
    if not run_dir.exists():
        print("没有这个目录：%s" % run_dir)
        return 2
    vs = verify_run(run_dir)
    print(summarize(vs))
    print("\n已写入 %s" % (run_dir / "verdicts.jsonl"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())