"""规划者 vs 执行者的 token 对比：摩羯与 Lucy 两套口径归一到一个表。

为什么要这个脚本：
    两边都在记 token，但口径完全不同，直接并排会错：
      摩羯（OpenAI 兼容）：prompt_tokens 里【含】缓存命中（cached 是 prompt 的子集）
                          ⇒ 总输入 = prompt，总处理 = prompt + completion
      Lucy（Claude Code）：input_tokens / cache_read / cache_creation 是【并列】三项
                          ⇒ 总输入 = in + cache_w + cache_r，总处理 = 总输入 + output
    ★ 这个差别不写清楚，就会把"缓存命中的便宜 token"按全价算进总量，结论全错。

用法：
    python -m bench.usage_compare --capricorn bench/runs/e1-01 --capricorn bench/runs/e1-04
    python -m bench.usage_compare --capricorn bench/runs/e1-01 \
        --lucy-ledger /tmp/cairn-token-ledger.jsonl --lucy-db Cairn/datas/cairn/cairn.db \
        --out bench/token-compare.md
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path

FIELDS = ("in", "out", "cache_w", "cache_r")


def load_jsonl(path: Path) -> list[dict]:
    out = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def capricorn_run(run_dir: Path) -> dict:
    """摩羯：worker 从 trace，planner 从 prompts 快照。

    口径：cached 是 prompt 的子集，所以总处理 = prompt + completion。
    """
    worker = {"calls": 0, "in": 0, "out": 0, "cache_r": 0, "reasoning": 0}
    for tf in sorted((run_dir / "traces").glob("*.jsonl")):
        for e in load_jsonl(tf):
            if e.get("kind") != "model":
                continue
            u = e.get("usage") or {}
            worker["calls"] += 1
            worker["in"] += int(u.get("prompt") or 0)
            worker["out"] += int(u.get("completion") or 0)
            worker["cache_r"] += int(u.get("cached") or 0)
            worker["reasoning"] += int(u.get("reasoning") or 0)

    planner = {"calls": 0, "in": 0, "out": 0, "cache_r": 0}
    pdir = run_dir / "prompts"
    if pdir.is_dir():
        for f in sorted(pdir.glob("*.json")):
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if rec.get("role") != "planner":
                continue
            u = rec.get("usage") or {}
            planner["calls"] += 1
            planner["in"] += int(u.get("prompt") or 0)
            planner["out"] += int(u.get("completion") or 0)
            planner["cache_r"] += int(u.get("cached") or 0)
    return {"run": run_dir.name, "planner": planner, "worker": worker}


def lucy_ledger(ledger: Path, db: Path | None) -> dict:
    """Lucy：累计值转增量，按 project + task 归类。

    ★ 必须做差：cairn-session-stats 统计的是容器内所有会话的累计值，
      同一项目后一条包含前一条。直接 sum 会重复计数 N 次。
    ★ 容器重启会把计数清零（新值 < 旧值）—— 这时把当前值整段当新基线。
    """
    rows = load_jsonl(ledger)
    if not rows:
        return {}
    rows.sort(key=lambda r: float(r.get("ts") or 0))
    by_project: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("project"):
            by_project.setdefault(str(r["project"]), []).append(r)

    codes: dict[str, str] = {}
    if db and Path(db).exists():
        try:
            con = sqlite3.connect(str(db))
            for pid, title in con.execute("select id, title from projects"):
                m = re.search(r"TSecBench\s+([A-Za-z0-9_-]+)", title or "")
                codes[pid] = m.group(1) if m else (title or pid)[:40]
            con.close()
        except Exception:
            pass

    out: dict[str, dict] = {}
    for pid, rs in by_project.items():
        prev = None
        for r in rs:
            cur = {k: int(r.get(k) or 0) for k in FIELDS}
            if prev is None or any(cur[k] < prev[k] for k in FIELDS):
                delta = dict(cur)          # 新容器：整段作为基线
            else:
                delta = {k: cur[k] - prev[k] for k in FIELDS}
            prev = cur
            task = str(r.get("task") or "?")
            slot = out.setdefault(pid, {"code": codes.get(pid, pid), "by_task": {}})
            t = slot["by_task"].setdefault(task, {k: 0 for k in FIELDS})
            for k in FIELDS:
                t[k] += delta[k]
    return out


def cap_total(role: dict) -> int:
    return int(role.get("in") or 0) + int(role.get("out") or 0)


def lucy_total(role: dict) -> int:
    return (int(role.get("in") or 0) + int(role.get("out") or 0)
            + int(role.get("cache_w") or 0) + int(role.get("cache_r") or 0))


def pct(a: int, b: int) -> str:
    return "%.0f%%" % (100.0 * a / b) if b else "-"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="规划者 vs 执行者 token 对比")
    ap.add_argument("--capricorn", action="append", default=[], help="摩羯 run 目录，可重复")
    ap.add_argument("--lucy-ledger", default="", help="Lucy 的 cairn-token-ledger.jsonl")
    ap.add_argument("--lucy-db", default="", help="Lucy 的 cairn.db（project 映射题号）")
    ap.add_argument("--out", default="", help="markdown 输出路径")
    args = ap.parse_args(argv)

    lines = ["# 规划者 vs 执行者 token 对比", ""]
    lines += ["| 系统 | 题目 | 规划者 | 执行者 | 规划占比 | 缓存命中 | 调用(规/执) |",
              "|---|---|---|---|---|---|---|"]

    for d in args.capricorn:
        r = capricorn_run(Path(d))
        p, w = r["planner"], r["worker"]
        pt, wt = cap_total(p), cap_total(w)
        # 摩羯的 cached 是 prompt 的子集，所以命中率 = (规划缓存 + 执行缓存) / 总 prompt
        cache = pct(p["cache_r"] + w["cache_r"], p["in"] + w["in"])
        lines.append("| 摩羯 | %s | %d | %d | %s | %s | %d/%d |"
                     % (r["run"], pt, wt, pct(pt, pt + wt), cache,
                        p["calls"], w["calls"]))

    if args.lucy_ledger:
        lrows = lucy_ledger(Path(args.lucy_ledger), Path(args.lucy_db) if args.lucy_db else None)
        if lrows:
            lines += ["", "## Lucy（按 task 类型；累计值已转增量）", "",
                      "| 项目 | 题号 | 规划者(reason) | 执行者(explore) | 起跑(bootstrap) | 规划占比 |",
                      "|---|---|---|---|---|---|"]
            for pid, slot in sorted(lrows.items()):
                bt = slot["by_task"]
                reason = lucy_total(bt.get("reason", {}))
                explore = lucy_total(bt.get("explore", {}))
                boot = lucy_total(bt.get("bootstrap", {}))
                lines.append("| %s | %s | %d | %d | %d | %s |"
                             % (pid, slot["code"], reason, explore, boot,
                                pct(reason, reason + explore)))
            lines += ["",
                      "> 口径：Lucy 的 in / cache_w / cache_r 是并列三项，总量已相加；",
                      "> 摩羯的 cached 是 prompt 的子集，只算一次。两边的缓存命中率不可直接比。",
                      "> 同一容器内并发相位会互相包含，只看量级，不当精确账。"]

    text = "\n".join(lines) + "\n"
    print(text)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
        print("已写入：%s" % args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
