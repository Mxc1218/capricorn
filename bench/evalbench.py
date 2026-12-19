"""评测台：固定套件 + 重复 + 指标 + 版本对比。

为什么单独做一个：
    bench/run_one.py 是 TSecBench 专用，bench/htb_run.py 是单靶机入口，
    eval/run.py 是离线附件题；三者各记各的指标，没法回答"这次改完到底变好没有"。
    这里统一成：一套 suite -> 固定预算/重复 -> 统一 metrics -> 可对比的 summary。

用法：
    python -m bench.evalbench run --suite eval/suites/lab_v1.json --tag baseline
    python -m bench.evalbench run --suite ... --tag candidate --repeats 3
    python -m bench.evalbench metrics --workdir bench/runs_htb/10_10_10_8-root-r6
    python -m bench.evalbench compare --suite eval/suites/lab_v1.json --a baseline --b candidate

指标（每题每次一条 metrics.json）：
    solved / false_done / elapsed_s / tasks / facts / model_calls /
    prompt_tokens / completion_tokens / cached_tokens / refusals

目标（写进 eval/OBJECTIVE.md）：
    主指标 = 固定套件 pass@1；次指标 = 首旗时间、token/解、假完成率、重复率。
    优化时先保解出率，再压时间和成本；任何"假完成"都算回归。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVAL_RUNS = ROOT / "bench" / "eval_runs"
DEFAULT_SUITE = ROOT / "eval" / "suites" / "lab_v1.json"
FLAG_LIKE = re.compile(r"[A-Za-z0-9_]{2,20}\{[^}\n]{2,}\}")
HEX32 = re.compile(r"\b[0-9a-fA-F]{32}\b")


def load_suite(path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data.get("tasks"), list) or not data["tasks"]:
        raise SystemExit("suite 里没有 tasks")
    return data


def prompt_hash() -> str:
    h = hashlib.sha256()
    try:
        from agentlab.loop import SYSTEM
        from agentlab.planner import PROMPT
        from agentlab.contracts import load
        from agentlab.orchestrator import SCOUT_RULES
        for s in (SYSTEM, PROMPT, load("reason"), load("explore"), SCOUT_RULES):
            h.update((s or "").encode("utf-8"))
    except Exception:
        pass
    return h.hexdigest()[:12]


def git_rev() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT),
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or "nogit"
    except Exception:
        return "nogit"


def looks_like_flag(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    if FLAG_LIKE.search(s) or HEX32.search(s):
        return True
    if "\n" in s or re.search(r"\s", s) or not (4 <= len(s) <= 128):
        return False
    if re.search(r"(?i)banner|login|anonymous|ftp|ssh|http|220|230", s):
        return False
    return True


def load_jsonl(path: Path) -> list[dict]:
    out = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    return out


def collect_metrics(workdir: Path) -> dict:
    workdir = Path(workdir)
    run = {}
    try:
        run = json.loads((workdir / "run.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    flag = ""
    try:
        flag = (workdir / "flag.txt").read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        pass
    facts = load_jsonl(workdir / "board.jsonl")
    tasks = {}
    for r in load_jsonl(workdir / "tasks.jsonl"):
        if r.get("id"):
            tasks[r["id"]] = r
    calls = 0
    prompt = completion = cached = refusals = 0
    for tf in (workdir / "traces").glob("*.jsonl"):
        for e in load_jsonl(tf):
            if e.get("kind") == "model":
                u = e.get("usage") or {}
                calls += 1
                prompt += int(u.get("prompt") or 0)
                completion += int(u.get("completion") or 0)
                cached += int(u.get("cached") or 0)
            if e.get("kind") == "tool" and "策略拒绝" in str(e.get("observation") or ""):
                refusals += 1
    solved = looks_like_flag(flag)
    finished = bool(run.get("finished"))
    return {
        "workdir": str(workdir),
        "solved": solved,
        "false_done": bool(finished and not solved),
        "flag_txt": flag[:200],
        "elapsed_s": run.get("elapsed_s"),
        "finished": finished,
        "reason": run.get("reason") or "",
        "facts": len(facts),
        "tasks": len(tasks),
        "model_calls": calls,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "cached_tokens": cached,
        "refusals": refusals,
    }


def print_metrics(m: dict) -> None:
    print("workdir:", m["workdir"])
    print("solved:", m["solved"], "| false_done:", m["false_done"], "| elapsed:", m["elapsed_s"])
    print("facts:", m["facts"], "| tasks:", m["tasks"], "| calls:", m["model_calls"])
    print("prompt:", m["prompt_tokens"], "| completion:", m["completion_tokens"],
          "| cached:", m["cached_tokens"], "| refusals:", m["refusals"])
    print("flag:", repr(m["flag_txt"]))


def run_lab(task: dict, out: Path, dry: bool = False) -> None:
    target = str(task["target"])
    cmd = [sys.executable, "-m", "bench.htb_run",
           "--target", target,
           "--minutes", str(task.get("minutes", 30)),
           "--goal", str(task.get("goal", "root")),
           "--workers", str(task.get("workers", 2)),
           "--task-seconds", str(task.get("task_seconds", 600)),
           "--workdir", str(out)]
    if task.get("flag_path"):
        cmd += ["--flag-path", str(task["flag_path"])]
    if task.get("scout") is False:
        cmd += ["--no-scout"]
    if task.get("experience") is False:
        cmd += ["--no-experience"]
    if dry:
        print("DRY:", " ".join(cmd))
        return
    env = dict(os.environ)
    env.setdefault("AGENTLAB_SHELL", "wsl")
    subprocess.run(cmd, cwd=str(ROOT), env=env, check=False)


def summarize(suite: dict, tag: str, rows: list[dict]) -> dict:
    total = len(rows)
    solved = sum(1 for r in rows if r["solved"])
    false_done = sum(1 for r in rows if r["false_done"])
    times = [r["elapsed_s"] for r in rows if r.get("elapsed_s")]
    tokens = [r["prompt_tokens"] + r["completion_tokens"] for r in rows]
    return {
        "suite": suite["name"],
        "tag": tag,
        "git": git_rev(),
        "prompt_hash": prompt_hash(),
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "tasks": total,
        "solved": solved,
        "solve_rate": round(solved / total, 3) if total else 0,
        "false_done": false_done,
        "mean_elapsed_s": round(sum(times) / len(times), 1) if times else None,
        "total_tokens": sum(tokens),
        "mean_tokens": int(sum(tokens) / total) if total else 0,
        "rows": rows,
    }


def write_summary(suite: dict, tag: str, rows: list[dict]) -> Path:
    out = EVAL_RUNS / suite["name"] / tag
    out.mkdir(parents=True, exist_ok=True)
    summary = summarize(suite, tag, rows)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# %s · %s" % (suite["name"], tag),
        "",
        "git=%s prompt=%s" % (summary["git"], summary["prompt_hash"]),
        "",
        "| task | solved | false_done | elapsed_s | tasks | facts | tokens | refusals |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r.get("task"), "是" if r["solved"] else "否", "是" if r["false_done"] else "否",
            r.get("elapsed_s"), r.get("tasks"), r.get("facts"),
            r.get("prompt_tokens", 0) + r.get("completion_tokens", 0), r.get("refusals")))
    lines += ["", "**solve_rate=%s  false_done=%s  mean_elapsed=%ss  mean_tokens=%s**" % (
        summary["solve_rate"], summary["false_done"], summary["mean_elapsed_s"], summary["mean_tokens"])]
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def cmd_run(args) -> int:
    suite = load_suite(Path(args.suite))
    tag = args.tag or time.strftime("%Y%m%d-%H%M%S")
    repeats = args.repeats or int(suite.get("repeats", 1))
    rows = []
    for task in suite["tasks"]:
        if args.only and task["id"] not in args.only:
            continue
        for r in range(1, repeats + 1):
            out = EVAL_RUNS / suite["name"] / tag / ("%s-r%d" % (task["id"], r))
            out.mkdir(parents=True, exist_ok=True)
            print("\n[run] %s r%d -> %s" % (task["id"], r, out), flush=True)
            run_lab(task, out, dry=args.dry_run)
            m = collect_metrics(out) if not args.dry_run else {}
            if m:
                m["task"] = task["id"]
                m["repeat"] = r
                (out / "metrics.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
                rows.append(m)
                print_metrics(m)
    if args.dry_run:
        return 0
    if not rows:
        print("没有任何结果（检查 suite / --only）")
        return 2
    out = write_summary(suite, tag, rows)
    print("\n=== summary ===")
    print((out / "summary.md").read_text(encoding="utf-8"))
    return 0


def cmd_metrics(args) -> int:
    print_metrics(collect_metrics(Path(args.workdir)))
    return 0


def cmd_compare(args) -> int:
    base = EVAL_RUNS / args.suite / args.a / "summary.json"
    cand = EVAL_RUNS / args.suite / args.b / "summary.json"
    if not base.exists() or not cand.exists():
        print("缺少 summary.json：%s 或 %s" % (base, cand))
        return 2
    a = json.loads(base.read_text(encoding="utf-8"))
    b = json.loads(cand.read_text(encoding="utf-8"))
    print("指标 | %s | %s | 变化" % (args.a, args.b))
    for key in ("solve_rate", "false_done", "mean_elapsed_s", "mean_tokens"):
        av, bv = a.get(key), b.get(key)
        delta = (bv - av) if isinstance(av, (int, float)) and isinstance(bv, (int, float)) else "?"
        print("%s | %s | %s | %s" % (key, av, bv, delta))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bench.evalbench")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--suite", default=str(DEFAULT_SUITE))
    r.add_argument("--tag", default="")
    r.add_argument("--repeats", type=int, default=0)
    r.add_argument("--only", nargs="*", default=None)
    r.add_argument("--dry-run", action="store_true")
    m = sub.add_parser("metrics")
    m.add_argument("--workdir", required=True)
    c = sub.add_parser("compare")
    c.add_argument("--suite", required=True)
    c.add_argument("--a", required=True)
    c.add_argument("--b", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "run":
        return cmd_run(args)
    if args.cmd == "metrics":
        return cmd_metrics(args)
    if args.cmd == "compare":
        return cmd_compare(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
