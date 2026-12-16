"""把一台机器的 traces/history/board/metrics 生成单文件时间线 HTML。"""
from __future__ import annotations
import json, pathlib, re, sys
from datetime import datetime

ROLE_LABEL = {"collector": "Collector", "planner": "Planner", "operator": "Operator", "check": "Check"}


def load_jsonl(p):
    out = []
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out


def redact(s):
    s = str(s or "")
    s = re.sub(r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----", "[PRIVATE KEY REDACTED]", s, flags=re.S)
    return s


def trace_role(name):
    if "collector" in name:
        return "collector"
    if "op" in name:
        return "operator"
    m = re.search(r"-(t\d+)-", name)
    if m:
        return "worker-" + m.group(1)
    return "worker"


def build(workdir: pathlib.Path):
    metrics = {}
    try:
        metrics = json.loads((workdir / "metrics.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    history = []
    try:
        history = json.loads((workdir / "history.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    facts = load_jsonl(workdir / "board.jsonl")
    files = sorted((workdir / "traces").glob("*.jsonl")) if (workdir / "traces").exists() else []
    events = []
    cursor = 0.0
    trace_meta = {}
    for f in files:
        role = trace_role(f.name)
        rows = load_jsonl(f)
        dur = max([float(r.get("ts") or 0) for r in rows] + [0.0])
        base = cursor
        trace_meta[role] = (base, dur)
        cursor += dur + 1.0
        for r in rows:
            ts = base + float(r.get("ts") or 0)
            kind = r.get("kind") or ""
            ev = {"t": round(ts, 2), "role": role, "kind": kind, "step": r.get("step"), "file": f.name}
            if kind == "run_start":
                ev["title"] = "任务开始"
                ev["detail"] = r.get("task") or ""
            elif kind == "model":
                ev["title"] = "模型思考"
                ev["detail"] = (r.get("thought") or "") + (("\n" + r.get("reasoning")) if r.get("reasoning") else "")
                ev["usage"] = r.get("usage") or {}
            elif kind == "tool":
                ev["title"] = "工具：" + str(r.get("name"))
                ev["detail"] = json.dumps(r.get("args") or {}, ensure_ascii=False) + "\n\n" + str(r.get("observation") or "")
                ev["risk"] = r.get("risk")
                ev["seconds"] = r.get("seconds")
            elif kind == "finish":
                ev["title"] = "执行者收尾"
                ev["detail"] = str(r.get("answer") or "") + "\n" + str(r.get("observation") or "")
            else:
                ev["title"] = kind
                ev["detail"] = json.dumps(r, ensure_ascii=False)[:2000]
            events.append(ev)
    # planner/operator/check cards from history
    extra = []
    plan_t = (trace_meta.get("operator") or (cursor, 0))[0] - 0.2
    for h in history:
        role = h.get("role")
        if role == "planner":
            plan = h.get("plan") or {}
            extra.append({"t": plan_t, "role": "planner", "kind": "plan", "title": "Planner 选方向",
                          "detail": "假设：" + str(plan.get("hypothesis")) + "\n\n任务：" + str(plan.get("task")) + "\n\n验证：" + str(plan.get("verification"))})
        elif role == "operator" and h.get("result"):
            extra.append({"t": plan_t + 0.5, "role": "operator", "kind": "result", "title": "Operator 结果",
                          "detail": str(h.get("result"))[:5000]})
    if metrics.get("result", {}).get("solved"):
        extra.append({"t": cursor + 0.2, "role": "check", "kind": "solved", "title": "Check：解出",
                      "detail": "flag：" + str(metrics["result"].get("flag"))})
    events = sorted(events + extra, key=lambda e: e["t"])
    summary = {
        "machine": metrics.get("machine") or workdir.name,
        "target": metrics.get("target"),
        "architecture": metrics.get("architecture") or "unknown",
        "status": "SOLVED" if metrics.get("result", {}).get("solved") else "NOT SOLVED",
        "flag": metrics.get("result", {}).get("flag") or "",
        "wall_s": metrics.get("wall_s"),
        "llm": metrics.get("llm") or {},
        "cost": metrics.get("cost_estimate_usd"),
    }
    return {"summary": summary, "events": events, "facts": facts, "history": history}


HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Capricorn Timeline</title>
<style>
:root{--bg:#0b1020;--panel:#111a2e;--line:#22304a;--fg:#e6edf7;--muted:#8fa3bf;--cyan:#4cc9f0;--green:#3ddc97;--violet:#b388ff;--amber:#ffb703;--rose:#ff6b8a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 ui-sans-serif,system-ui,"Segoe UI",Arial}
header{padding:22px 26px;border-bottom:1px solid var(--line);background:linear-gradient(180deg,#0f1830,#0b1020)}
h1{margin:0 0 6px;font-size:20px}h1 span{color:var(--cyan)}.sub{color:var(--muted);font-size:12px}
.cards{display:flex;gap:10px;flex-wrap:wrap;margin-top:14px}.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 12px;min-width:120px}
.card b{display:block;font-size:11px;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:.06em}.card .v{font-size:18px;margin-top:2px}
.solved{color:var(--green)}.notsolved{color:var(--rose)}
.toolbar{position:sticky;top:0;z-index:5;display:flex;gap:8px;flex-wrap:wrap;align-items:center;padding:10px 26px;background:rgba(11,16,32,.95);border-bottom:1px solid var(--line)}
.toolbar button{background:var(--panel);color:var(--fg);border:1px solid var(--line);border-radius:999px;padding:6px 12px;cursor:pointer;font-size:12px}
.toolbar button.on{border-color:var(--cyan);color:var(--cyan)}.toolbar input{background:var(--panel);border:1px solid var(--line);color:var(--fg);border-radius:8px;padding:7px 10px;min-width:220px}
.wrap{display:grid;grid-template-columns:minmax(0,1fr) 360px;gap:18px;padding:18px 26px 60px}@media(max-width:1000px){.wrap{grid-template-columns:1fr}}
.timeline{position:relative;padding-left:18px}.timeline:before{content:"";position:absolute;left:7px;top:0;bottom:0;width:2px;background:var(--line)}
.ev{position:relative;display:grid;grid-template-columns:86px minmax(0,1fr);gap:10px;margin:0 0 12px}
.ev .time{color:var(--muted);font:12px ui-monospace,Consolas,monospace;text-align:right;padding-top:10px}
.ev .dot{position:absolute;left:-15px;top:14px;width:10px;height:10px;border-radius:50%;background:var(--cyan);border:2px solid var(--bg)}
.ev.role-collector .dot{background:var(--cyan)}.ev.role-planner .dot{background:var(--violet)}.ev.role-operator .dot{background:var(--green)}.ev.role-check .dot{background:var(--amber)}.ev.role-worker-t001 .dot,.ev.role-worker-t002 .dot{background:#7aa2f7}
.cardx{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 12px;min-width:0}
.cardx .meta{display:flex;gap:8px;align-items:center;flex-wrap:wrap;font-size:12px;color:var(--muted)}
.chip{display:inline-block;border:1px solid var(--line);border-radius:999px;padding:2px 8px;font-size:11px;color:var(--muted)}
.chip.role{color:var(--fg)}.chip.tool{border-color:#2b6f8a;color:#8edcff}.chip.model{border-color:#6b5b95;color:#d3c4ff}
.title{font-weight:650;margin:5px 0}.detail{white-space:pre-wrap;word-break:break-word;color:#cbd6e6;font-size:13px;max-height:280px;overflow:auto}
details summary{cursor:pointer;color:var(--cyan);font-size:12px;margin-top:6px}
.facts{position:sticky;top:58px;align-self:start;max-height:calc(100vh - 80px);overflow:auto}
.facts h2{font-size:14px;margin:0 0 8px;color:var(--muted)}.fact{border:1px solid var(--line);border-radius:8px;padding:8px;margin-bottom:8px;background:#0e1628}
.fact .id{font:11px ui-monospace,Consolas,monospace;color:var(--cyan)}.fact .kind{font-size:10px;color:var(--muted);margin-left:6px}.fact .c{font-size:12px;color:#cbd6e6;white-space:pre-wrap;word-break:break-word;max-height:160px;overflow:auto}
.footer{color:var(--muted);font-size:12px;padding:0 26px 30px}
</style></head><body>
<header><h1>Capricorn · <span id="mname"></span> 单机时间线</h1><div class="sub" id="msub"></div>
<div class="cards" id="cards"></div></header>
<div class="toolbar">
<span style="color:var(--muted);font-size:12px">过滤</span>
<button data-f="all" class="on">全部</button><button data-f="collector">Collector</button><button data-f="planner">Planner</button><button data-f="operator">Operator</button><button data-f="check">Check</button>
<button data-f="tool">只看工具</button><button data-f="model">只看模型</button>
<input id="q" placeholder="搜索命令 / 观察 / 事实">
</div>
<div class="wrap"><div class="timeline" id="timeline"></div><aside class="facts"><h2>黑板事实</h2><div id="facts"></div></aside></div>
<div class="footer">数据来源：traces/*.jsonl + history.json + board.jsonl + metrics.json</div>
<script id="data" type="application/json">__DATA__</script>
<script>
var DATA=JSON.parse(document.getElementById('data').textContent);
var filter='all', q='';
var _qp=new URLSearchParams(location.search);var _role=_qp.get('role')||_qp.get('f');if(_role){filter=_role;document.querySelectorAll('.toolbar button').forEach(function(x){x.classList.toggle('on',x.getAttribute('data-f')===_role);});}
function esc(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
function roleLabel(r){if(r==='collector')return 'Collector';if(r==='planner')return 'Planner';if(r==='operator')return 'Operator';if(r==='check')return 'Check';return r;}
function fmt(t){return t==null?'-':('+'+Number(t).toFixed(1)+'s');}
function match(e){if(filter==='tool'&&e.kind!=='tool')return false;if(filter==='model'&&e.kind!=='model')return false;if(filter!=='all'&&filter!=='tool'&&filter!=='model'&&e.role!==filter)return false;if(q){var s=(e.title+' '+(e.detail||'')).toLowerCase();if(s.indexOf(q.toLowerCase())<0)return false;}return true;}
function render(){
 var s=DATA.summary;
 document.getElementById('mname').textContent=s.machine||'';
 document.getElementById('msub').textContent=(s.target||'')+' · '+(s.architecture||'');
 var cards=[['状态',s.status,s.status==='SOLVED'?'solved':'notsolved'],['flag',s.flag||'-',''],['用时',s.wall_s==null?'-':s.wall_s+'s',''],['prompt',(s.llm.prompt_tokens||0).toLocaleString(),''],['completion',(s.llm.completion_tokens||0).toLocaleString(),''],['成本','$'+(s.cost==null?'-':Number(s.cost).toFixed(4)),'']];
 document.getElementById('cards').innerHTML=cards.map(function(c){return '<div class="card"><b>'+esc(c[0])+'</b><div class="v '+c[2]+'">'+esc(c[1])+'</div></div>';}).join('');
 var evs=DATA.events.filter(match);
 document.getElementById('timeline').innerHTML=evs.map(function(e){
  var cls='ev role-'+e.role;var chip=e.kind==='tool'?'tool':(e.kind==='model'?'model':'');
  var d=e.detail||'';var short=d.length>500?d.slice(0,500)+'\\n...':d;
  return '<div class="'+cls+'"><div class="dot"></div><div class="time">'+fmt(e.t)+'</div><div class="cardx"><div class="meta"><span class="chip role">'+esc(roleLabel(e.role))+'</span>'+(e.step!=null?'<span class="chip">step '+e.step+'</span>':'')+'<span class="chip '+chip+'">'+esc(e.kind)+'</span>'+(e.risk?'<span class="chip">'+esc(e.risk)+'</span>':'')+'</div><div class="title">'+esc(e.title)+'</div><div class="detail">'+esc(short)+'</div>'+(d.length>500?'<details><summary>展开完整内容</summary><div class="detail">'+esc(d)+'</div></details>':'')+'</div></div>';
 }).join('') || '<div style="color:var(--muted)">没有匹配事件</div>';
 document.getElementById('facts').innerHTML=(DATA.facts||[]).slice(-80).reverse().map(function(f){return '<div class="fact"><span class="id">'+esc(f.id)+'</span><span class="kind">'+esc(f.kind)+'</span><div class="c">'+esc(f.content||'')+'</div></div>';}).join('') || '<div style="color:var(--muted)">无事实</div>';
}
document.querySelectorAll('.toolbar button').forEach(function(b){b.onclick=function(){filter=b.getAttribute('data-f');document.querySelectorAll('.toolbar button').forEach(function(x){x.classList.toggle('on',x===b);});render();};});
document.getElementById('q').oninput=function(e){q=e.target.value;render();};
render();
</script></body></html>"""


def main(argv=None):
    argv = argv or sys.argv[1:]
    w = pathlib.Path(argv[0]) if argv else pathlib.Path("bench/vulnhub10/nyx-new")
    out = pathlib.Path(argv[1]) if len(argv) > 1 else w / "timeline.html"
    data = build(w)
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = HTML.replace("__DATA__", blob)
    out.write_text(html, encoding="utf-8")
    print(out)
    print("events", len(data["events"]), "facts", len(data["facts"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
