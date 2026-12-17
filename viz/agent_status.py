"""把一次运行的 live / tasks / traces / run.json 汇总成 /agents 页面用的状态 JSON。

数据都来自磁盘（runner 每步写 live/<agent>.json，图写 tasks.jsonl/board.jsonl），
所以浏览器的 /agents 页面刷新时不需要 runner 配合接口。
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

STATE_LABELS = {
    "starting": "起跑错峰中",
    "idle": "空闲",
    "waiting_turn": "等待图事务锁",
    "thinking": "思考/执行中",
    "between_sessions": "会话间隙",
    "ended": "已结束",
    "error": "出错重试",
    "running": "运行中",
    "stalled": "可能卡住",
}


def _read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def _read_jsonl(path):
    rows = []
    try:
        for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    except Exception:
        pass
    return rows


def _fold_tasks(rows):
    folded = {}
    for r in rows:
        if r.get("id"):
            folded[r["id"]] = r
    return folded


def _short(value, width=200):
    text = " ".join(str(value or "").split())
    return text if len(text) <= width else text[:width] + "…"


def _arg_brief(args):
    if not isinstance(args, dict):
        return _short(args, 160)
    for key in ("command", "message", "url", "path", "title", "summary", "intent_id"):
        v = args.get(key)
        if v:
            return _short(v, 180)
    return _short(json.dumps(args, ensure_ascii=False), 180)


def _trace_files(work: Path):
    traces = work / "traces"
    per_agent = {}
    if not traces.exists():
        return per_agent
    try:
        files = sorted(traces.glob("run-*.jsonl"), key=lambda p: (p.stat().st_mtime, p.name))
    except Exception:
        return per_agent
    for f in files:
        parts = f.stem.split("-")
        # run-YYYYMMDD-HHMMSS-<agent>-sNN-<rand>
        if len(parts) >= 4 and parts[0] == "run" and len(parts[3]) <= 2:
            per_agent[parts[3]] = f
    return per_agent


def _trace_events(path):
    events = []
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return events
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except Exception:
            continue
        kind = e.get("kind")
        if kind in ("model", "tool", "run_start", "run_end", "conclude_start",
                    "conclude_timeout", "deadline", "flag", "tool_refused"):
            events.append(e)
    return events


def _trace_base(path):
    """trace 里的 ts 多为相对本段会话开始的秒数；用文件名里的开始时刻换算成绝对时间。"""
    try:
        parts = Path(path).stem.split("-")
        if len(parts) >= 3 and parts[0] == "run":
            return datetime.strptime(parts[1] + parts[2], "%Y%m%d%H%M%S").timestamp()
    except Exception:
        pass
    try:
        return Path(path).stat().st_mtime
    except Exception:
        return 0.0


def _recent(events, limit=8, base=0.0):
    out = []
    for e in reversed(events):
        kind = e.get("kind")
        ts = e.get("ts")
        if ts is not None and float(ts) < 1e9 and base:
            ts = base + float(ts)
        if kind == "tool":
            out.append({"kind": "tool", "ts": ts, "name": e.get("name"),
                        "args": _arg_brief(e.get("args")),
                        "observation": _short(e.get("observation"), 160),
                        "error": _short(e.get("error"), 120)})
        elif kind == "model":
            out.append({"kind": "model", "ts": ts,
                        "thought": _short(e.get("thought"), 180)})
        elif kind == "run_start":
            out.append({"kind": "event", "ts": ts, "name": "session_start",
                        "text": "会话开始"})
        elif kind == "run_end":
            out.append({"kind": "event", "ts": ts, "name": "session_end",
                        "text": "会话结束"})
        elif kind in ("conclude_start", "conclude_timeout", "deadline", "flag"):
            labels = {"conclude_start": "进入收尾", "conclude_timeout": "收尾超时",
                      "deadline": "到点", "flag": "发现 flag"}
            out.append({"kind": "event", "ts": ts, "name": kind,
                        "text": labels.get(kind, kind)})
        if len(out) >= limit:
            break
    return out


def build_agents(work) -> dict:
    work = Path(work)
    now = time.time()
    run = _read_json(work / "run.json", {}) or {}
    budget = run.get("budget") or {}
    started = run.get("started_at") or 0
    ended = run.get("ended_at") or 0
    run_active = bool(started) and not ended and run.get("status", "running") == "running"

    tasks = _fold_tasks(_read_jsonl(work / "tasks.jsonl"))
    facts = _read_jsonl(work / "board.jsonl")
    hyps = _fold_tasks(_read_jsonl(work / "hypotheses.jsonl"))
    traces = _trace_files(work)
    events_by_agent = {a: _trace_events(f) for a, f in traces.items()}

    # 事实归属：produced_by 指向意图，意图的 worker 是 agent。
    fact_owner = {}
    fact_count = {}
    for f in facts:
        tid = f.get("produced_by") or ""
        t = tasks.get(tid)
        if t and t.get("worker"):
            fact_owner[f.get("id")] = t["worker"]
            fact_count[t["worker"]] = fact_count.get(t["worker"], 0) + 1

    agent_names = list(run.get("agents") or [])
    if not agent_names:
        seen = set(events_by_agent) | {t.get("worker") for t in tasks.values() if t.get("worker")}
        agent_names = sorted(x for x in seen if x)
    for a in sorted(events_by_agent):
        if a not in agent_names:
            agent_names.append(a)

    agents = []
    for name in agent_names:
        live = _read_json(work / "live" / (name + ".json"), {}) or {}
        tasks_of = [t for t in tasks.values() if t.get("worker") == name]
        active = next((t for t in tasks_of
                       if not t.get("ended_at") and t.get("status") in ("pending", "running")),
                      None)
        events = events_by_agent.get(name, [])
        trace_path = traces.get(name)
        trace_mtime = trace_path.stat().st_mtime if trace_path and trace_path.exists() else 0

        state = live.get("state") or ""
        if run_active and not state:
            # 没有 live 文件（旧版 runner）：从 trace 最新事件粗判
            if events:
                last = events[-1]
                if last.get("kind") == "run_end":
                    state = "between_sessions"
                elif trace_mtime and (now - trace_mtime) < 120:
                    state = "running"
                elif active:
                    state = "stalled"
                else:
                    state = "idle"
            else:
                state = "idle"
        if not run_active:
            if state in ("thinking", "waiting_turn", "between_sessions", "idle", "starting",
                         "running", "stalled", ""):
                state = "ended"
        state = state or "idle"

        done = sum(1 for t in tasks_of if t.get("status") == "done")
        failed = sum(1 for t in tasks_of if t.get("status") == "failed")
        session_files = sorted((work / "traces").glob("run-*-%s-*.jsonl" % name)) \
            if (work / "traces").exists() else []
        last_activity = live.get("updated") or trace_mtime or 0
        agents.append({
            "name": name,
            "state": state,
            "state_label": STATE_LABELS.get(state, state),
            "phase": live.get("phase") or "",
            "step": live.get("step") or 0,
            "tool": live.get("tool") or "",
            "args": _short(live.get("args"), 200),
            "observation": _short(live.get("observation"), 200),
            "thought": _short(live.get("thought"), 200),
            "session": live.get("session") or 0,
            "live": bool(live),
            "updated": live.get("updated") or 0,
            "last_activity": last_activity,
            "active_intent": {
                "id": active.get("id"), "title": active.get("title"),
                "detail": _short(active.get("detail"), 500),
                "from_facts": active.get("from_facts") or [],
                "started_at": active.get("started_at") or 0,
            } if active else None,
            "intents": [{
                "id": t.get("id"), "title": _short(t.get("title"), 120),
                "status": t.get("status"), "created": t.get("created") or 0,
                "ended_at": t.get("ended_at") or 0,
                "result": _short(t.get("result"), 200),
            } for t in sorted(tasks_of, key=lambda x: x.get("created") or 0)[-5:]],
            "counts": {
                "facts": fact_count.get(name, 0),
                "intents_done": done,
                "intents_failed": failed,
                "intents_total": len(tasks_of),
                "sessions": len(session_files),
                "hypotheses_owned": sum(1 for h in hyps.values() if (h.get("owner") or "") == name),
            },
            "recent": _recent(events, 8, _trace_base(trace_path) if trace_path else 0.0),
        })

    hypo_list = []
    for h in sorted(hyps.values(), key=lambda x: str(x.get("id") or "")):
        exp = h.get("expected") or {}
        action = h.get("action") or {}
        plan = action.get("plan") if isinstance(action, dict) else str(action or "")
        hypo_list.append({
            "id": h.get("id"),
            "status": h.get("status") or "proposed",
            "klass": h.get("class") or h.get("klass") or "",
            "claim": _short(h.get("claim"), 500),
            "basis": h.get("basis") or [],
            "consumer": _short(h.get("consumer"), 200),
            "owner": h.get("owner") or "",
            "tasks": h.get("tasks") or [],
            "expected": {"channel": exp.get("channel") or "",
                         "match": _short(exp.get("match"), 120),
                         "window_s": exp.get("window_s") or 0},
            "test_plan": _short(plan, 300),
            "success_criteria": _short(h.get("success_criteria"), 200),
            "kill_criteria": [_short(x, 160) for x in (h.get("kill_criteria") or [])],
            "evidence": h.get("evidence") or [],
            "result": _short(h.get("result"), 300),
            "created": h.get("created") or 0,
            "updated": h.get("updated") or 0,
        })
    open_hyps = [h for h in hypo_list if h["status"] in ("proposed", "running", "inconclusive")]

    elapsed = (ended or now) - started if started else 0
    remaining = max(0.0, started + float(budget.get("total_minutes") or 0) * 60 - now) \
        if started and run_active else 0.0
    goal = run.get("goal") or ""
    target = run.get("target") or ""
    return {
        "work": str(work),
        "project": work.name,
        "target": target,
        "goal": goal,
        "server_now": now,
        "run": {
            "active": run_active,
            "status": "running" if run_active else ("finished" if ended else "unknown"),
            "started_at": started,
            "ended_at": ended,
            "elapsed_s": round(elapsed, 1),
            "remaining_s": round(remaining, 1),
            "reason": run.get("reason") or "",
            "finished": bool(run.get("finished")),
            "budget": budget,
            "mode": run.get("mode") or "",
        },
        "totals": {
            "facts": len(facts),
            "intents": len(tasks),
            "owned_facts": sum(fact_count.values()),
            "hypotheses": len(hypo_list),
            "open_hypotheses": len(open_hyps),
        },
        "hypotheses": hypo_list,
        "agents": agents,
    }
