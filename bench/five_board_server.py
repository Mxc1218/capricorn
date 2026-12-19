#!/usr/bin/env python3
import argparse, json, pathlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = None
SESSIONS = ["nyx", "jetty", "moonraker", "insanity", "db9"]
HTML = "<!doctype html>\n<html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><title>5 个会话 · 干净通信黑板</title>\n<style>\n:root{--bg:#0e1117;--panel:#151b26;--line:#263145;--fg:#e6edf7;--muted:#8fa0b8;--a:#4cc9f0;--b:#f72585;--c:#fbbf24;--green:#4ade80}\n*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:12px/1.55 ui-monospace,Consolas,monospace}\nheader{padding:10px 16px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:12px;flex-wrap:wrap}\nh1{margin:0;font-size:15px;font-weight:600}.tag{font-size:11px;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:1px 9px}\n#status{color:var(--green);font-size:11px}header .right{margin-left:auto;display:flex;gap:10px;align-items:center}\n.grid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px;padding:8px;height:calc(100vh - 48px)}\n.col{min-width:0;display:flex;flex-direction:column;border:1px solid var(--line);border-radius:8px;background:var(--panel);overflow:hidden}\n.colhead{padding:8px 10px;border-bottom:1px solid var(--line);display:flex;gap:6px;align-items:center;flex:none}\n.colhead b{font-size:13px}.colhead .ip{color:var(--muted);font-size:11px}.count{margin-left:auto;color:var(--muted);font-size:11px}\n.msgs{flex:1;overflow:auto;padding:6px 8px}\n.msg{margin:8px 0;padding:7px 8px;border:1px solid var(--line);border-radius:6px;background:#101622}\n.msg .from{font-weight:700;margin-bottom:3px}.msg.a .from{color:var(--a)}.msg.b .from{color:var(--b)}.msg.c .from{color:var(--c)}\n.msg .content{white-space:pre-wrap;word-break:break-word}.msg .meta{color:var(--muted);font-size:10px;margin-top:4px}\n.empty{color:var(--muted);padding:18px 8px;text-align:center}.intro{color:var(--muted);font-size:11px;padding:0 16px 2px}\n@media(max-width:1100px){.grid{grid-template-columns:repeat(5,300px);overflow-x:auto}}\n</style></head><body>\n<header><h1>5 个会话 · 干净通信黑板</h1><span class=\"tag\">只显示 Agent 主动写出的 message</span><div class=\"right\"><span id=\"count\" class=\"tag\">0 条</span><span id=\"status\">连接中…</span></div></header>\n<div class=\"intro\">命令、stdout/stderr 和文件都是每个 Agent 的私有记录；这里只合并显示 5 个会话各自主动写给对方的 message。页面每 2 秒刷新一次，不展示事实图。</div>\n<div class=\"grid\" id=\"grid\"></div>\n<script>\nconst SESSIONS=[['nyx','Nyx','10.10.10.5'],['jetty','Jetty','10.10.10.6'],['moonraker','Moonraker','10.10.10.11'],['insanity','Insanity','10.10.10.8'],['db9','DB9','10.10.10.9']];\nconst grid=document.getElementById('grid'), count=document.getElementById('count'), status=document.getElementById('status');\nfunction esc(s){return String(s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}\nfunction render(data){let total=0;grid.innerHTML=SESSIONS.map(([key,label,ip])=>{const ms=data[key]||[];total+=ms.length;return '<div class=\"col\" data-session=\"'+key+'\"><div class=\"colhead\"><b>'+label+'</b><span class=\"ip\">'+ip+'</span><span class=\"count\">'+ms.length+'</span></div><div class=\"msgs\">'+(ms.length?ms.map(m=>{const a=m.produced_by==='A'?'a':(m.produced_by==='B'?'b':(m.produced_by==='C'?'c':'b'));return '<div class=\"msg '+a+'\"><div class=\"from\">Agent '+esc(m.produced_by)+'</div><div class=\"content\">'+esc(m.content)+'</div><div class=\"meta\">'+esc(m.id)+' · '+new Date((m.ts||0)*1000).toLocaleTimeString()+'</div></div>';}).join(''):'<div class=\"empty\">等待 Agent 写消息…</div>')+'</div></div>';}).join('');count.textContent=total+' 条';}\nasync function load(){try{const entries=await Promise.all(SESSIONS.map(([k])=>fetch('/api/messages?session='+encodeURIComponent(k),{cache:'no-store'}).then(r=>r.json())));const data={};SESSIONS.forEach(([k],i)=>data[k]=entries[i]);render(data);status.textContent='在线 · 2s';}catch(e){status.textContent='连接失败';}}\nload();setInterval(load,2000);\n</script></body></html>"

def read_messages(session):
    if session not in SESSIONS:
        return []
    out = []
    p = pathlib.Path(ROOT) / session / "messages.jsonl"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try: out.append(json.loads(line))
            except Exception: pass
    return out

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, data, ctype):
        self.send_response(200); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        if self.path.startswith("/api/messages"):
            from urllib.parse import urlparse, parse_qs
            q = parse_qs(urlparse(self.path).query)
            self.send(json.dumps(read_messages((q.get("session") or [""])[0]), ensure_ascii=False).encode(), "application/json; charset=utf-8"); return
        self.send(HTML.encode(), "text/html; charset=utf-8")

def main():
    global ROOT
    ap = argparse.ArgumentParser(); ap.add_argument("--root", required=True); ap.add_argument("--port", type=int, default=8780)
    a = ap.parse_args(); ROOT = a.root
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    print("http://127.0.0.1:%d/" % a.port)
    srv.serve_forever()

if __name__ == "__main__":
    main()
