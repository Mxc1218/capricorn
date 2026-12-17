"""把摩羯的黑板/任务，翻译成他那套前端（Lucy tree UI）认识的形状。

为什么是适配而不是复刻：
    对完字段之后两边几乎是同一个模型 —— intent↔task、fact↔fact、
    trigger/produce/merge 同名同义。复刻等于把 200KB 的渲染/布局/动画重写一遍，
    适配只需要把字段名对上。

他期望的两个接口：
    GET /tree/projects            项目列表
    GET /projects/<pid>/tree      单项目图：{project, facts, intents, edges, hints, summary}

他读的字段（从 JS 里抠出来的，不是猜的）：
    fact   : id, description, source_intent, evidence_status, ts/created_at, tags, flags
    intent : id, project_id, description, execution_state, state_label, running, open,
             created_at, concluded_at, last_heartbeat_at, to_fact_id, merged_into, worker
    edge   : type(trigger|produce|merge), from, to
"""
from __future__ import annotations

import json
import time
import re

from agentlab.goal import GoalSpec
from agentlab.state import stale_threshold

_FLAG_RE = re.compile(r"flag\{[0-9a-fA-F-]{8,}\}")
from pathlib import Path

# 我们的状态 → 他的 execution_state
STATE_MAP = {
    "pending": "waiting",
    "running": "executing",
    "stalled": "stalled",
    "done": "closed",
    "failed": "closed",
    "merged": "merged",
}
LABEL = {
    "waiting": "待认领",
    "executing": "正在验证",
    "stalled": "验证活动失联",
    "closed": "已收敛",
    "merged": "已合并",
}


def _iso(ts: float | None) -> str | None:
    if not ts:
        return None
    # ★ 必须发 UTC 并带 Z：他那边 stamp() 对"不带时区"的 ISO 一律当 UTC，
    #   而我们原来发的是本地时间（+8），被当成 UTC 就成了"未来的时间"，
    #   now-created 为负 → max(0, …) 截成 0 → 项目总用时永远显示 0.0 秒。
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _read_jsonl(path: Path) -> list[dict]:
    out = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    except Exception:
        pass
    return out


def _fold(rows: list[dict]) -> dict[str, dict]:
    folded: dict[str, dict] = {}
    for r in rows:
        if r.get("id"):
            folded[r["id"]] = r
    return folded


def _flag_in(text: str) -> str:
    """从任意文本里抠 flag，**URL 编码的也认**。

    实测（e1-04）：flag 出现在 Set-Cookie 里是 `flag%7Ba7a923a9-...%7D`，
    正则只认 `flag{...}` 会漏掉 —— 而那条恰好是唯一拿到 flag 的事实，
    结果图上终点连到了另一条后补的事实，看起来像"没连上"。
    """
    if not text:
        return ""
    m = _FLAG_RE.search(text)
    if m:
        return m.group(0)
    decoded = (text.replace("%7B", "{").replace("%7b", "{")
                    .replace("%7D", "}").replace("%7d", "}"))
    m = _FLAG_RE.search(decoded)
    return m.group(0) if m else ""


def build_project(source: dict) -> dict:
    """source: {project_id, title, board_path, tasks_path, live_dir}"""
    pid = source["project_id"]
    facts_raw = _read_jsonl(Path(source["board_path"])) if source.get("board_path") else []
    tasks_raw = _read_jsonl(Path(source["tasks_path"])) if source.get("tasks_path") else []
    tasks = _fold(tasks_raw)

    hb = {}
    live_dir = source.get("live_dir")
    if live_dir and Path(live_dir).exists():
        for f in Path(live_dir).glob("*.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                if d.get("worker"):
                    hb[d["worker"]] = d.get("updated") or 0
            except Exception:
                pass

    now = time.time()
    facts, intents, edges = [], [], []

    for f in facts_raw:
        content = f.get("content") or ""
        flag = _flag_in(content)
        if not flag and (f.get("kind") == "flag" or "flag" in content.lower()):
            m32 = re.search(r"\b[0-9a-fA-F]{32}\b", content)
            if m32:
                flag = m32.group(0)
        status = f.get("evidence_status") or ("accepted_receipt" if flag and f.get("kind") == "flag" else "unverified")
        if flag and f.get("kind") == "flag" and status == "accepted":
            status = "accepted_receipt"
        facts.append({
            "id": f.get("id"),
            "description": content,
            "source_intent": f.get("produced_by") or None,
            "evidence_status": status,
            "ts": f.get("ts") or 0,
            "created_at": _iso(f.get("ts")),
            "tags": f.get("tags") or [],
            "kind": f.get("kind") or "",
            "flags": [flag] if flag else [],
        })

    for tid, t in tasks.items():
        status = t.get("status") or "pending"
        state = STATE_MAP.get(status, "waiting")
        started = t.get("started_at") or 0
        ended = t.get("ended_at") or 0
        beat = hb.get(t.get("worker") or tid) or t.get("updated") or started or 0
        # 阈值跟 shell 超时联动：固定 90 秒会把一条 180 秒的命令误判成失联。
        if state == "executing" and beat and (now - beat) > stale_threshold():
            state = "stalled"
        intents.append({
            "id": tid,
            "project_id": pid,
            "title": t.get("title") or "",
            "description": (t.get("title") or "") + "\\n" + (t.get("detail") or ""),
            "execution_state": state,
            "state_label": LABEL.get(state, state),
            "running": state == "executing",
            "open": not ended,
            "stale": state == "stalled",
            "created_at": _iso(t.get("created")),
            "concluded_at": _iso(ended) if ended else None,
            "last_heartbeat_at": _iso(beat) if beat else None,
            # 他的 execution-clock.js 读这四个；缺一个计时器就显示 0.0 秒
            "execution_started_at": _iso(started) if started else None,
            "execution_ended_at": _iso(ended) if ended else None,
            "validation_total_s": round(max(0.0, ((ended or now) - started)), 1) if started else 0,
            "validation_active_since": _iso(started) if (started and not ended) else None,
            "to_fact_id": (t.get("produced") or [None])[0],
            "merged_into": t.get("merged_into") or None,
            "worker": t.get("worker") or tid,
            "result": t.get("result") or "",
        })
        for fid in t.get("from_facts") or []:
            edges.append({"type": "trigger", "from": fid, "to": tid})
        for fid in t.get("produced") or []:
            edges.append({"type": "produce", "from": tid, "to": fid})
        if t.get("merged_into"):
            edges.append({"type": "merge", "from": tid, "to": t["merged_into"]})

    # ★ 事实写入时就带 produced_by（当前意图），但 Task.produced 只在意图收尾才回填。
    #   运行中/未收尾的意图，如果只等 produced 列表，新事实就没有归属，
    #   前端会把它们排到最左列而不是该意图的右边。用事实的 produced_by 补 produce 边。
    known_intents = set(tasks)
    edge_keys = {(e["type"], e["from"], e["to"]) for e in edges}
    for f in facts_raw:
        sid = f.get("produced_by") or ""
        fid = f.get("id")
        if sid and fid and sid in known_intents:
            key = ("produce", sid, fid)
            if key not in edge_keys:
                edges.append({"type": "produce", "from": sid, "to": fid})
                edge_keys.add(key)

    # 事实之间的支撑关系 → 他也认 produce，但这里用一个不冲突的 type，前端会当普通边处理
    for f in facts:
        for ref in (_read_refs(facts_raw, f["id"])):
            edges.append({"type": "trigger", "from": ref, "to": f["id"]})

    # ★ 起点/终点的连线放在下面（origin/goal 事实创建之后）——
    #   这里只是占位注释，别在它们还不存在时判断。

    # ★ 读 run.json：有结束时间就把项目标成 finished。
    #   否则前端认为项目还在 active，"项目总用时"会一直涨（实测跑完后 8 分钟还在涨）。
    run_meta = {}
    try:
        rp = Path(source["tasks_path"]).parent / "run.json"
        if rp.exists():
            run_meta = json.loads(rp.read_text(encoding="utf-8"))
    except Exception:
        run_meta = {}

    rounds = []
    try:
        rp = Path(source["tasks_path"]).parent / "rounds.json"
        if rp.exists():
            rounds = json.loads(rp.read_text(encoding="utf-8")).get("rounds") or []
    except Exception:
        rounds = []

    # ★ 起点 / 终点：用前端【原生支持】的 origin / goal 两个特殊事实。
    #   （legacy/tree/graph.js 里 origin/goal 会排到触发带最前、并加 special 样式）
    #   起点 = 一开始给执行者的地址；终点 = 要达到的条件（flag）。没拿到就写"未达成"。
    target = ""
    try:
        goal_txt = (Path(source["tasks_path"]).parent / "goal.txt").read_text(encoding="utf-8")
        m = re.search(r"(\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?)", goal_txt)
        target = m.group(1) if m else ""
    except Exception:
        target = ""
    spec = GoalSpec.load(Path(source["tasks_path"]).parent)
    # ★ 收集【所有】命中目标的事实，而不是只取第一条：
    #   一轮里可能有多面旗、或多条证据都提到它；只连一条会看不出"谁发现的"。
    hit_facts = []
    for f in facts:
        hits = spec.find_all(f.get("description") or "")
        if hits:
            hit_facts.append((f["id"], hits))
    flag_txt = ""
    if hit_facts:
        flag_txt = hit_facts[0][1][0]
    if not flag_txt:
        try:
            flag_txt = (Path(source["tasks_path"]).parent / "flag.txt").read_text(encoding="utf-8").strip()
        except Exception:
            flag_txt = ""
    first_ts = min([f.get("ts") or now for f in facts] or [now])
    facts.insert(0, {
        "id": "origin",
        "description": "起点：%s" % (target or "（goal.txt 里没有地址）"),
        "source_intent": None,
        "evidence_status": "accepted",
        "ts": first_ts,
        "created_at": _iso(first_ts),
        "tags": ["起点"],
        "flags": [],
    })
    # 终点卡片上要写【我们设置的目标】，而不是只写一个"未达成"——
    # 从 goal.txt 里取出"任务/目标"那一行，压缩成一句话。
    goal_summary = spec.text or ""
    planner_goal = None
    for f in facts_raw:
        if (f.get("kind") or "") == "goal":
            planner_goal = f
            break
    try:
        for line in (Path(source["tasks_path"]).parent / "goal.txt").read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith(("任务：", "任务:")):
                goal_summary = line.split("：", 1)[-1].split(":", 1)[-1].strip()
                break
        if not goal_summary:
            for line in (Path(source["tasks_path"]).parent / "goal.txt").read_text(encoding="utf-8").splitlines():
                if line.strip().startswith(("目标：", "目标:")):
                    goal_summary = line.split("：", 1)[-1].split(":", 1)[-1].strip()
                    break
    except Exception:
        goal_summary = ""
    goal_text = goal_summary or "（goal.txt 里没有任务描述）"
    if flag_txt:
        goal_text += " · 已达成 " + flag_txt

    facts.append({
        "id": "goal",
        "description": "终点：%s" % ((planner_goal.get("content") or "") if planner_goal else goal_text),
        "source_intent": None,
        "evidence_status": "accepted" if (flag_txt or planner_goal) else "unverified",
        "ts": now,
        "created_at": _iso(now),
        "tags": ["终点"],
        "flags": [],
    })
    # ★ 起点 → 第一轮推断：没有 from_facts 的任务就是直接从起点派出去的
    for tid, t2 in tasks.items():
        if not (t2.get("from_facts") or []):
            edges.append({"type": "trigger", "from": "origin", "to": tid})

    # ★ 终点连线：只有真拿到 flag 才连 flag → goal；没拿到就让它悬着，
    #   "悬空"本身就是"还没达成"的视觉表达。
    if planner_goal is not None:
        # 规划者申报完成：按它给的依据连线（这些 id 已在 orchestrator 校验过存在）
        for ref in (planner_goal.get("refs") or []):
            edges.append({"type": "produce", "from": ref, "to": "goal"})
    else:
        for fid, _hits in hit_facts:
            edges.append({"type": "produce", "from": fid, "to": "goal"})


    # ★ 2026-12-09：旧前端的总计时读 summary.project_span_s。
    #   原来它按 max(task.ended_at or now) - min(task.created) 算，
    #   已结束的项目里那些没写 ended_at 的任务会被算到"现在"，
    #   r6 实际 30 分钟被显示成 1 小时 42 分。这里优先用 run.json 的 elapsed_s，
    #   没有才用 run.started_at/ended_at，最后才退回任务时间。
    run_start = run_meta.get("started_at") or source.get("created_at") or         min([t.get("created") or now for t in tasks.values()] or [now])
    run_end = run_meta.get("ended_at")
    elapsed = run_meta.get("elapsed_s")
    if elapsed is None and run_start:
        elapsed = (run_end or now) - run_start
    if elapsed is None:
        elapsed = max([(t.get("ended_at") or now) for t in tasks.values()] + [now]) -             min([(t.get("created") or now) for t in tasks.values()] + [now])
    run_start_iso = _iso(run_start)
    run_end_iso = _iso(run_end)

    by_intent = {i["id"]: [] for i in intents}
    loose = []
    for f in facts:
        sid = f.get("source_intent")
        if sid in by_intent:
            by_intent[sid].append(f["id"])
        else:
            loose.append(f["id"])
    lanes = [{"intent": i, "card_ids": by_intent[i["id"]]} for i in intents]

    return {
        "project": {
            "id": pid,
            "title": source.get("title") or pid,
            "platform": source.get("platform") or "local",
            "status": "finished" if run_end else (source.get("status") or "active"),
            "started_at": run_start_iso,
            "ended_at": run_end_iso,
            "elapsed_s": elapsed,
            "run_started_at": run_start_iso,
            "run_ended_at": run_end_iso,
            # 项目创建时间 = 最早那条任务的派发时刻；缺了就用现在（会显示 0.0 秒，那是真话）
            "created_at": _iso(source.get("created_at")) or _iso(min([t.get("created") or now for t in tasks.values()] or [now])),
        },
        "run": {"id": pid, "started_at": run_start_iso, "ended_at": run_end_iso},
        "facts": facts,
        "intents": intents,
        "edges": edges,
        "hints": [],
        "rounds": rounds,
        "lanes": lanes,
        "loose": loose,
        "summary": {
            "fact_count": len(facts),
            "intent_count": len(intents),
            "edge_count": len(edges),
            # 他顶部那几个计数器读的是 summary.*，缺一个就显示 undefined/NaN
            "executing_intents": sum(1 for i in intents if i["execution_state"] == "executing"),
            "waiting_intents": sum(1 for i in intents if i["execution_state"] == "waiting"),
            "stale_intents": sum(1 for i in intents if i["execution_state"] == "stalled"),
            "awaiting_heartbeat_intents": 0,
            "dangling_references": 0,
            "accepted_receipts": sum(1 for f in facts if f["evidence_status"] == "accepted" and f.get("kind") == "flag"),
            "last_activity_ts": max([f.get("ts") or 0 for f in facts] + [0]),
            "first_fact_ts": min([f.get("ts") or 0 for f in facts if f.get("ts")] + [0]),
            "last_fact_ts": max([f.get("ts") or 0 for f in facts] + [0]),
            "project_span_s": round(elapsed, 1),
        },
        "dangling_references": [],
        # 他那套计时器的基准是【服务端时间】（core.js: setClock(data.server_now_ts)），
        # 缺了它前端只能退回本机时钟；跨机器调试时计时会漂。
        "server_now_ts": time.time(),
    }


def _read_refs(facts_raw: list[dict], fid: str) -> list[str]:
    for f in facts_raw:
        if f.get("id") == fid:
            return [r for r in (f.get("refs") or []) if r]
    return []


def list_projects(sources: list[dict]) -> list[dict]:
    out = []
    for s in sources:
        facts = _read_jsonl(Path(s["board_path"])) if s.get("board_path") else []
        tasks = _fold(_read_jsonl(Path(s["tasks_path"]))) if s.get("tasks_path") else {}
        out.append({
            "id": s["project_id"],
            "title": s.get("title") or s["project_id"],
            "platform": s.get("platform") or "local",
            "status": s.get("status") or "active",
            "created_at": _iso(s.get("created_at")) or _iso(min([t.get("created") or time.time() for t in tasks.values()] or [time.time()])),
            "fact_count": len(facts),
            "intent_count": len(tasks),
            "archived": bool(s.get("archived")),
        })
    # 排序用真实创建时间（他那套按 created_at 倒序，最新的排第一）。
    # 不能伪造：『项目总用时』就是 now-created，伪造会让计时器永远显示 0.0 秒。
    out.sort(key=lambda x: x["created_at"] or "", reverse=True)
    return out
