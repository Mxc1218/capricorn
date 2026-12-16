"""把一批 run 的胜负、耗时、token（规划者/执行者）汇成一张表。

用法：
    python -m bench.summarize_runs --runs bench/runs --codes e1-01 e1-02 ... \
        --lucy-db E:/dsh_workspace/Cairn/datas/cairn/cairn.db --out 汇总.md
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path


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


def run_stats(d: Path) -> dict:
    meta = {}
    try:
        meta = json.loads((d / "run.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    flags = ""
    try:
        flags = (d / "flag.txt").read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        pass
    tasks = {}
    for r in load_jsonl(d / "tasks.jsonl"):
        tasks[r.get("id")] = r
    facts = load_jsonl(d / "board.jsonl")
    worker = {"calls": 0, "in": 0, "out": 0, "cache": 0, "reasoning": 0}
    for tf in (d / "traces").glob("*.jsonl"):
        for e in load_jsonl(tf):
            if e.get("kind") != "model":
                continue
            u = e.get("usage") or {}
            worker["calls"] += 1
            worker["in"] += int(u.get("prompt") or 0)
            worker["out"] += int(u.get("completion") or 0)
            worker["cache"] += int(u.get("cached") or 0)
            worker["reasoning"] += int(u.get("reasoning") or 0)
    planner = {"calls": 0, "in": 0, "out": 0, "cache": 0}
    pdir = d / "prompts"
    if pdir.is_dir():
        for f in pdir.glob("*.json"):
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
            planner["cache"] += int(u.get("cached") or 0)
    return {
        "elapsed": meta.get("elapsed_s"),
        "finished": meta.get("finished"),
        "reason": (meta.get("reason") or "")[:60],
        "flags": [x for x in flags.splitlines() if x.strip()][:2],
        "tasks": len(tasks),
        "facts": len(facts),
        "worker": worker,
        "planner": planner,
    }


def lucy_baseline(db: Path) -> dict:
    out = {}
    if not db.exists():
        return out
    con = sqlite3.connect(str(db))
    rows = list(con.execute("select title, status, created_at from projects where title like 'TSecBench%'"))
    import datetime
    for title, status, created in rows:
        m = re.search(r"TSecBench\s+([A-Za-z0-9_-]+)", title or "")
        if not m:
            continue
        code = m.group(1)
        # 只保留最后一次尝试的状态
        out[code] = {"status": status}
    con.close()
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default="bench/runs")
    ap.add_argument("--codes", nargs="+", required=True)
    ap.add_argument("--log-dir", default="bench/runs/_batch-20261208",
                    help="从日志里找 correct=True 的提交记录")
    ap.add_argument("--lucy-db", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)

    base = Path(args.runs)
    log_dir = Path(args.log_dir)

    def submissions(code: str) -> list[str]:
        """从批次日志里读"平台确认正确"的 flag。

        ★ 为什么不能只看 flag.txt：batch 跑在修 collect_flags 之前，
          e1-01/02/05/06 的 flag 是从黑板提交的，flag.txt 是空的。
          以平台回执为准，才是真的"解出"。
        """
        out = []
        for name in ("%s.log" % code, "%s_rerun.log" % code):
            p = log_dir / name
            if not p.exists():
                continue
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                if "[submit]" in line and "correct=True" in line:
                    m = re.search(r"\[submit\]\s+(\S+)", line)
                    if m:
                        out.append(m.group(1))
        return out

    lucy = lucy_baseline(Path(args.lucy_db)) if args.lucy_db else {}

    lines = [
        "# TSecBench 10 题对比（摩羯）",
        "",
        "| 题 | 解出 | 耗时(s) | 任务 | 事实 | 执行者 token | 规划者 token | 规划占比 | 缓存命中 | Lucy |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    solved = 0
    for code in args.codes:
        d = base / code
        if not d.exists():
            lines.append("| %s | 缺数据 | - | - | - | - | - | - | - | %s |"
                         % (code, (lucy.get(code) or {}).get("status", "")))
            continue
        s = run_stats(d)
        subs = submissions(code)
        ok = bool(subs) or bool(s["flags"])
        solved += 1 if ok else 0
        w, p = s["worker"], s["planner"]
        wt = w["in"] + w["out"]
        pt = p["in"] + p["out"]
        share = "%.0f%%" % (100.0 * pt / (pt + wt)) if (pt + wt) else "-"
        cache = "%.0f%%" % (100.0 * w["cache"] / w["in"]) if w["in"] else "-"
        mark = "✅" if ok else "❌"
        lines.append("| %s | %s | %s | %d | %d | %d | %d | %s | %s | %s |"
                     % (code, mark, s["elapsed"], s["tasks"], s["facts"],
                        wt, pt, share, cache, (lucy.get(code) or {}).get("status", "-")))
    lines += ["", "解出 %d/%d。" % (solved, len(args.codes)), ""]
    text = "\n".join(lines) + "\n"
    print(text)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
        print("已写入：%s" % args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
