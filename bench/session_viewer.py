#!/usr/bin/env python3
"""Build a static, self-contained session viewer for one AgentLab run.

Usage:
  python -m bench.session_viewer bench/vulnhub10/<run> --out <run>/sessions.html
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
from typing import Any


def role_label(role: str) -> str:
    if role == "collector":
        return "Collector"
    m = re.fullmatch(r"op(\d+)", role)
    if m:
        return "Operator " + m.group(1)
    return role


def parse_trace(path: pathlib.Path) -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    start_task = ""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        if e.get("kind") == "run_start":
            start_task = e.get("task") or ""
        events.append(e)
    stem = path.stem
    parts = stem.split("-")
    role = parts[3] if len(parts) >= 5 else stem
    stamp = ""
    if len(parts) >= 5:
        raw = parts[2]
        if len(raw) == 6 and raw.isdigit():
            stamp = raw[0:2] + ":" + raw[2:4] + ":" + raw[4:6]
    label = role_label(role) + (" · " + stamp if stamp else "")
    return {"id": stem, "role": role, "label": label, "start": parts[1] + parts[2] if len(parts) >= 5 else "", "task": start_task, "events": events}


def load_history(run: pathlib.Path) -> list[dict[str, Any]]:
    p = run / "history.json"
    if not p.exists():
        return []
    try:
        hist = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return []
    out = []
    for h in hist:
        if h.get("role") == "planner":
            out.append({"kind": "plan", "step": h.get("step"), "plan": h.get("plan") or {}})
        elif h.get("role") == "operator":
            out.append({"kind": "operator_history", "step": h.get("step"), "answer": h.get("result") or ""})
    return out


def build_data(run: pathlib.Path) -> dict[str, Any]:
    trace_dir = run / "traces"
    agents = []
    if trace_dir.exists():
        for f in sorted(trace_dir.glob("*.jsonl")):
            agents.append(parse_trace(f))
    agents.sort(key=lambda a: (a.get("role") != "collector", a.get("start", "")))
    planner = load_history(run)
    board = []
    bp = run / "board.jsonl"
    if bp.exists():
        for line in bp.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                board.append(json.loads(line))
            except Exception:
                pass
    metrics = {}
    mp = run / "metrics.json"
    if mp.exists():
        try:
            metrics = json.loads(mp.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            metrics = {}
    flag = ""
    for f in board:
        if f.get("kind") == "flag":
            flag = str(f.get("content") or "")[:200]
    return {
        "run": run.name,
        "metrics": metrics,
        "flag": flag,
        "agents": agents,
        "planner": planner,
        "board_count": len(board),
    }


HTML = r"""<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>Session viewer</title>
<style>
:root{--bg:#0b1020;--panel:#121a2e;--panel2:#17213a;--line:#253351;--text:#e7edf7;--muted:#8fa2c5;--accent:#6ee7f9;--warn:#fbbf24;--bad:#fb7185;--good:#86efac}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 ui-sans-serif,system-ui,"Segoe UI",sans-serif}
header{padding:14px 20px;border-bottom:1px solid var(--line);display:flex;gap:18px;align-items:center;flex-wrap:wrap}
h1{font-size:16px;margin:0;letter-spacing:.5px}.pill{border:1px solid var(--line);padding:3px 9px;border-radius:999px;color:var(--muted);font-size:12px}
main{display:grid;grid-template-columns:280px minmax(0,1fr);height:calc(100vh - 62px)}
aside{border-right:1px solid var(--line);overflow:auto;padding:12px;background:#0e1527}
.agent{display:block;width:100%;text-align:left;border:1px solid transparent;background:transparent;color:var(--text);padding:10px;border-radius:10px;cursor:pointer;margin-bottom:6px}
.agent:hover{background:var(--panel2)}.agent.active{background:var(--panel2);border-color:#2f4a78}
.agent b{display:block;font-size:13px}.agent small{color:var(--muted)}
section{overflow:auto;padding:18px 22px}
.toolbar{display:flex;gap:10px;align-items:center;margin-bottom:14px}
input{background:var(--panel);border:1px solid var(--line);color:var(--text);padding:8px 10px;border-radius:8px;width:280px}
.card{background:var(--panel);border:1px solid var(--line);border-left:4px solid #2f4a78;border-radius:10px;padding:12px 14px;margin:0 0 12px}
.card.model{border-left-color:var(--accent)}.card.tool{border-left-color:var(--good)}.card.run_end{border-left-color:var(--warn)}.card.deadline{border-left-color:var(--bad)}
.head{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:6px}.kind{font-size:11px;letter-spacing:.8px;text-transform:uppercase;color:var(--muted)}
.step{font-size:11px;color:var(--accent);border:1px solid #21405a;padding:1px 7px;border-radius:999px}
.name{font-weight:650}.muted{color:var(--muted)}pre{white-space:pre-wrap;word-break:break-word;margin:8px 0 0;background:#0a0f1e;border:1px solid #1c2946;border-radius:8px;padding:10px;max-height:360px;overflow:auto;font:12px/1.45 ui-monospace,Consolas,monospace}
details{margin-top:8px}summary{cursor:pointer;color:var(--muted)}.empty{color:var(--muted);padding:30px}
a{color:var(--accent)}
</style>
</head>
<body>
<header>
  <h1>Agent Session Viewer</h1>
  <span class="pill" id="run"></span>
  <span class="pill" id="stat"></span>
  <span class="pill" id="board"></span>
</header>
<main>
  <aside id="agents"></aside>
  <section>
    <div class="toolbar"><input id="q" placeholder="搜索 thought / tool / observation"><span class="muted" id="count"></span></div>
    <div id="events"></div>
  </section>
</main>
<script>
const DATA = __DATA__;
let current = "all";
function text(s){return (s===null||s===undefined)?"":String(s);}
function el(tag, cls, txt){const e=document.createElement(tag);if(cls)e.className=cls;if(txt!==undefined)e.textContent=txt;return e;}
function renderAgents(){
  const root=document.getElementById("agents");root.innerHTML="";
  const all=el("button","agent"+(current==="all"?" active":""));all.innerHTML="<b>全部事件</b><small>"+(DATA.board_count||0)+" facts</small>";all.onclick=()=>{current="all";renderAll();};root.appendChild(all);
  DATA.agents.forEach((a,i)=>{
    const b=el("button","agent"+(current===a.id?" active":""));
    b.innerHTML="<b>"+a.label+"</b><small>"+a.events.length+" events</small>";
    b.onclick=()=>{current=a.id;renderAll();};root.appendChild(b);
  });
  if(DATA.planner.length){
    const b=el("button","agent"+(current==="planner"?" active":""));
    b.innerHTML="<b>Planner</b><small>"+DATA.planner.length+" plans</small>";
    b.onclick=()=>{current="planner";renderAll();};root.appendChild(b);
  }
}
function usage(u){
  if(!u)return "";
  const p=u.prompt||0,c=u.completion||0,ca=u.cached||0;
  return "prompt "+(p.toLocaleString())+" · completion "+(c.toLocaleString())+" · cached "+(ca.toLocaleString());
}
function addCard(root, kind, title, body, step, extra){
  const c=el("div","card "+kind);
  const h=el("div","head");h.appendChild(el("span","kind",kind));if(step!==undefined&&step!==null)h.appendChild(el("span","step","step "+step));h.appendChild(el("span","name",title));if(extra)h.appendChild(el("span","muted",extra));c.appendChild(h);
  const p=el("pre");p.textContent=body;c.appendChild(p);root.appendChild(c);
}
function renderEvents(events){
  const root=document.getElementById("events");root.innerHTML="";
  if(!events.length){root.appendChild(el("div","empty","没有事件"));return;}
  events.forEach(e=>{
    const k=e.kind;
    if(k==="run_start"){addCard(root,"run_start","Run start",text(e.task),null,text(e.model));}
    else if(k==="model"){const body=text(e.thought)||"(no thought)";const extra=usage(e.usage);addCard(root,"model","思考",body,e.step,extra);if(e.reasoning){const d=el("details");d.appendChild(el("summary","","reasoning"));const p=el("pre");p.textContent=text(e.reasoning);d.appendChild(p);root.lastChild.appendChild(d);}}
    else if(k==="tool"){const body="args: "+JSON.stringify(e.args||{},null,2)+"\n\nobservation:\n"+text(e.observation);addCard(root,"tool",text(e.name)||"tool",body,e.step,(e.seconds!==undefined?e.seconds+"s":""));}
    else if(k==="run_end"){addCard(root,"run_end","Run end",text(e.answer)||"(no final answer)",null,"steps "+(e.steps||"")+" · finished="+(e.finished));}
    else if(k==="deadline"){addCard(root,"deadline","Deadline",text(e.elapsed)+"s",e.step);}
    else {addCard(root,"model",k,JSON.stringify(e,null,2),e.step);}
  });
}
function matches(e,q){if(!q)return true;return JSON.stringify(e).toLowerCase().includes(q);}
function renderAll(){
  renderAgents();
  const root=document.getElementById("events");root.innerHTML="";
  const q=document.getElementById("q").value.trim().toLowerCase();
  let total=0;
  if(current==="all"){
    DATA.agents.forEach(a=>a.events.forEach(e=>{if(matches(e,q)){total++;renderEventOne(root,e,a.label);}}));
  } else if(current==="planner"){
    DATA.planner.forEach(p=>{total++;addCard(root,"model","Plan step "+text(p.step),JSON.stringify(p.plan,null,2),p.step);});
  } else {
    const a=DATA.agents.find(x=>x.id===current);
    if(a)a.events.forEach(e=>{if(matches(e,q)){total++;renderEventOne(root,e,a.label);}});
  }
  // renderEventOne appends via helper below
  document.getElementById("count").textContent=total+" shown";
}
function renderEventOne(root,e,label){
  // reuse addCard by constructing directly
  const k=e.kind;
  if(k==="run_start"){addCard(root,"run_start",label+" · run start",text(e.task),null,text(e.model));}
  else if(k==="model"){addCard(root,"model",label+" · 思考",text(e.thought)||"(no thought)",e.step,usage(e.usage));if(e.reasoning){const d=el("details");d.appendChild(el("summary","","reasoning"));const p=el("pre");p.textContent=text(e.reasoning);d.appendChild(p);root.lastChild.appendChild(d);}}
  else if(k==="tool"){addCard(root,"tool",label+" · "+text(e.name), "args: "+JSON.stringify(e.args||{},null,2)+"\n\nobservation:\n"+text(e.observation),e.step,(e.seconds!==undefined?e.seconds+"s":""));}
  else if(k==="run_end"){addCard(root,"run_end",label+" · run end",text(e.answer)||"(no final answer)",null,"steps "+(e.steps||"")+" · finished="+(e.finished));}
  else if(k==="deadline"){addCard(root,"deadline",label+" · deadline",text(e.elapsed)+"s",e.step);}
  else {addCard(root,"model",label+" · "+k,JSON.stringify(e,null,2),e.step);}
}
function init(){
  document.getElementById("run").textContent=DATA.run;
  document.getElementById("board").textContent=(DATA.board_count||0)+" board facts";
  const m=DATA.metrics||{};
  const r=m.result||{};
  document.getElementById("stat").textContent = r.solved ? "SOLVED" : (m.wall_s ? "wall "+m.wall_s+"s" : "running");
  document.getElementById("q").addEventListener("input",renderAll);
  renderAll();
}
init();
</script>
</body>
</html>
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    run = pathlib.Path(args.run)
    data = build_data(run)
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = HTML.replace("__DATA__", payload)
    out = pathlib.Path(args.out) if args.out else run / "sessions.html"
    out.write_text(html, encoding="utf-8")
    print(str(out))


if __name__ == "__main__":
    main()
