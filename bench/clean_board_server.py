#!/usr/bin/env python3
import argparse, json, pathlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WORK = None
HTML = "<!doctype html>\n<html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><title>干净通信黑板</title>\n<style>\n:root{--bg:#0e1117;--panel:#151b26;--line:#263145;--fg:#e6edf7;--muted:#8fa0b8;--a:#4cc9f0;--b:#f72585;--green:#4ade80}\n*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.6 ui-monospace,Consolas,monospace}\nheader{padding:16px 22px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:14px;flex-wrap:wrap}\nh1{margin:0;font-size:16px;font-weight:600}.tag{font-size:12px;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:2px 10px}\n.wrap{max-width:1000px;margin:0 auto;padding:18px}.intro{color:var(--muted);font-size:12px;margin-bottom:18px}\n.msg{display:flex;gap:12px;margin:14px 0}.who{width:100px;flex:none;font-weight:700;text-align:right;padding-top:8px}\n.a .who{color:var(--a)}.b .who{color:var(--b)}.bubble{flex:1;background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 13px;white-space:pre-wrap;word-break:break-word}\n.meta{color:var(--muted);font-size:11px;margin-top:5px}.empty{color:var(--muted);padding:30px;text-align:center;border:1px dashed var(--line);border-radius:10px}\n#status{color:var(--green);font-size:12px}header .right{margin-left:auto;display:flex;gap:10px;align-items:center}\n</style></head><body>\n<header><h1>干净通信黑板</h1><span class=\"tag\">只有 Agent 主动写出的消息</span><div class=\"right\"><span id=\"count\" class=\"tag\">0 条</span><span id=\"status\">连接中…</span></div></header>\n<div class=\"wrap\"><div class=\"intro\">命令、stdout/stderr 和文件都是 Agent 私有记录，不在此处显示；对方也看不到这些内容。这里只显示 Agent A / B 自己决定写进黑板的消息。页面每 1 秒刷新一次，不展示事实图。</div><div id=\"messages\"><div class=\"empty\">等待 Agent 写消息…</div></div></div>\n<script>\nconst box=document.getElementById('messages'), count=document.getElementById('count'), status=document.getElementById('status');\nfunction esc(s){return String(s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}\nasync function load(){try{const r=await fetch('/api/messages',{cache:'no-store'});const ms=await r.json();count.textContent=ms.length+' 条';status.textContent='在线 · 1s';\n if(!ms.length){box.innerHTML='<div class=\"empty\">等待 Agent 写消息…</div>';return;}\n box.innerHTML=ms.map(m=>{const a=m.produced_by==='A';return '<div class=\"msg '+(a?'a':'b')+'\"><div class=\"who\">Agent '+esc(m.produced_by)+'</div><div class=\"bubble\">'+esc(m.content)+'<div class=\"meta\">'+esc(m.id)+' · '+new Date((m.ts||0)*1000).toLocaleTimeString()+'</div></div></div>';}).join('');\n}catch(e){status.textContent='连接失败';}}\nload();setInterval(load,1000);\n</script></body></html>"

def read_messages():
    out = []
    p = pathlib.Path(WORK) / "messages.jsonl"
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
            self.send(json.dumps(read_messages(), ensure_ascii=False).encode(), "application/json; charset=utf-8"); return
        self.send(HTML.encode(), "text/html; charset=utf-8")

def main():
    global WORK
    ap = argparse.ArgumentParser(); ap.add_argument("--work", required=True); ap.add_argument("--port", type=int, default=8780)
    a = ap.parse_args(); WORK = a.work
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    print("http://127.0.0.1:%d/" % a.port)
    srv.serve_forever()

if __name__ == "__main__":
    main()
