#!/usr/bin/env python3
"""Render assets.json as a standalone interactive asset graph."""
from __future__ import annotations

import argparse
import json
import pathlib
from collections import defaultdict

COLORS = {
    "Host": "#7c9cff", "Service": "#3ddc97", "Endpoint": "#5cc8ff",
    "Identity": "#ffb454", "Secret": "#ff5d8f", "Artifact": "#c78cff",
    "Evidence": "#9aa7bd",
}
ORDER = ["Host", "Service", "Endpoint", "Identity", "Secret", "Artifact", "Evidence", "Goal", "Intent", "Hypothesis", "Action", "Observation", "NegativeResult", "OpenQuestion", "Finding"]
COLORS.update({"Goal":"#e879f9","Intent":"#f59e0b","Hypothesis":"#a78bfa","Action":"#38bdf8","Observation":"#94a3b8","NegativeResult":"#fb7185","OpenQuestion":"#facc15","Finding":"#f472b6"})


def build_layout(assets: dict) -> dict:
    groups = defaultdict(list)
    for n in assets.get("nodes", []):
        groups[n.get("type", "Host")].append(n)
    types = [t for t in ORDER if t in groups] + [t for t in groups if t not in ORDER]
    nodes = []
    max_rows = 1
    for ci, typ in enumerate(types):
        arr = groups.get(typ, [])
        max_rows = max(max_rows, len(arr))
        for ri, n in enumerate(arr):
            n = dict(n)
            n["x"] = 110 + ci * 235
            n["y"] = 130 + ri * 108
            nodes.append(n)
    return {
        "assets": assets,
        "nodes": nodes,
        "width": max(1200, 110 + max(1, len(types)) * 235),
        "height": max(650, 180 + max_rows * 108),
        "order": types,
        "colors": COLORS,
    }


HTML = r"""<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>__TITLE__</title>
<style>
:root{--bg:#0b1020;--panel:#121a2e;--line:#253351;--text:#e7edf7;--muted:#8fa2c5;--accent:#6ee7f9}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 ui-sans-serif,system-ui,"Segoe UI",sans-serif}
header{padding:14px 22px;border-bottom:1px solid var(--line);display:flex;gap:16px;align-items:center;flex-wrap:wrap}
h1{font-size:18px;margin:0}.pill{border:1px solid var(--line);padding:3px 9px;border-radius:999px;color:var(--muted);font-size:12px}
main{display:grid;grid-template-columns:minmax(0,1fr) 360px;height:calc(100vh - 62px)}
.graph{overflow:auto;padding:12px;background:radial-gradient(circle at 30% 20%,#111b35,#0b1020 60%)}
svg{min-width:1900px}
aside{border-left:1px solid var(--line);overflow:auto;padding:16px;background:#0e1527}
input{background:var(--panel);border:1px solid var(--line);color:var(--text);padding:8px 10px;border-radius:8px;width:100%}
.node{cursor:pointer}.node:hover rect{stroke:#fff}.node.sel rect{stroke:#fff;stroke-width:3}
.edge{fill:none;stroke:#47618f;stroke-width:1.4;opacity:.65}.edge.sel{stroke:#fff;opacity:1}
.edge-label{font-size:10px;fill:#9db0d4;pointer-events:none}
.elabel-bg{fill:#0b1020;opacity:.9}
text{font-family:ui-sans-serif,system-ui,"Segoe UI",sans-serif}.nlabel{font-size:12px;fill:#eef4ff}.ntype{font-size:9px;fill:#9db0d4}
h2{font-size:14px;margin:18px 0 8px}.muted{color:var(--muted)}pre{white-space:pre-wrap;word-break:break-word;background:#0a0f1e;border:1px solid #1c2946;border-radius:8px;padding:10px;font:12px/1.45 ui-monospace,Consolas,monospace}
.q{border-left:3px solid #ffb454;padding:6px 8px;margin:6px 0;background:#151c2e;border-radius:4px}.neg{border-left-color:#ff5d8f}
.legend{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0 14px}.lg{font-size:11px;color:var(--muted)}.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:4px}
a{color:var(--accent)}
</style>
</head>
<body>
<header>
  <h1>__TITLE__</h1>
  <span class="pill" id="run"></span><span class="pill" id="stats"></span><span class="pill" id="target"></span>
  <span class="pill"><a href="/assets">全部资产图</a></span>
</header>
<main>
  <div class="graph">
    <div class="legend" id="legend"></div>
    <svg id="svg" viewBox="0 0 1900 700"></svg>
  </div>
  <aside>
    <input id="q" placeholder="搜索 label / id / attribute">
    <h2>节点详情</h2>
    <div id="detail" class="muted">点击一个节点</div>
    <h2>Open questions</h2><div id="qs"></div>
    <h2>Negative results</h2><div id="negs"></div>
  </aside>
</main>
<script>
const D = __DATA__;
const svg = document.getElementById("svg");
const NS = "http://www.w3.org/2000/svg";
let selected = null;
function el(t,a={}){const x=document.createElementNS(NS,t);for(const k in a)x.setAttribute(k,a[k]);return x;}
function center(n){return {x:n.x+95,y:n.y+30};}
function render(q){
  q=(q||"").toLowerCase();
  svg.innerHTML=""; svg.setAttribute("viewBox","0 0 "+D.width+" "+D.height);
  const defs=el("defs"); const m=el("marker",{id:"arrow",viewBox:"0 0 10 10",refX:"9",refY:"5",markerWidth:"7",markerHeight:"7",orient:"auto-start-reverse"});
  m.appendChild(el("path",{d:"M0,0 L10,5 L0,10 z",fill:"#6c84ad"})); defs.appendChild(m); svg.appendChild(defs);
  const byId={}; D.nodes.forEach(n=>byId[n.id]=n);
  const edges=el("g");
  D.assets.edges.forEach(e=>{
    const a=byId[e.source],b=byId[e.target]; if(!a||!b)return;
    const ca=center(a), cb=center(b); const dx=Math.max(40,Math.abs(cb.x-ca.x)*0.45);
    const d="M"+ca.x+","+ca.y+" C"+(ca.x+dx)+","+ca.y+" "+(cb.x-dx)+","+cb.y+" "+cb.x+","+cb.y;
    const p=el("path",{class:"edge",d:d,"marker-end":"url(#arrow)"}); edges.appendChild(p);
    const mx=(ca.x+cb.x)/2, my=(ca.y+cb.y)/2-8;
    const tw=Math.max(36,e.type.length*6+12);
    const bg=el("rect",{class:"elabel-bg",x:mx-tw/2,y:my-10,width:tw,height:15,rx:3});edges.appendChild(bg);
    const tx=el("text",{class:"edge-label",x:mx,y:my,"text-anchor":"middle"});tx.textContent=e.type;edges.appendChild(tx);
  });
  svg.appendChild(edges);
  D.nodes.forEach(n=>{
    const hay=(n.id+" "+(n.label||"")+" "+JSON.stringify(n.attributes||{})).toLowerCase();
    if(q && hay.indexOf(q)<0) return;
    const g=el("g",{class:"node"+(selected===n.id?" sel":""),transform:"translate("+n.x+","+n.y+")"});
    const col=D.colors[n.type]||"#7c9cff";
    g.appendChild(el("rect",{width:190,height:62,rx:9,fill:"rgba(7,11,25,.92)",stroke:col,"stroke-width":1.8}));
    const t=el("text",{class:"ntype",x:12,y:17,fill:col});t.textContent=n.type;g.appendChild(t);
    const l=el("text",{class:"nlabel",x:12,y:38});l.textContent=(n.label||n.id).slice(0,26);g.appendChild(l);
    const s=el("text",{class:"ntype",x:12,y:54});s.textContent=(n.status||"")+" · "+Math.round((n.confidence||0)*100)+"%";g.appendChild(s);
    g.addEventListener("click",()=>{selected=n.id;render(q);show(n);});
    svg.appendChild(g);
  });
}
function show(n){
  const d=document.getElementById("detail");
  d.innerHTML="";
  const title=document.createElement("div");title.innerHTML="<b>"+esc(n.label||n.id)+"</b>";d.appendChild(title);
  const meta=document.createElement("div");meta.className="muted";meta.textContent=n.type+" · "+n.status+" · confidence "+n.confidence;d.appendChild(meta);
  const pre=document.createElement("pre");pre.textContent=JSON.stringify(n.attributes||{},null,2);d.appendChild(pre);
  if(n.evidence && n.evidence.length){const h=document.createElement("div");h.className="muted";h.textContent="evidence: "+n.evidence.join(", ");d.appendChild(h);}
}
function esc(s){return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");}
function renderLists(){
  const qs=document.getElementById("qs");qs.innerHTML="";
  (D.assets.open_questions||[]).forEach(q=>{const x=document.createElement("div");x.className="q";x.textContent=q.question;qs.appendChild(x);});
  if(!qs.children.length)qs.textContent="(none)";
  const ns=document.getElementById("negs");ns.innerHTML="";
  (D.assets.negative_results||[]).forEach(q=>{const x=document.createElement("div");x.className="q neg";x.textContent=q.direction+": "+q.reason;ns.appendChild(x);});
  if(!ns.children.length)ns.textContent="(none)";
}
function init(){
  document.getElementById("run").textContent=D.assets.run_id||"";
  document.getElementById("target").textContent="target "+(D.assets.target||"");
  document.getElementById("stats").textContent=(D.assets.stats&&D.assets.stats.nodes||0)+" nodes · "+(D.assets.stats&&D.assets.stats.edges||0)+" edges";
  const lg=document.getElementById("legend");lg.innerHTML="";
  D.order.forEach(t=>{const x=document.createElement("span");x.className="lg";const d=document.createElement("span");d.className="dot";d.style.background=D.colors[t];x.appendChild(d);x.appendChild(document.createTextNode(t));lg.appendChild(x);});
  document.getElementById("q").addEventListener("input",e=>render(e.target.value));
  renderLists(); render("");
  if(D.nodes.length){selected=D.nodes[0].id;render("");show(D.nodes[0]);}
}
init();
</script>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("assets")
    ap.add_argument("--out", default="")
    ap.add_argument("--title", default="Collector · Structured Assets")
    a = ap.parse_args()
    assets_path = pathlib.Path(a.assets)
    assets = json.loads(assets_path.read_text(encoding="utf-8"))
    data = build_layout(assets)
    html = HTML.replace("__TITLE__", a.title).replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    out = pathlib.Path(a.out) if a.out else assets_path.with_name("assets.html")
    out.write_text(html, encoding="utf-8")
    print(str(out))


if __name__ == "__main__":
    main()
