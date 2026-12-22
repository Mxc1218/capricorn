"""调试台服务端 —— 只读，标准库，一条命令起。

    python -m viz.server --port 8770

它读三个地方：
    eval/results/<run>/<task>.json          每题结论
    eval/results/<run>/<task>/work/traces/  步骤事件
    eval/boards/<task>.jsonl                黑板
    live/<task>.json                        执行者当前的实时状态
"""
from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from agentlab.state import fact_tone, task_view

HERE = Path(__file__).resolve().parent
LEGACY = HERE / "legacy"
PROJECT = HERE.parent
RESULTS = PROJECT / "eval" / "results"
BOARDS = PROJECT / "eval" / "boards"
LIVE = PROJECT / "live"
WORKDIR = None  # 兼容单轮
WORKDIRS = []   # --workdir 可重复：多轮对比（HTB r1 / r2）
RUNS_ROOTS = [] # --runs-root：扫描目录下一层的所有项目（bench/runs_htb）
SERVER_STARTED = time.time()  # 开发者面板：/api/dev 显示服务运行时长


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def read_jsonl(path: Path):
    out = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    except Exception:
        pass
    return out


def project_sources():
    # 一个跑过的项目 = (run 目录, 题目名)。他那边一个 project 就是一次尝试。
    out = []
    # 跑分（bench/runs/<code>）也是"项目"，同一个界面里应该看得到。
    # ★ 注意它和 eval/results 是两套目录：跑分自己带 board/live/traces，
    #   不复用 eval/boards，否则不同题的黑板会串在一起。
    for root_name, prefix, label, is_archived in (("bench/runs", "bench-", "跑分 ", False),
                                                    ("bench/runs_htb", "lab-", "靶机 ", False),
                                                    ("bench/vulnhub10", "vh-", "靶机 ", False),
                                                    ("bench/archive/vulnhub10", "vh-arch-", "归档 ", True)):
        bench = PROJECT / root_name
        if not bench.exists():
            continue
        for run in sorted(bench.iterdir()):
            if not run.is_dir():
                continue
            bt = run / "tasks.jsonl"
            if not bt.exists():
                continue
            out.append({
                "project_id": prefix + run.name,
                "title": label + run.name,
                "board_path": str(run / "board.jsonl"),
                "tasks_path": str(bt),
                "live_dir": str(run / "live"),
                "archived": is_archived,
            })

    if not RESULTS.exists():
        return out
    used = set()
    for d in sorted(RESULTS.iterdir()):
        if not d.is_dir():
            continue
        for sub in sorted(d.iterdir()):
            if not sub.is_dir():
                continue
            tasks = sub / "work" / "tasks.jsonl"
            if not tasks.exists():
                continue
            pid = sub.name if sub.name not in used else d.name + ":" + sub.name
            used.add(pid)
            out.append({
                "project_id": pid,
                "title": sub.name + " · " + d.name,
                "board_path": str(BOARDS / (sub.name + ".jsonl")),
                "tasks_path": str(tasks),
                "live_dir": str(LIVE),
            })
    return out


def _candidate_workdirs():
    """--workdir 显式给的 + --runs-root 下扫出来的，去重。"""
    seen, out = set(), []
    for w in WORKDIRS:
        r = w.resolve()
        if r not in seen:
            seen.add(r); out.append(r)
    for root in RUNS_ROOTS:
        if not root.exists():
            continue
        for d in sorted(root.iterdir(), key=lambda x: x.stat().st_mtime if x.exists() else 0, reverse=True):
            if not d.is_dir():
                continue
            if not ((d / "tasks.jsonl").exists() or (d / "board.jsonl").exists()):
                continue
            r = d.resolve()
            if r not in seen:
                seen.add(r); out.append(r)
    return out


def _live_dirs():
    ws = _candidate_workdirs()
    return [w / "live" for w in ws] if ws else [LIVE]


def _live_dir() -> Path:
    return _live_dirs()[0]


def list_runs():
    # 单轮目录模式：直接把 workdir 当成唯一 run，省得为 HTB 造 eval/results 目录树
    workdirs = _candidate_workdirs()
    if workdirs:
        out = []
        for work in workdirs:
            traces = work / "traces"
            out.append({"run": work.name, "tasks": [{
                "task": work.name, "solved": None, "elapsed_s": None, "steps": None,
                "tokens": 0, "error": "", "work": str(work),
                "has_trace": traces.exists() and any(traces.glob("*.jsonl")),
                "has_graph": (work / "tasks.jsonl").exists(),
            }]})
        return out
    runs = []
    if not RESULTS.exists():
        return runs
    for d in sorted(RESULTS.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        tasks = []
        for f in sorted(d.glob("*.json")):
            if f.name in ("summary.json",):
                continue
            data = read_json(f, {}) or {}
            name = data.get("task", f.stem)
            work = d / name / "work"
            traces = work / "traces"
            has_trace = traces.exists() and any(traces.glob("*.jsonl"))
            has_graph = ((work / "tasks.jsonl").exists() or (d / name / "tasks.jsonl").exists()) and (BOARDS / (name + ".jsonl")).exists()
            tasks.append({
                "has_trace": bool(has_trace),
                "has_graph": bool(has_graph),
                "task": name,
                "solved": data.get("solved"),
                "elapsed_s": data.get("elapsed_s"),
                "steps": data.get("steps"),
                "tokens": (data.get("prompt_tokens") or 0) + (data.get("completion_tokens") or 0),
                "error": data.get("error") or "",
                "work": str((d / name / "work").as_posix()),
            })
        # 也扫子目录：编排跑出来的结果没有 <task>.json，但 work/tasks.jsonl 在
        for sub in sorted(d.iterdir()):
            if not sub.is_dir(): continue
            if any(t["task"] == sub.name for t in tasks): continue
            work = sub / "work"
            if not (work / "tasks.jsonl").exists(): continue
            tasks.append({
                "task": sub.name, "solved": False, "elapsed_s": None, "steps": None,
                "tokens": 0, "error": "", "work": str(work.as_posix()),
                "has_trace": (work / "traces").exists() and any((work / "traces").glob("*.jsonl")),
                "has_graph": (BOARDS / (sub.name + ".jsonl")).exists(),
            })
        runs.append({"run": d.name, "tasks": tasks})
    return runs


def load_live():
    out = []
    for live in _live_dirs():
        if not live.exists():
            continue
        for f in sorted(live.glob("*.json")):
            data = read_json(f)
            if data:
                out.append(data)
    return out


def _board_path(work: Path) -> Path:
    """黑板文件在哪。三处都看一眼，别让调用方猜目录层级。"""
    for candidate in (work / "board.jsonl", work.parent / "board.jsonl"):
        if candidate.exists():
            return candidate
    return BOARDS / (work.parent.name + ".jsonl")


def load_graph(work: str):
    """把事实与任务摊成节点 + 边 —— 前端画树就靠这个。

    边只有两种，和原来那套一一对应：
        trigger  fact  → task   （依据这条事实派了这个任务）
        produce  task  → fact   （这条任务产出了这条事实）
    """
    d = Path(work)
    nodes, edges = [], []
    # 任务文件可能在工作目录里（编排写的），也可能在上一层（评测台写的），两处都看
    task_file = d / "tasks.jsonl"
    if not task_file.exists():
        task_file = d.parent / "tasks.jsonl"
    import time as _time
    now = _time.time()
    hb = {}
    for _ld in _live_dirs():
        if _ld.exists():
            for f in _ld.glob("*.json"):
                d2 = read_json(f, {}) or {}
                if d2.get("worker"):
                    hb[d2["worker"]] = d2.get("updated") or 0
    if task_file.exists():
        folded = {}
        for rec in read_jsonl(task_file):
            folded[rec.get("id")] = rec
        for tid, t in folded.items():
            from types import SimpleNamespace

            view = task_view(SimpleNamespace(
                created=t.get("created") or 0, started_at=t.get("started_at") or 0,
                ended_at=t.get("ended_at") or 0, status=t.get("status") or "pending",
                updated=t.get("updated") or 0), now=now, heartbeat=hb.get(t.get("worker") or tid))
            nodes.append({"id": tid, "type": "task", "title": t.get("title", ""),
                          "view": view,
                          "status": t.get("status", ""), "result": (t.get("result") or "")[:200],
                          "detail": (t.get("detail") or "")[:300],
                          "created": t.get("created") or 0, "updated": t.get("updated") or 0,
                          "started_at": t.get("started_at") or 0, "ended_at": t.get("ended_at") or 0,
                          "worker": t.get("worker") or "", "merged_into": t.get("merged_into") or "",
                          "from_facts": t.get("from_facts") or [], "produced": t.get("produced") or []})
            for fid in t.get("from_facts") or []:
                edges.append({"from": fid, "to": tid, "kind": "trigger"})
            for fid in t.get("produced") or []:
                edges.append({"from": tid, "to": fid, "kind": "produce"})
            if t.get("merged_into"):
                edges.append({"from": tid, "to": t["merged_into"], "kind": "merge"})
    # 黑板事实：优先用工作目录自带的（跑分每题目录一份），
    # 其次看上一层（评测台的 <run>/<task>/work），最后退回 eval/boards/<题目>.jsonl。
    # ★ 2026-11-23：原来写死 BOARDS / d.parent.name —— 对 bench/runs/e1-01 得到
    #   boards/runs.jsonl，于是 /console 里任务节点在、事实一条都没有（实测 0 facts、13 条悬空边）。
    board_file = _board_path(d)
    if board_file.exists():
        for f in read_jsonl(board_file):
            nodes.append({"id": f.get("id"), "type": "fact", "kind": f.get("kind"),
                          "content": (f.get("content") or "")[:200],
                          "refs": f.get("refs") or [], "produced_by": f.get("produced_by") or "",
                          "evidence_status": f.get("evidence_status") or "unverified",
                          "ts": f.get("ts") or 0})
            for ref in f.get("refs") or []:
                # 事实之间是「支撑」关系，和任务那一侧的 trigger/produce 分开
                edges.append({"from": ref, "to": f.get("id"), "kind": "support"})
    return {"nodes": nodes, "edges": edges}


def load_lanes(work: str):
    """一个 trace 文件 = 一个执行者 = 一条泳道。

    ★ 借鉴他原来那个前端的核心：不按「文件」列，按「人」列。
      每行是一个 agent，横轴是步数，方块是工具调用 —— 一眼看出谁在干什么、卡在哪。
    """
    d = Path(work) / "traces"
    if not d.exists():
        return []
    lanes = []
    for f in sorted(d.glob("*.jsonl")):
        ev = read_jsonl(f)
        if not ev:
            continue
        start = next((e for e in ev if e.get("kind") == "run_start"), {})
        lanes.append({
            "name": f.stem.replace("run-", ""),
            "task": (start.get("task") or "")[:80],
            "events": ev,
        })
    return lanes


def load_assetgraph(work: str):
    p = Path(work) / "asset_graph.json"
    return read_json(p, {}) or {"entities": [], "relations": [], "properties": [], "claims": []}


def load_chat(work: str):
    return read_jsonl(Path(work) / "messages.jsonl")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, raw: bytes, ctype: str):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _json(self, obj):
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_POST(self):
        from urllib.parse import parse_qs, urlparse
        u = urlparse(self.path)
        if u.path not in ("/api/assets/upload", "/api/assets/clear"):
            return self._json({"ok": False, "error": "unknown endpoint"})
        qs = parse_qs(u.query)
        pid = (qs.get("project") or [""])[0]
        src = next((s for s in project_sources() if s["project_id"] == pid), None)
        if not src:
            return self._json({"ok": False, "error": "未知项目: " + str(pid)})
        from viz.dev_panel import _work_of
        work = _work_of(src)
        if work is None:
            return self._json({"ok": False, "error": "找不到项目目录: " + str(pid)})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        if length > 5 * 1024 * 1024:
            return self._json({"ok": False, "error": "上传过大（>5MB）"})
        raw_body = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw_body.decode("utf-8", errors="replace") or "{}")
        except Exception as exc:
            return self._json({"ok": False, "error": "请求不是合法 JSON: " + str(exc)})
        from agentlab.human_assets import parse_upload, save_upload, clear_upload
        if u.path.endswith("/clear") or (isinstance(body, dict) and body.get("clear")):
            clear_upload(work)
            return self._json({"ok": True, "human": {"nodes": [], "edges": [], "filename": "", "uploaded_at": 0}})
        filename = str(body.get("filename") or "") if isinstance(body, dict) else ""
        raw = body
        if isinstance(body, dict) and "text" in body:
            raw, err = parse_upload(str(body.get("text") or ""))
            if err:
                return self._json({"ok": False, "error": err})
            filename = filename or str(body.get("filename") or "pasted.json")
        if not isinstance(raw, dict):
            return self._json({"ok": False, "error": "上传内容需为 nodes/edges 或 entities/relations JSON"})
        try:
            data = save_upload(work, raw, filename=filename)
        except Exception as exc:
            return self._json({"ok": False, "error": "保存失败: " + str(exc)})
        return self._json({"ok": True, "human": data})

    def do_GET(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            # 2026-12-09：旧版 Lucy/Cairn 前端回到 /；新调试台仍在 /console。
            return self._send((LEGACY / "index.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/console":
            return self._send((HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/prompts":
            # 提示词查看器：每一轮实际发给模型的完整请求
            return self._send((HERE / "prompts.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/agents":
            # 三个独立 agent 的实时状态卡（live/*.json + tasks/traces 汇总）
            return self._send((HERE / "agents.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/dev":
            # 开发者面板：所有项目一览 + 系统状态 + 单项目详情
            return self._send((HERE / "dev.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/api/dev":
            from viz.dev_panel import build_dev
            return self._json(build_dev(project_sources(), SERVER_STARTED))
        if u.path == "/api/dev/run":
            from viz.dev_panel import run_detail, _work_of
            pid = (qs.get("project") or [""])[0]
            src = next((s for s in project_sources() if s["project_id"] == pid), None)
            if not src:
                return self._json({"error": "未知项目: " + str(pid)})
            work = _work_of(src)
            if work is None:
                return self._json({"error": "找不到项目目录: " + str(pid)})
            return self._json(run_detail(pid, work))
        if u.path == "/panel.css":
            return self._send((HERE / "panels.css").read_bytes(), "text/css; charset=utf-8")
        if u.path == "/hypotheses":
            return self._send((HERE / "capricorn-live.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/capricorn":
            return self._send((HERE / "capricorn-live.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/messages":
            return self._send((HERE / "messages.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/tools":
            return self._send((HERE / "tools.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/api/tree":
            from viz.panels_data import tree_data
            from viz.dev_panel import _work_of
            pid = (qs.get("project") or [""])[0]
            src = next((s for s in project_sources() if s["project_id"] == pid), None)
            if not src:
                return self._json({"error": "未知项目: " + str(pid)})
            work = _work_of(src)
            if work is None:
                return self._json({"error": "找不到项目目录: " + str(pid)})
            return self._json(tree_data(work, pid))
        if u.path == "/api/assets":
            from viz.panels_data import assets_data
            from viz.dev_panel import _work_of
            pid = (qs.get("project") or [""])[0]
            src = next((s for s in project_sources() if s["project_id"] == pid), None)
            if not src:
                return self._json({"error": "未知项目: " + str(pid)})
            work = _work_of(src)
            if work is None:
                return self._json({"error": "找不到项目目录: " + str(pid)})
            return self._json(assets_data(work, pid))
        if u.path == "/api/messages":
            from viz.panels_data import messages_data
            from viz.dev_panel import _work_of
            pid = (qs.get("project") or [""])[0]
            src = next((s for s in project_sources() if s["project_id"] == pid), None)
            if not src:
                return self._json({"error": "未知项目: " + str(pid)})
            work = _work_of(src)
            if work is None:
                return self._json({"error": "找不到项目目录: " + str(pid)})
            return self._json(messages_data(work, pid))
        if u.path == "/api/tools":
            from viz.panels_data import tools_data
            from viz.dev_panel import _work_of
            pid = (qs.get("project") or [""])[0]
            work = None
            if pid:
                src = next((s for s in project_sources() if s["project_id"] == pid), None)
                if src:
                    work = _work_of(src)
            return self._json(tools_data(work, pid))
        if u.path == "/api/agents":
            from viz.agent_status import build_agents
            pid = (qs.get("project") or [""])[0]
            work_q = (qs.get("work") or [""])[0]
            work = None
            if pid:
                src = next((s for s in project_sources() if s["project_id"] == pid), None)
                if src and src.get("board_path"):
                    work = Path(src["board_path"]).parent
            elif work_q:
                p = Path(work_q)
                work = p if p.is_absolute() else PROJECT / p
            if work is None:
                return self._json({"error": "缺少 project 或 work 参数，或找不到该项目的目录"})
            return self._json(build_agents(work))
        if u.path == "/api/prompts":
            from urllib.parse import unquote
            run = unquote(qs.get("run", [""])[0])
            role = qs.get("role", [""])[0]
            seq = qs.get("seq", [""])[0]
            return self._json(prompts_api(run, role, seq))
        if u.path.startswith("/static/"):
            rel = u.path[len("/static/"):]
            f = LEGACY / rel
            if f.is_file():
                ctype = "application/javascript; charset=utf-8" if f.suffix == ".js" else (
                    "text/css; charset=utf-8" if f.suffix == ".css" else "application/octet-stream")
                return self._send(f.read_bytes(), ctype)
            self.send_response(404); self.end_headers(); return
        if u.path == "/tree/projects":
            from viz.adapter import list_projects
            return self._json(list_projects(project_sources()))
        if u.path.startswith("/projects/") and u.path.endswith("/tree"):
            from viz.adapter import build_project
            from urllib.parse import unquote
            pid = unquote(u.path[len("/projects/"):-len("/tree")]).strip("/")
            src = next((s for s in project_sources() if s["project_id"] == pid), None)
            if not src:
                self.send_response(404); self.end_headers(); return
            return self._json(build_project(src))
        if u.path == "/api/runs":
            return self._json(list_runs())
        if u.path == "/api/live":
            return self._json(load_live())
        if u.path == "/api/assetgraph":
            return self._json(load_assetgraph((qs.get("work") or [""])[0]))
        if u.path == "/api/chat":
            return self._json(load_chat((qs.get("work") or [""])[0]))
        if u.path == "/api/board":
            work = (qs.get("work") or [""])[0]
            channel = (qs.get("channel") or [""])[0]
            if work and channel == "share":
                return self._json(read_jsonl(Path(work) / "shared.jsonl"))
            if work:
                return self._json(read_jsonl(_board_path(Path(work))))
            task = (qs.get("task") or [""])[0]
            return self._json(read_jsonl(BOARDS / (task + ".jsonl")))
        if u.path == "/api/graph":
            return self._json(load_graph((qs.get("work") or [""])[0]))
        if u.path == "/api/trace":
            return self._json(load_lanes((qs.get("work") or [""])[0]))
        if u.path == "/explorations":
            import html as _html
            base = PROJECT / "bench" / "vulnhub10"
            items = []
            if base.exists():
                for d in sorted(base.iterdir()):
                    if (d / "exploration.html").is_file():
                        items.append(d.name)
            body = "<!doctype html><meta charset=utf-8><title>Exploration Graphs</title>"
            body += "<body style='background:#0b1020;color:#e6edf7;font:16px system-ui;padding:24px'>"
            body += "<h1>Capricorn · Exploration Graphs</h1><ul>"
            for name in items:
                body += "<li><a style='color:#4cc9f0' href='/exploration/%s' target='_blank'>%s</a></li>" % (_html.escape(name), _html.escape(name))
            body += "</ul></body>"
            return self._send(body.encode("utf-8"), "text/html; charset=utf-8")
        if u.path.startswith("/exploration/"):
            from urllib.parse import unquote
            name = unquote(u.path[len("/exploration/"):]).strip("/")
            f = PROJECT / "bench" / "vulnhub10" / name / "exploration.html"
            if f.is_file():
                return self._send(f.read_bytes(), "text/html; charset=utf-8")
        if u.path == "/assetgraph":
            return self._send((HERE / "capricorn-assets.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/tombs":
            return self._send((HERE / "capricorn-tombs.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/assets":
            import html as _html
            base = PROJECT / "bench" / "vulnhub10"
            items = []
            if base.exists():
                for d in sorted(base.iterdir()):
                    if (d / "assets.html").is_file():
                        items.append(d.name)
            body = "<!doctype html><meta charset=utf-8><title>Collector Assets</title>"
            body += "<body style='background:#0b1020;color:#e6edf7;font:16px system-ui;padding:24px'>"
            body += "<h1>Capricorn · Collector Asset Graphs</h1><ul>"
            for name in items:
                body += "<li><a style='color:#4cc9f0' href='/asset/%s' target='_blank'>%s</a></li>" % (_html.escape(name), _html.escape(name))
            body += "</ul></body>"
            return self._send(body.encode("utf-8"), "text/html; charset=utf-8")
        if u.path.startswith("/asset/"):
            from urllib.parse import unquote
            name = unquote(u.path[len("/asset/"):]).strip("/")
            f = PROJECT / "bench" / "vulnhub10" / name / "assets.html"
            if f.is_file():
                return self._send(f.read_bytes(), "text/html; charset=utf-8")
        if u.path == "/sessions":
            import html as _html
            base = PROJECT / "bench" / "vulnhub10"
            items = []
            if base.exists():
                for d in sorted(base.iterdir()):
                    f = d / "sessions.html"
                    if f.is_file():
                        items.append((d.name, f))
            body = "<!doctype html><meta charset=utf-8><title>Capricorn Sessions</title>"
            body += "<body style='background:#0b1020;color:#e6edf7;font:16px system-ui;padding:24px'>"
            body += "<h1>Capricorn · Agent Sessions</h1><ul>"
            for name, f in items:
                body += "<li><a style='color:#4cc9f0' href='/session/%s' target='_blank'>%s</a></li>" % (_html.escape(name), _html.escape(name))
            body += "</ul></body>"
            return self._send(body.encode("utf-8"), "text/html; charset=utf-8")
        if u.path.startswith("/session/"):
            from urllib.parse import unquote
            name = unquote(u.path[len("/session/"):]).strip("/")
            f = PROJECT / "bench" / "vulnhub10" / name / "sessions.html"
            if f.is_file():
                return self._send(f.read_bytes(), "text/html; charset=utf-8")
        if u.path == "/timelines":
            import html as _html
            base = PROJECT / "bench" / "vulnhub10"
            items = []
            if base.exists():
                for d in sorted(base.iterdir()):
                    f = d / "timeline.html"
                    if f.is_file():
                        items.append((d.name, f))
            body = "<!doctype html><meta charset=utf-8><title>Capricorn Timelines</title>"
            body += "<body style='background:#0b1020;color:#e6edf7;font:16px system-ui;padding:24px'>"
            body += "<h1>Capricorn · 单机时间线</h1><ul>"
            for name, f in items:
                body += "<li><a style='color:#4cc9f0' href='/timeline/%s' target='_blank'>%s</a></li>" % (_html.escape(name), _html.escape(name))
            body += "</ul></body>"
            return self._send(body.encode("utf-8"), "text/html; charset=utf-8")
        if u.path.startswith("/timeline/"):
            from urllib.parse import unquote
            name = unquote(u.path[len("/timeline/"):]).strip("/")
            if name.startswith("vh-"):
                name = name[3:]
            f = PROJECT / "bench" / "vulnhub10" / name / "timeline.html"
            if f.is_file():
                return self._send(f.read_bytes(), "text/html; charset=utf-8")
        self.send_response(404)
        self.end_headers()


def prompts_api(run: str, role: str = "", seq: str = "") -> dict:
    """列出 / 读取某轮跑分的提示词快照。"""
    import json as _json
    from pathlib import Path as _P

    if not run:
        return {"error": "缺少 run 参数"}
    pdir = _P(run) / "prompts"
    if not pdir.exists():
        return {"error": "没有快照：%s" % pdir, "items": []}
    items = []
    for f in sorted(pdir.glob("*.json")):
        try:
            rec = _json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if role and rec.get("role") != role:
            continue
        if seq and str(rec.get("seq")) != str(seq):
            continue
        items.append(rec)
    return {"run": run, "count": len(items), "items": items}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--workdir", action="append", default=[],
                    help="单轮目录（含 board/tasks/traces），可重复：多轮对比")
    ap.add_argument("--runs-root", action="append", default=[],
                    help="扫描该目录下所有含 tasks/board 的子目录（项目目录列表）")
    a = ap.parse_args()
    global WORKDIR, WORKDIRS, RUNS_ROOTS
    WORKDIRS = [Path(x).resolve() for x in a.workdir]
    RUNS_ROOTS = [Path(x).resolve() for x in a.runs_root]
    WORKDIR = WORKDIRS[0] if WORKDIRS else None
    srv = ThreadingHTTPServer((a.bind, a.port), Handler)
    print("调试台: http://%s:%d/" % (a.bind, a.port))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
