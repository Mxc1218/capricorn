"""面板数据（只读）：猜想树、消息传递、工具管理。数据都来自 run 目录与 agentlab 注册表。"""
from __future__ import annotations

import json
import re
import tempfile
import time
from pathlib import Path

from .agent_status import _fold_tasks, _read_json, _read_jsonl, _short, _trace_base
from agentlab.human_assets import load_upload
from agentlab.human_assets import load_upload

HYPOps = ("graph_propose_hypothesis", "graph_update_hypothesis")


def _agent_of_trace(tf) -> str:
    parts = Path(tf).stem.split("-")
    if len(parts) >= 4 and parts[0] == "run":
        return parts[3]
    return "?"


def _iter_trace_tools(work: Path):
    """逐条产出 (trace 文件, agent, 绝对时间, tool 事件 dict)。"""
    tdir = work / "traces"
    if not tdir.is_dir():
        return
    try:
        files = sorted(tdir.glob("run-*.jsonl"))
    except OSError:
        return
    for tf in files:
        agent = _agent_of_trace(tf)
        base = _trace_base(tf)
        try:
            with tf.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        e = json.loads(line)
                    except Exception:
                        continue
                    if e.get("kind") != "tool":
                        continue
                    ts = base + float(e.get("ts") or 0)
                    yield tf, agent, ts, e
        except OSError:
            continue


_PROP_CACHE = {}


def _trace_proposers(work: Path) -> dict:
    """从 trace 的 graph_propose_hypothesis 事件增量提取“谁提出”；只读、按文件 offset 缓存。"""
    work = Path(work)
    st = _PROP_CACHE.setdefault(str(work), {"files": {}, "map": {}})
    tdir = work / "traces"
    if not tdir.is_dir():
        return st["map"]
    try:
        files = sorted(tdir.glob("run-*.jsonl"))
    except OSError:
        return st["map"]
    for tf in files:
        agent = _agent_of_trace(tf)
        prev = st["files"].get(tf.name, 0)
        try:
            size = tf.stat().st_size
            if size < prev:
                prev = 0
            if size == prev:
                continue
            with tf.open("rb") as fh:
                fh.seek(prev)
                while True:
                    line = fh.readline()
                    if not line or not line.endswith(b"\n"):
                        break
                    prev += len(line)
                    if b"graph_propose_hypothesis" not in line:
                        continue
                    try:
                        e = json.loads(line.decode("utf-8", "replace"))
                    except Exception:
                        continue
                    if e.get("kind") != "tool" or e.get("name") != "graph_propose_hypothesis":
                        continue
                    obs = e.get("observation")
                    if isinstance(obs, str):
                        try:
                            obs = json.loads(obs)
                        except Exception:
                            continue
                    if not isinstance(obs, dict):
                        continue
                    if obs.get("ok") and obs.get("hypothesis"):
                        st["map"][str(obs["hypothesis"])] = agent
        except OSError:
            pass
        st["files"][tf.name] = prev
    return st["map"]




def _core_event_links(work):
    """Resolve fact producers/task produced/hypothesis links from the runtime journal.

    The new runtime's tools publish fact findings with tasks in the event stream;
    older compatibility files can lack produced_by, so prefer the journal for the
    view while leaving the append-only source files untouched.
    """
    fact_producer = {}
    task_produced = {}
    task_hyp = {}
    for event in _read_jsonl(Path(work) / "core_events.jsonl"):
        kind = event.get("kind")
        raw_task = str(event.get("task") or "")
        # P2 core tasks are attempts (t002:1); the tree is still keyed by the
        # legacy intent id (t002).  Normalize here so fact producers and
        # hypothesis links do not become orphans.
        task = raw_task.split(":", 1)[0]
        key = str(event.get("key") or "")
        if kind in ("fact", "evidence") and task and key:
            fact_producer[key] = task
            vals = task_produced.setdefault(task, [])
            if key not in vals:
                vals.append(key)
        if kind == "hypothesis" and task:
            value = event.get("value")
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except Exception:
                    value = {}
            if isinstance(value, dict):
                hid = str(value.get("hypothesis_id") or value.get("id") or "")
                if hid:
                    task_hyp[task] = hid
    return fact_producer, task_produced, task_hyp


def tree_data(work, project_id):
    """猜想树页：全部事实 + 全部猜想（含已结/放弃的，全部保留）+ 相关意图摘要。"""
    work = Path(work)
    run = _read_json(work / "run.json", {}) or {}
    result = _read_json(work / "result.json", {}) or {}
    goal_state = (_read_json(work / "goal.json", {}) or _read_json(work / "goal_declared.json", {}) or {})
    tasks = _fold_tasks(_read_jsonl(work / "tasks.jsonl"))
    attempts = _fold_tasks(_read_jsonl(work / "attempts.jsonl"))
    attempts = _fold_tasks(_read_jsonl(work / "attempts.jsonl"))
    hyps = _fold_tasks(_read_jsonl(work / "hypotheses.jsonl"))
    event_fact_producer, event_task_produced, event_task_hyp = _core_event_links(work)
    facts = []
    for f in _read_jsonl(work / "board.jsonl"):
        facts.append({
            "id": f.get("id"), "kind": f.get("kind") or "note",
            "content": str(f.get("content") or ""),
            "refs": f.get("refs") or [],
            "produced_by": f.get("produced_by") or event_fact_producer.get(str(f.get("id") or ""), ""),
            "evidence_path": f.get("evidence_path") or "",
            "evidence_status": f.get("evidence_status") or "unverified",
            "ts": f.get("ts") or 0,
        })
    proposers = _trace_proposers(work)
    hyp_rows = []
    for h in sorted(hyps.values(), key=lambda x: str(x.get("id") or "")):
        exp = h.get("expected") or {}
        action = h.get("action") or {}
        plan = action.get("plan") if isinstance(action, dict) else str(action or "")
        hyp_rows.append({
            "id": h.get("id"),
            "status": h.get("status") or "proposed",
            "klass": h.get("class") or h.get("klass") or "",
            "claim": str(h.get("claim") or ""),
            "basis": h.get("basis") or [],
            "consumer": str(h.get("consumer") or ""),
            "proposed_by": h.get("proposed_by") or proposers.get(str(h.get("id") or "")) or "",
            "owner": h.get("owner") or "",
            "tasks": h.get("tasks") or [],
            "evidence": h.get("evidence") or [],
            "expected": {"channel": exp.get("channel") or "", "match": exp.get("match") or "",
                         "window_s": exp.get("window_s") or 0,
                         "confidence": exp.get("confidence") if exp.get("confidence") is not None else 0.5},
            "test_plan": str(plan or ""),
            "success_criteria": str(h.get("success_criteria") or ""),
            "kill_criteria": list(h.get("kill_criteria") or []),
            "result": str(h.get("result") or ""),
            "confidence": h.get("confidence") if h.get("confidence") is not None else 0.5,
            "created": h.get("created") or 0,
            "updated": h.get("updated") or 0,
        })
    task_rows = []
    for t in sorted(tasks.values(), key=lambda x: (x.get("created") or 0)):
        task_rows.append({"id": t.get("id"), "title": str(t.get("title") or ""),
                          "objective": str(t.get("objective") or ""),
                          "method": str(t.get("method") or ""),
                          "detail": str(t.get("detail") or ""),
                          "status": t.get("status") or "", "worker": t.get("worker") or "",
                          "result": str(t.get("result") or ""),
                          "from_facts": t.get("from_facts") or [],
                          "produced": list(dict.fromkeys((t.get("produced") or [])
                                                        + event_task_produced.get(str(t.get("id") or ""), []))),
                          "created": t.get("created") or 0,
                          "updated": t.get("updated") or 0})
        by_hyp = {}
    for row in hyp_rows:
        by_hyp[str(row.get("id") or "")] = row
    for row in task_rows:
        hid = event_task_hyp.get(str(row.get("id") or ""), "")
        if not hid:
            mm = re.match(r"^验证\s+(h\d+)", str(row.get("title") or ""))
            if mm:
                hid = mm.group(1)
        if hid and hid in by_hyp:
            arr = by_hyp[hid].setdefault("tasks", [])
            if row["id"] not in arr:
                arr.append(row["id"])
    return {
        "project": project_id,
        "work": str(work),
        "target": run.get("target") or result.get("target") or "",
        "goal": run.get("goal") or result.get("goal") or "",
        "run": {"status": run.get("status") or ("finished" if run.get("ended_at") else ""),
                "active": bool(run.get("started_at")) and not run.get("ended_at")
                          and run.get("status", "running") == "running",
                "started_at": run.get("started_at") or 0, "ended_at": run.get("ended_at") or 0,
                "budget": {"session_seconds": float((run.get("budget") or result.get("budget") or {}).get("session_seconds") or 0),
                           "stagger_seconds": float((run.get("budget") or result.get("budget") or {}).get("stagger_seconds") or 0),
                           "total_minutes": float((run.get("budget") or result.get("budget") or {}).get("total_minutes") or 0)},
                "sessions": {str(k): int((v or {}).get("sessions") or 0) for k, v in (result.get("sessions") or {}).items()},
                "max_sessions": max([int((v or {}).get("sessions") or 0) for v in (result.get("sessions") or {}).values()] or [0]),
                "flag": result.get("flag") or run.get("flag") or goal_state.get("flag") or ""},
        "goal_state": goal_state,
        "facts": facts,
        # 图只保留事实/意图/Attempt；Hypothesis 仍可由后端更新，但不再作为图分支展示。
        "hypotheses": [],
        "tasks": task_rows,
        "attempts": [{"id": a.get("id"), "intent_id": a.get("intent_id"),
                      "attempt_no": a.get("attempt_no"), "method": a.get("method"),
                      "status": a.get("status"), "result": a.get("result") or "",
                      "max_actions": a.get("max_actions"), "created": a.get("created") or 0,
                      "started": a.get("started") or 0, "ended": a.get("ended") or 0}
                     for a in attempts.values()],
    }


def assets_data(work, project_id):
    """资产图页：系统预跑 + agent 补充的资产节点/关系（只读）。"""
    from agentlab.assets import AssetStore
    work = Path(work)
    run = _read_json(work / "run.json", {}) or {}
    result = _read_json(work / "result.json", {}) or {}
    preflight = _read_json(work / "preflight.json", {}) or {}
    store = AssetStore(work)
    nodes = store.all_nodes()
    edges = store.all_edges()
    by_kind = {}
    for n in nodes:
        k = str(n.get("kind") or "other")
        by_kind[k] = by_kind.get(k, 0) + 1
    preflight_meta = {
        "ok": preflight.get("ok"),
        "source": preflight.get("source") or "",
        "open_ports": preflight.get("open_ports") or [],
        "web": preflight.get("web") or [],
        "duration_s": preflight.get("duration_s") or 0,
        "scan_error": preflight.get("scan_error") or "",
    }
    return {
        "project": project_id, "work": str(work),
        "target": run.get("target") or result.get("target") or preflight.get("target") or "",
        "goal": run.get("goal") or result.get("goal") or "",
        "run": {"status": run.get("status") or ("finished" if run.get("ended_at") else ""),
                "active": bool(run.get("started_at")) and not run.get("ended_at")
                          and run.get("status", "running") == "running",
                "started_at": run.get("started_at") or 0, "ended_at": run.get("ended_at") or 0},
        "preflight": preflight_meta,
        "assets": nodes, "edges": edges,
        "human": load_upload(work),
        "counts": {"nodes": len(nodes), "edges": len(edges), "by_kind": by_kind},
    }


def _split_ids(value):
    if isinstance(value, (list, tuple)):
        return [str(x).strip() for x in value if str(x).strip()]
    return [x.strip() for x in str(value or "").split(",") if x.strip()]


def messages_data(work, project_id):
    """消息传递页：共享推理图上的公开写入事件（谁写了什么、引用了谁），按时间排序。"""
    work = Path(work)
    run = _read_json(work / "run.json", {}) or {}
    result = _read_json(work / "result.json", {}) or {}
    facts = _read_jsonl(work / "board.jsonl")
    tasks = _fold_tasks(_read_jsonl(work / "tasks.jsonl"))
    hyp_lines = _read_jsonl(work / "hypotheses.jsonl")
    hyps = _fold_tasks(hyp_lines)

    fact_owner = {}
    for f in facts:
        t = tasks.get(f.get("produced_by") or "")
        fact_owner[f.get("id")] = (t.get("worker") or "") if t else ""

    events = []
    # 事实：produced_by -> 意图 worker 就是写下它的 agent
    for f in facts:
        owner = fact_owner.get(f.get("id")) or "?"
        events.append({
            "ts": f.get("ts") or 0, "agent": owner, "action": "note",
            "target": f.get("id"), "title": _short(f.get("content"), 120),
            "body": str(f.get("content") or ""), "refs": f.get("refs") or [],
            "meta": {"kind": f.get("kind") or "", "status": f.get("evidence_status") or "",
                     "produced_by": f.get("produced_by") or ""},
        })
    # 意图：认领 / 收尾（来自任务最终状态；文件里没有逐步版本时取开始与结束）
    for t in tasks.values():
        w = t.get("worker") or "?"
        claim_ts = t.get("started_at") or t.get("created") or 0
        if claim_ts:
            events.append({
                "ts": claim_ts, "agent": w, "action": "claim",
                "target": t.get("id"), "title": _short(t.get("title"), 120),
                "body": str(t.get("detail") or t.get("title") or ""),
                "refs": t.get("from_facts") or [],
                "meta": {"status": t.get("status") or ""},
            })
        if t.get("ended_at"):
            res = str(t.get("result") or "")
            events.append({
                "ts": t.get("ended_at") or 0, "agent": w, "action": "close",
                "target": t.get("id"),
                "title": _short(res, 120) or ("收尾 " + str(t.get("status") or "")),
                "body": res, "refs": t.get("produced") or [],
                "meta": {"status": t.get("status") or "",
                         "produced": t.get("produced") or []},
            })
    # 猜想：优先从 trace 取精确的提议/更新（能拿到 agent、时间、args）；没有 trace 时从 JSONL 行回退
    trace_hyps = {}
    for tf, agent, ts, e in _iter_trace_tools(work):
        name = e.get("name")
        if name not in HYPOps:
            continue
        args = e.get("args") or {}
        obs = str(e.get("observation") or "")
        try:
            o = json.loads(obs)
        except Exception:
            continue
        if not (isinstance(o, dict) and o.get("ok") and o.get("hypothesis")):
            continue
        hid = o.get("hypothesis")
        action = "propose" if name == "graph_propose_hypothesis" else "update"
        if action == "propose":
            refs = _split_ids(args.get("basis"))
            ev = {
                "ts": ts, "agent": agent, "action": "propose", "target": hid,
                "title": _short(args.get("claim"), 120),
                "body": "类别: " + str(args.get("klass") or "") +
                        "\nconsumer: " + str(args.get("consumer") or "") +
                        "\n预期: " + str(args.get("expected_channel") or "") + ":" +
                        str(args.get("expected_match") or "") + " @" + str(args.get("window_s") or 0) + "s" +
                        "\n验证: " + str(args.get("test_plan") or "") +
                        "\n成功: " + str(args.get("success_criteria") or "") +
                        "\n否证: " + str(args.get("kill_criteria") or ""),
                "refs": refs,
                "meta": {"klass": args.get("klass") or "", "status": o.get("status") or "proposed"},
            }
        else:
            ev_refs = _split_ids(args.get("evidence"))
            status = str(args.get("status") or "")
            note = str(args.get("note") or "")
            ev = {
                "ts": ts, "agent": agent, "action": "update", "target": hid,
                "title": ("→ " + status) + ((" · " + _short(note, 90)) if note else ""),
                "body": ("状态 → " + status).strip() +
                        (("\n证据: " + ",".join(ev_refs)) if ev_refs else "") +
                        (("\n说明: " + note) if note else ""),
                "refs": ev_refs,
                "meta": {"status": status, "evidence": ",".join(ev_refs)},
            }
        trace_hyps.setdefault(hid, []).append(ev)
    for hid, evs in trace_hyps.items():
        events.extend(evs)
    for h in hyps.values():
        hid = h.get("id")
        if trace_hyps.get(hid):
            continue
        rows = [r for r in hyp_lines if r.get("id") == hid]
        prev = None
        for i, r in enumerate(rows):
            actor = r.get("owner") or "?"
            if i == 0:
                events.append({
                    "ts": r.get("created") or r.get("updated") or 0, "agent": actor,
                    "action": "propose", "target": hid,
                    "title": _short(r.get("claim"), 120),
                    "body": str(r.get("claim") or ""),
                    "refs": r.get("basis") or [],
                    "meta": {"klass": r.get("class") or "", "status": r.get("status") or "proposed"},
                })
            else:
                if prev and all(r.get(k) == prev.get(k) for k in ("status", "owner", "result", "evidence")):
                    continue
                status = str(r.get("status") or "")
                note = str(r.get("result") or "")
                events.append({
                    "ts": r.get("updated") or 0, "agent": actor, "action": "update",
                    "target": hid, "title": ("→ " + status) + ((" · " + _short(note, 90)) if note else ""),
                    "body": ("状态 → " + status) + (("\n说明: " + note) if note else ""),
                    "refs": r.get("evidence") or [],
                    "meta": {"status": status, "evidence": ",".join(r.get("evidence") or [])},
                })
            prev = r
    events.sort(key=lambda e: (e.get("ts") or 0, str(e.get("agent") or ""), str(e.get("action") or "")))

    by_agent, by_action = {}, {}
    matrix = {}
    for e in events:
        by_agent[e.get("agent") or "?"] = by_agent.get(e.get("agent") or "?", 0) + 1
        by_action[e.get("action") or ""] = by_action.get(e.get("action") or "", 0) + 1
        from_agent = e.get("agent") or "?"
        for ref in e.get("refs") or []:
            owner = fact_owner.get(ref) or ""
            if owner and owner != "?" and from_agent != "?" and owner != from_agent:
                key = (from_agent, owner)
                matrix[key] = matrix.get(key, 0) + 1
    return {
        "project": project_id,
        "work": str(work),
        "target": run.get("target") or result.get("target") or "",
        "goal": run.get("goal") or result.get("goal") or "",
        "events": events,
        "fact_owners": fact_owner,
        "counts": {"total": len(events), "by_agent": by_agent, "by_action": by_action},
        "matrix": [{"from": a, "to": b, "count": c} for (a, b), c in
                   sorted(matrix.items(), key=lambda kv: (-kv[1], kv[0]))],
        "now": time.time(),
    }


def _build_registries(work: Path):
    from agentlab.tools import default_registry, board_registry, clean_asset_registry
    from agentlab.reasoning_graph import ReasoningGraph
    from agentlab.reasoning_agents import _add_graph_tools
    from agentlab.gateway_client import GatewayClient, gateway_registry as _gw_registry
    regs, errors = [], []

    def add(key, label, fn):
        try:
            regs.append((key, label, fn()))
        except Exception as exc:
            errors.append("%s: %s" % (label, str(exc)[:200]))

    add("default", "默认工具 default_registry", lambda: default_registry(work / "default"))

    def board_reg():
        d = work / "board"
        g = ReasoningGraph(d, target="192.0.2.1", goal="root flag")
        return board_registry(d, g.board, task_id="")

    add("board", "黑板工具 board_registry", board_reg)

    def main_reg():
        d = work / "main"
        g = ReasoningGraph(d, target="192.0.2.1", goal="root flag")
        reg = board_registry(d, g.board, task_id="")
        _add_graph_tools(reg, g, "A")
        return reg

    add("main", "主线装配 reasoning_agents（含猜想工具）", main_reg)
    add("gateway", "Tool Gateway（未接入主线）", lambda: _gw_registry(GatewayClient("http://127.0.0.1:8080")))

    def asset_reg():
        from agentlab.blackboard_agents import Messages
        from agentlab.asset_graph import AssetGraph, EvidenceStore
        d = work / "asset"
        return clean_asset_registry(d, Messages(d / "messages.jsonl"), "A",
                                    AssetGraph(d), EvidenceStore(d / "observations.jsonl"))

    add("asset", "资产图试点 clean_asset_registry", asset_reg)
    return regs, errors


def tools_data(work=None, project_id=""):
    work = Path(work) if work else None
    out = {"project": project_id, "registries": [], "tools": [], "usage": {}, "errors": [],
           "generated_at": time.time()}
    try:
        with tempfile.TemporaryDirectory() as td:
            regs, errors = _build_registries(Path(td))
            out["errors"] = errors
            tools = {}
            for key, label, reg in regs:
                names = reg.names()
                out["registries"].append({"key": key, "label": label,
                                          "count": len(names), "names": names})
                for n in names:
                    t = reg.get(n)
                    item = tools.setdefault(n, {
                        "name": n, "description": str(getattr(t, "description", "") or ""),
                        "risk": getattr(t, "risk", "") or "",
                        "parameters": getattr(t, "parameters", {}) or {},
                        "registries": [],
                    })
                    if key not in item["registries"]:
                        item["registries"].append(key)
            out["tools"] = sorted(tools.values(), key=lambda x: x["name"])
    except Exception as exc:
        out["errors"].append("构建工具目录失败: " + str(exc)[:300])
    usage = {}
    if work is not None:
        for tf, agent, ts, e in _iter_trace_tools(work):
            name = e.get("name") or "?"
            rec = usage.setdefault(name, {"calls": 0, "agents": {}, "errors": 0, "last_ts": 0})
            rec["calls"] += 1
            rec["agents"][agent] = rec["agents"].get(agent, 0) + 1
            obs = str(e.get("observation") or "")
            if obs.startswith("[工具报错]") or obs.startswith("[未认领意图]") or obs.startswith("[预算已用尽]"):
                rec["errors"] += 1
            rec["last_ts"] = max(rec["last_ts"], ts)
    out["usage"] = usage
    out["totals"] = {"tools": len(out["tools"]),
                     "registries": len(out["registries"]),
                     "calls": sum((u.get("calls") or 0) for u in usage.values())}
    return out
