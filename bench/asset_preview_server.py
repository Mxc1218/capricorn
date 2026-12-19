#!/usr/bin/env python3
import argparse, json, pathlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WORK = None
HTML = "<!doctype html>\n<html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><title>资产图 · 3 Agent 预览</title>\n<style>\n:root{--bg:#0c1118;--panel:#121a26;--panel2:#172233;--line:#26364c;--fg:#e8eef8;--muted:#8ea0b8;--a:#4cc9f0;--b:#f472b6;--c:#fbbf24;--green:#4ade80}\n*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:13px/1.55 ui-sans-serif,system-ui,-apple-system,\"Segoe UI\",sans-serif}\nheader{padding:10px 16px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:12px;flex-wrap:wrap}\nh1{margin:0;font-size:16px;font-weight:650}.tag{font-size:11px;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:2px 9px}\nheader .right{margin-left:auto;display:flex;gap:9px;align-items:center}.dot{width:8px;height:8px;border-radius:50%;display:inline-block;background:var(--green);margin-right:5px}\n.wrap{display:grid;grid-template-columns:42% 58%;height:calc(100vh - 48px);gap:0}\n.pane{overflow:auto;padding:10px 12px}.pane+.pane{border-left:1px solid var(--line)}\n.sec{margin:0 0 8px;color:var(--muted);font-size:11px;letter-spacing:.06em;text-transform:uppercase}.panehead{display:flex;gap:8px;align-items:center;margin-bottom:8px}\n.msg{margin:9px 0;padding:9px 10px;border:1px solid var(--line);border-radius:8px;background:var(--panel)}.msg .from{font-weight:700;margin-bottom:4px}\n.msg.a{border-left:3px solid var(--a)}.msg.b{border-left:3px solid var(--b)}.msg.c{border-left:3px solid var(--c)}\n.msg.a .from{color:var(--a)}.msg.b .from{color:var(--b)}.msg.c .from{color:var(--c)}.msg .content{white-space:pre-wrap;word-break:break-word}\n.meta{color:var(--muted);font-size:11px;margin-top:5px}.empty{color:var(--muted);padding:25px;text-align:center;border:1px dashed var(--line);border-radius:8px}\n.tree{margin:0}.node{margin:3px 0 3px 10px;padding-left:10px;border-left:1px solid var(--line)}.node.root{margin-left:0;padding-left:0;border-left:0}\n.nodehead{padding:5px 8px;border:1px solid var(--line);border-radius:6px;background:var(--panel);margin:3px 0;display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}\n.nodehead b{font-size:13px}.nodehead .type{font-size:10px;color:var(--a);border:1px solid #21445a;border-radius:4px;padding:0 5px}.nodehead .id{font-size:10px;color:var(--muted)}\n.desc{color:var(--muted);font-size:11px;margin:2px 0 4px}.props{display:flex;gap:4px;flex-wrap:wrap;margin-bottom:4px}.prop{font-size:11px;background:var(--panel2);border:1px solid var(--line);border-radius:4px;padding:1px 5px;color:#cfe0f5}\n.rel{display:flex;gap:6px;align-items:baseline;padding:5px 7px;border-bottom:1px dashed var(--line);font-size:12px}.rel .pred{color:var(--b);font-weight:600}.rel .target{color:var(--c)}.rel .note{color:var(--muted);font-size:11px}\n.count{color:var(--muted);font-size:11px}#status{color:var(--green);font-size:11px}\n@media(max-width:900px){.wrap{grid-template-columns:1fr;height:auto}.pane+.pane{border-left:0;border-top:1px solid var(--line)}}\n</style></head><body>\n<header><h1>资产图 · 3 Agent 预览</h1><span class=\"tag\">自由通信 + 强制资产提交</span><div class=\"right\"><span class=\"tag\" id=\"target\">-</span><span class=\"tag\" id=\"stats\">-</span><span id=\"status\"><span class=\"dot\"></span>在线 · 2s</span></div></header>\n<div class=\"wrap\">\n  <div class=\"pane\"><div class=\"panehead\"><div class=\"sec\">通信黑板</div><span class=\"count\" id=\"mcount\">0</span></div><div id=\"messages\"></div></div>\n  <div class=\"pane\"><div class=\"panehead\"><div class=\"sec\">资产树</div><span class=\"count\" id=\"ecount\">0</span></div><div id=\"tree\"></div><div class=\"panehead\" style=\"margin-top:18px\"><div class=\"sec\">跨资产关系</div><span class=\"count\" id=\"rcount\">0</span></div><div id=\"relations\"></div></div>\n</div>\n<script>\nconst A=['a','b','c'];const esc=s=>String(s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));\nlet graph=null;\nfunction messages(ms){const el=document.getElementById('messages');document.getElementById('mcount').textContent=ms.length+' 条';el.innerHTML=ms.length?ms.map(m=>{const k=m.produced_by==='A'?'a':(m.produced_by==='B'?'b':'c');return '<div class=\"msg '+k+'\"><div class=\"from\">Agent '+esc(m.produced_by)+'</div><div class=\"content\">'+esc(m.content)+'</div><div class=\"meta\">'+esc(m.id)+' · '+new Date((m.ts||0)*1000).toLocaleTimeString()+'</div></div>';}).join(''):'<div class=\"empty\">等待 Agent 写消息…</div>';}\nfunction node(n){\n let h='<div class=\"node '+(n.children&&n.children.length?'':'')+'\"><div class=\"nodehead\"><b>'+esc(n.name)+'</b><span class=\"type\">'+esc(n.type)+'</span><span class=\"id\">'+esc(n.id)+'</span></div>'; if(n.properties&&Object.keys(n.properties).length) h+='<div class=\"props\">'+Object.entries(n.properties).map(([k,v])=>'<span class=\"prop\">'+esc(k)+': '+esc(v)+'</span>').join('')+'</div>'; for(const c of (n.children||[])) h+=node(c); return h+'</div>';\n}\n// avoid template literal/backtick in this generated HTML\nfunction renderTree(tree,entities){document.getElementById('ecount').textContent=entities.length+' 个实体';document.getElementById('tree').innerHTML=tree&&tree.length?tree.map(node).join(''):'<div class=\"empty\">等待 asset_commit…</div>';}\nfunction renderRelations(rels,entities){const name=id=>{const e=entities.find(x=>x.id===id);return e?e.name:id};document.getElementById('rcount').textContent=rels.length+' 条';document.getElementById('relations').innerHTML=rels.length?rels.map(r=>'<div class=\"rel\"><span>'+esc(name(r.source))+'</span><span class=\"pred\">'+esc(r.predicate)+'</span><span class=\"target\">'+esc(name(r.target))+'</span><span class=\"note\">'+esc(r.description||'')+'</span></div>').join(''):'<div class=\"empty\">暂无关系</div>';}\nfunction render(data){graph=data;const ms=data.messages||[];const g=data.graph||{};messages(ms);renderTree(g.tree||[],g.entities||[]);renderRelations(g.relations||[],g.entities||[]);document.getElementById('target').textContent=(data.target||'')+' · '+((data.goal||''));const claims=(g.claims||[]).length;document.getElementById('stats').textContent=claims+' claims';}\nasync function load(){try{const r=await fetch('/api/preview',{cache:'no-store'});render(await r.json());}catch(e){document.getElementById('status').textContent='连接失败';}}\nload();setInterval(load,2000);\n</script></body></html>"

def read_jsonl(p):
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try: out.append(json.loads(line))
            except Exception: pass
    return out

def tree(g):
    parent_preds = {"runs_on", "contains", "part_of", "hosted_on", "listens_on", "mounted_on"}
    ents = {e["id"]: e for e in g.get("entities", [])}
    children = {eid: [] for eid in ents}; has_parent = set()
    for r in g.get("relations", []):
        if r.get("predicate") in parent_preds:
            children.setdefault(r["source"], []); children[r["target"]].append(r["source"]); has_parent.add(r["source"])
    def node(eid, seen):
        if eid in seen: return None
        e = ents.get(eid, {}); seen = seen | {eid}
        return {"id": eid, "name": e.get("name", eid), "type": e.get("type", ""),
                "properties": e.get("properties", {}),
                "children": [x for c in children.get(eid, []) if (x := node(c, seen))]}
    return [x for r in ents if r not in has_parent if (x := node(r, set()))]

def build(root):
    gpath = pathlib.Path(root) / "asset_graph.json"
    g = json.loads(gpath.read_text(encoding="utf-8")) if gpath.exists() else {}
    m = read_jsonl(pathlib.Path(root) / "messages.jsonl")
    rpath = pathlib.Path(root) / "asset_run_result.json"
    meta = json.loads(rpath.read_text(encoding="utf-8")) if rpath.exists() else {}
    g["tree"] = tree(g)
    return {"messages": m, "graph": g, "target": meta.get("target", ""), "goal": meta.get("goal", "")}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, data, ctype):
        self.send_response(200); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        if self.path.startswith("/api/preview"):
            self.send(json.dumps(build(WORK), ensure_ascii=False).encode(), "application/json; charset=utf-8"); return
        self.send(HTML.encode(), "text/html; charset=utf-8")

def main():
    global WORK
    ap = argparse.ArgumentParser(); ap.add_argument("--work", required=True); ap.add_argument("--port", type=int, default=8790)
    a = ap.parse_args(); WORK = a.work
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    print("http://127.0.0.1:%d/" % a.port); srv.serve_forever()

if __name__ == "__main__":
    main()
