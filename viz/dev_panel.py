"""开发者面板数据（只读）：所有 run 的情况一览 + 系统状态 + 单个 run 详情。

数据全部来自磁盘（run.json / result.json / board.jsonl / tasks.jsonl /
hypotheses.jsonl / traces/live），不写任何文件、不发网络请求。
"""
from __future__ import annotations

import json
import platform
import subprocess
import time
from pathlib import Path

from .agent_status import build_agents, _fold_tasks, _read_json, _read_jsonl, _short

# 一个声称 running 的 run 超过这么久没有任何文件更新，就标成 stale（疑似中断），
# 避免把早已中断的旧目录误显示成“运行中”。
STALE_AFTER_S = 900.0


def _last_activity(work: Path) -> float:
    latest = 0.0
    for name in ("run.json", "board.jsonl", "tasks.jsonl", "hypotheses.jsonl"):
        try:
            latest = max(latest, (work / name).stat().st_mtime)
        except OSError:
            pass
    for sub in ("live", "traces"):
        d = work / sub
        try:
            if d.is_dir():
                for f in d.iterdir():
                    if f.is_file():
                        latest = max(latest, f.stat().st_mtime)
        except OSError:
            pass
    return latest


def _summarize_errors(errors, top=5):
    errors = errors or []
    counts = {}
    for e in errors:
        key = _short(str((e or {}).get("error") if isinstance(e, dict) else e), 140)
        counts[key] = counts.get(key, 0) + 1
    types = [{"type": k, "count": v}
             for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:top]]
    samples = [{"agent": e.get("agent") or "", "session": e.get("session") or 0,
                "error": _short(e.get("error"), 240)}
               for e in errors[-5:] if isinstance(e, dict)]
    return {"total": len(errors), "types": types, "samples": samples}


def _work_of(source):
    board = source.get("board_path") or ""
    if board:
        return Path(board).parent
    tasks = source.get("tasks_path") or ""
    return Path(tasks).parent if tasks else None


def _status_of(run, result, ended):
    if run.get("started_at") and not ended and run.get("status", "running") == "running":
        return "running"
    if result:
        if result.get("flag"):
            return "done"
        if result.get("timed_out"):
            return "timeout"
        return "finished"
    return "unknown"


def project_summary(project_id, title, work, now=None):
    now = time.time() if now is None else now
    work = Path(work)
    run = _read_json(work / "run.json", {}) or {}
    result = _read_json(work / "result.json", {}) or {}
    ended = run.get("ended_at") or 0
    raw_running = bool(run.get("started_at")) and not ended and run.get("status", "running") == "running"
    last_activity = _last_activity(work)
    stale = bool(raw_running and (now - last_activity) > STALE_AFTER_S)
    active = bool(raw_running and not stale)
    # 复用工作目录续跑时：运行中的 run 不采用上一轮遗留的 result.json
    result_valid = bool(result) and not raw_running
    facts = _read_jsonl(work / "board.jsonl")
    tasks = _fold_tasks(_read_jsonl(work / "tasks.jsonl"))
    hyps = _fold_tasks(_read_jsonl(work / "hypotheses.jsonl"))
    open_hyps = [h for h in hyps.values()
                 if (h.get("status") or "proposed") in ("proposed", "running", "inconclusive")]
    budget = run.get("budget") or {}
    minutes = budget.get("total_minutes")
    started = run.get("started_at") or 0
    if raw_running:
        status = "stale" if stale else "running"
    elif result_valid:
        status = "done" if result.get("flag") else ("timeout" if result.get("timed_out") else "finished")
    else:
        status = "unknown"
    if started:
        elapsed = round((ended or now) - started, 1)
    else:
        elapsed = float(run.get("elapsed_s") or (result.get("elapsed_s") if result_valid else 0) or 0)
    remaining = round(max(0.0, started + float(minutes) * 60 - now), 1) \
        if (status == "running" and started and minutes) else 0.0
    tu = (result.get("token_usage") or {}) if result_valid else {}
    errors = _summarize_errors((result.get("errors") or []) if result_valid else [])
    return {
        "id": project_id,
        "title": title or project_id,
        "work": str(work),
        "status": status,
        "active": status == "running",
        "stale": stale,
        "last_activity": last_activity,
        "timed_out": bool(result_valid and result.get("timed_out")),
        "has_result": result_valid,
        "target": run.get("target") or "",
        "goal": run.get("goal") or "",
        "hint": bool(run.get("hint")),
        "started_at": started,
        "ended_at": ended,
        "elapsed_s": elapsed,
        "remaining_s": remaining,
        "budget_minutes": minutes,
        "facts": len(facts),
        "intents": len(tasks),
        "hypotheses": len(hyps),
        "open_hypotheses": len(open_hyps),
        "token_input": tu.get("input") or 0,
        "token_output": tu.get("output") or 0,
        "has_usage": "input" in tu,
        "errors": errors["total"],
        "flag": (result.get("flag") or "") if result_valid else "",
        "agents": list(run.get("agents") or []),
        "mode": run.get("mode") or "",
        "reason": (result.get("reason") or run.get("reason") or "") if result_valid else (run.get("reason") or ""),
    }


def _git_info(root: Path):
    info = {"root": str(root), "ok": False, "branch": "", "head": "", "head_date": "",
            "dirty_count": 0, "dirty": [], "error": ""}
    try:
        def git(*args, timeout=8):
            p = subprocess.run(["git", "-c", "safe.directory=*", "-C", str(root), *args],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=timeout)
            return (p.stdout or "").strip()
        info["branch"] = git("rev-parse", "--abbrev-ref", "HEAD")
        info["head"] = git("rev-parse", "--short", "HEAD")
        info["head_date"] = git("log", "-1", "--format=%ad", "--date=iso")
        dirty = git("status", "--porcelain")
        lines = [l for l in dirty.splitlines() if l.strip()]
        info["dirty_count"] = len(lines)
        info["dirty"] = lines[:80]
        info["ok"] = bool(info["head"])
    except Exception as exc:
        info["error"] = str(exc)[:200]
    return info


def build_dev(sources, server_started=None, now=None):
    now = time.time() if now is None else now
    root = Path(__file__).resolve().parent.parent
    projects = []
    for s in sources or []:
        work = _work_of(s)
        if work is None or not work.exists():
            continue
        pid = s.get("project_id") or work.name
        try:
            projects.append(project_summary(pid, s.get("title") or "", work, now=now))
        except Exception as exc:
            projects.append({"id": pid, "title": s.get("title") or "", "work": str(work),
                             "status": "unknown", "error": str(exc)[:200]})
    order = {"running": 0, "stale": 1, "timeout": 2, "done": 3, "finished": 4, "unknown": 5}
    projects.sort(key=lambda p: (order.get(p.get("status"), 9), -(p.get("started_at") or 0), p.get("id") or ""))
    def total(key):
        return sum(p.get(key) or 0 for p in projects)
    totals = {
        "projects": len(projects),
        "running": sum(1 for p in projects if p.get("status") == "running"),
        "stale": sum(1 for p in projects if p.get("status") == "stale"),
        "with_flag": sum(1 for p in projects if p.get("flag")),
        "facts": total("facts"), "intents": total("intents"),
        "hypotheses": total("hypotheses"), "open_hypotheses": total("open_hypotheses"),
        "errors": total("errors"),
        "token_input": sum((p.get("token_input") or 0) for p in projects if p.get("has_usage")),
        "token_output": sum((p.get("token_output") or 0) for p in projects if p.get("has_usage")),
    }
    return {
        "now": now,
        "server": {"started_at": server_started or 0,
                   "uptime_s": round(now - server_started, 1) if server_started else 0,
                   "python": platform.python_version(), "platform": platform.platform(),
                   "project_root": str(root), "git": _git_info(root)},
        "totals": totals,
        "projects": projects,
    }


def run_detail(project_id, work):
    work = Path(work)
    base = build_agents(work)
    run = _read_json(work / "run.json", {}) or {}
    result = _read_json(work / "result.json", {}) or {}
    ended = run.get("ended_at") or 0
    active = bool(run.get("started_at")) and not ended and run.get("status", "running") == "running"
    result_valid = bool(result) and not active
    facts = []
    for f in _read_jsonl(work / "board.jsonl")[-30:]:
        facts.append({"id": f.get("id"), "kind": f.get("kind"), "content": _short(f.get("content"), 400),
                      "produced_by": f.get("produced_by") or "",
                      "evidence_status": f.get("evidence_status") or "",
                      "refs": f.get("refs") or [], "ts": f.get("ts") or 0})
    tasks = _fold_tasks(_read_jsonl(work / "tasks.jsonl"))
    task_rows = []
    for t in sorted(tasks.values(), key=lambda x: (x.get("created") or 0))[-30:]:
        task_rows.append({"id": t.get("id"), "title": _short(t.get("title"), 160),
                          "status": t.get("status"), "worker": t.get("worker") or "",
                          "result": _short(t.get("result"), 300),
                          "from_facts": t.get("from_facts") or [],
                          "produced": t.get("produced") or [],
                          "created": t.get("created") or 0,
                          "ended_at": t.get("ended_at") or 0})
    errors = _summarize_errors((result.get("errors") or []) if result_valid else [])
    summary = project_summary(project_id, base.get("project") or work.name, work)
    return {
        "project": project_id,
        "work": str(work),
        "summary": summary,
        "run": base.get("run") or run,
        "agents": base.get("agents") or [],
        "hypotheses": base.get("hypotheses") or [],
        "facts": facts,
        "tasks": task_rows,
        "errors": errors,
        "result": {"flag": result.get("flag") or "",
                   "timed_out": bool(result.get("timed_out")),
                   "elapsed_s": result.get("elapsed_s") or 0,
                   "token_usage": result.get("token_usage") or {},
                   "closed_open_intents": result.get("closed_open_intents") or 0} if result_valid else {},
    }
