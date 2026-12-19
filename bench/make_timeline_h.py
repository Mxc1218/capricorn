"""横向时间轴：每个 agent 一条泳道，从左到右按时间排布。"""
from __future__ import annotations
import json, pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bench.make_timeline import build, redact

HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Capricorn Horizontal Timeline</title>
<style>
:root{--bg:#0b1020;--panel:#111a2e;--line:#22304a;--fg:#e6edf7;--muted:#8fa3bf;--cyan:#4cc9f0;--green:#3ddc97;--violet:#b388ff;--amber:#ffb703;--rose:#ff6b8a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 ui-sans-serif,system-ui,"Segoe UI",Arial}
header{padding:20px 24px;border-bottom:1px solid var(--line);background:linear-gradient(180deg,#0f1830,#0b1020)}
h1{margin:0 0 4px;font-size:19px}h1 span{color:var(--cyan)}.sub{color:var(--muted);font-size:12px}
.cards{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}.card{background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:8px 10px;min-width:105px}
.card b{display:block;font-size:10px;color:var(--muted);text-transform:uppercase;letter-spacing:.06em}.card .v{font-size:16px;margin-top:1px}
.solved{color:var(--green)}.notsolved{color:var(--rose)}
.toolbar{position:sticky;top:0;z-index:9;display:flex;gap:7px;flex-wrap:wrap;align-items:center;padding:9px 24px;background:rgba(11,16,32,.96);border-bottom:1px solid var(--line)}
.toolbar button{background:var(--panel);color:var(--fg);border:1px solid var(--line);border-radius:999px;padding:5px 11px;cursor:pointer;font-size:12px}
.toolbar button.on{border-color:var(--cyan);color:var(--cyan)}.toolbar input{background:var(--panel);border:1px solid var(--line);color:var(--fg);border-radius:8px;padding:6px 9px;min-width:220px}
.layout{display:grid;grid-template-columns:minmax(0,1fr) 390px;gap:12px;padding:12px 18px 40px}@media(max-width:1100px){.layout{grid-template-columns:1fr}.detail{position:static!important;max-height:none!important}}
.scroll{overflow:auto;border:1px solid var(--line);border-radius:10px;background:#0e1628}
.axis{margin-left:132px;height:26px;position:relative;border-bottom:1px solid var(--line);min-width:1200px}
.tick{position:absolute;top:4px;color:var(--muted);font:11px ui-monospace,Consolas,monospace;transform:translateX(-50%);white-space:nowrap}
.tick:before{content:"";position:absolute;left:50%;top:15px;height:8px;border-left:1px solid var(--line)}
.lane{display:grid;grid-template-columns:132px minmax(0,1fr);border-bottom:1px solid var(--line);min-width:1332px}
.lane:last-child{border-bottom:0}
.lane-label{position:sticky;left:0;z-index:4;background:#0b1427;border-right:1px solid var(--line);padding:10px 10px;font-size:12px}
.lane-label b{display:block;font-size:12px}.lane-label span{color:var(--muted);font-size:11px}
.track{position:relative;min-height:74px;background:linear-gradient(90deg,rgba(76,201,240,.03),transparent)}
.block{position:absolute;height:56px;border:1px solid var(--line);border-radius:8px;background:#16233c;padding:6px 7px;overflow:hidden;cursor:pointer;box-shadow:0 2px 6px rgba(0,0,0,.25)}
.block:hover{border-color:var(--cyan)}.block .bt{font-size:11px;color:var(--muted);font-family:ui-monospace,Consolas,monospace}.block .bn{font-size:12px;font-weight:650;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:1px}.block .bd{font-size:11px;color:#aebed6;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:1px}
.block.role-collector{border-left:3px solid var(--cyan)}.block.role-planner{border-left:3px solid var(--violet)}.block.role-operator{border-left:3px solid var(--green)}.block.role-check{border-left:3px solid var(--amber)}.block.role-worker{border-left:3px solid #7aa2f7}
.detail{position:sticky;top:54px;align-self:start;max-height:calc(100vh - 70px);overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 13px}
.detail h2{font-size:13px;margin:0 0 8px;color:var(--cyan)}.detail .empty{color:var(--muted);font-size:12px}
.ev{border:1px solid var(--line);border-radius:8px;padding:8px;margin:0 0 8px;background:#0e1628}
.ev .meta{font-size:10px;color:var(--muted);font-family:ui-monospace,Consolas,monospace}.ev .t{font-size:12px;font-weight:650;margin:3px 0}.ev pre{white-space:pre-wrap;word-break:break-word;color:#cbd6e6;font:11px/1.45 ui-monospace,Consolas,monospace;max-height:260px;overflow:auto;margin:4px 0 0}
.facts{padding:0 24px 30px;color:var(--muted);font-size:12px}.facts summary{cursor:pointer}.fact{border:1px solid var(--line);border-radius:8px;padding:6px 8px;margin:6px 0;background:#0e1628;color:#cbd6e6;white-space:pre-wrap;word-break:break-word;max-height:120px;overflow:auto}
</style></head><body>
<header><h1>Capricorn · <span id="mname"></span> · 横向时间轴</h1><div class="sub" id="msub"></div><div class="cards" id="cards"></div></header>
<div class="toolbar"><span style="color:var(--muted);font-size:12px">泳道</span>
<button data-f="all" class="on">全部</button><button data-f="collector">Collector</button><button data-f="planner">Planner</button><button data-f="operator">Operator</button><button data-f="check">Check</button>
<input id="q" placeholder="搜索 agent / 命令 / 观察">
</div>
<div class="layout"><div class="scroll"><div class="axis" id="axis"></div><div id="lanes"></div></div>
<aside class="detail"><h2>Agent 内部</h2><div id="detail" class="empty">点一个时间块，查看这一步的思考、工具参数和观察。</div></aside></div>
<div class="facts"><details><summary>黑板事实 <span id="fc"></span></summary><div id="facts"></div></details></div>
<script id="data" type="application/json">__DATA__</script>
<script>
var DATA=JSON.parse(document.getElementById('data').textContent);
var filter='all',q='';
var TRACK=2200;
function esc(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
function label(r){return r==='collector'?'Collector':r==='planner'?'Planner':r==='operator'?'Operator':r==='check'?'Check':r;}
function fmt(t){return Number(t).toFixed(1)+'s';}
function group(){
 var m={};
 DATA.events.forEach(function(e){
  var key=e.role+'|'+(e.step!=null?('s'+e.step):('t'+e.t));
  if(!m[key])m[key]={role:e.role,step:e.step,start:e.t,end:e.t,events:[]};
  m[key].start=Math.min(m[key].start,e.t);m[key].end=Math.max(m[key].end,e.t);m[key].events.push(e);
 });
 var arr=Object.keys(m).map(function(k){return m[k];});
 arr.forEach(function(g){
  var evs=g.events;
  var model=evs.find(function(e){return e.kind==='model';});
  var tool=evs.find(function(e){return e.kind==='tool';});
  g.title=model?(model.detail||'').slice(0,80):(tool?tool.title:(evs[0].title||''));
  g.sub=tool?(tool.title||''):(evs[0].title||'');
 });
 return arr;
}
var BLOCKS=group();
function visible(g){if(filter!=='all'&&g.role!==filter)return false;if(q){var s=(g.title+' '+g.sub+' '+g.events.map(function(e){return e.detail||'';}).join(' ')).toLowerCase();if(s.indexOf(q.toLowerCase())<0)return false;}return true;}
function render(){
 var s=DATA.summary;document.getElementById('mname').textContent=s.machine||'';document.getElementById('msub').textContent=(s.target||'')+' · '+(s.architecture||'');
 var cards=[['状态',s.status,s.status==='SOLVED'?'solved':'notsolved'],['flag',s.flag||'-',''],['用时',s.wall_s==null?'-':s.wall_s+'s',''],['prompt',(s.llm.prompt_tokens||0).toLocaleString(),''],['completion',(s.llm.completion_tokens||0).toLocaleString(),''],['成本','$'+(s.cost==null?'-':Number(s.cost).toFixed(4)),'']];
 document.getElementById('cards').innerHTML=cards.map(function(c){return '<div class="card"><b>'+esc(c[0])+'</b><div class="v '+c[2]+'">'+esc(c[1])+'</div></div>';}).join('');
 var maxT=Math.max.apply(null,BLOCKS.map(function(g){return g.end;}).concat([1]))||1;
 var ticks=5;var axis='';for(var i=0;i<=ticks;i++){var t=maxT*i/ticks;axis+='<span class="tick" style="left:'+(i/ticks*100)+'%">'+fmt(t)+'</span>';}
 document.getElementById('axis').style.width=TRACK+'px';document.getElementById('axis').innerHTML=axis;
 var roles=['collector','planner','operator','check'];
 BLOCKS.forEach(function(g){if(roles.indexOf(g.role)<0&&g.role.indexOf('worker')===0)roles.push(g.role);});
 var html='';
 roles.forEach(function(role){
   var gs=BLOCKS.filter(function(g){return g.role===role&&visible(g);});
   if(filter!=='all'&&role!==filter&&gs.length===0)return;
   var rows=[];gs.sort(function(a,b){return a.start-b.start;});
   gs.forEach(function(g){
     var row=0;while(rows[row]&&g.start<rows[row]+60)row++;rows[row]=g.end;
     g._row=row;
   });
   var maxRow=Math.max.apply(null,gs.map(function(g){return g._row;}).concat([0]));
   var h=Math.max(76,(maxRow+1)*64+12);
   var track='';
   gs.forEach(function(g){
     var left=g.start/maxT*TRACK;var width=Math.max(150,(g.end-g.start)/maxT*TRACK+150);
     var top=8+g._row*64;
     track+='<div class="block role-'+esc(g.role)+'" data-k="'+esc(g.role+'|'+(g.step!=null?g.step:'x'+g.start))+'" style="left:'+left+'px;top:'+top+'px;width:'+width+'px"><div class="bt">+'+fmt(g.start)+'</div><div class="bn">'+esc(g.title||'-')+'</div><div class="bd">'+esc(g.sub||'')+'</div></div>';
   });
   html+='<div class="lane"><div class="lane-label"><b>'+esc(label(role))+'</b><span>'+gs.length+' 段</span></div><div class="track" style="height:'+h+'px;width:'+TRACK+'px">'+track+'</div></div>';
 });
 document.getElementById('lanes').innerHTML=html;
 document.getElementById('fc').textContent='('+DATA.facts.length+')';
 document.getElementById('facts').innerHTML=DATA.facts.slice(-80).reverse().map(function(f){return '<div class="fact"><b>'+esc(f.id)+'</b> <span style="color:var(--muted)">'+esc(f.kind)+'</span><br>'+esc(f.content||'')+'</div>';}).join('');
}
document.addEventListener('click',function(ev){
 var el=ev.target.closest('.block');if(!el)return;
 var key=el.getAttribute('data-k');
 var g=BLOCKS.find(function(x){return (x.role+'|'+(x.step!=null?x.step:'x'+x.start))===key;});
 if(!g)return;
 var h='<div class="meta">'+esc(label(g.role))+' · step '+(g.step==null?'-':g.step)+' · +'+fmt(g.start)+'</div>';
 g.events.forEach(function(e){
   h+='<div class="ev"><div class="meta">'+esc(e.kind)+' step '+(e.step==null?'-':e.step)+'</div><div class="t">'+esc(e.title||'')+'</div><pre>'+esc(e.detail||'')+'</pre></div>';
 });
 document.getElementById('detail').innerHTML=h;
});
document.querySelectorAll('.toolbar button').forEach(function(b){b.onclick=function(){filter=b.getAttribute('data-f');document.querySelectorAll('.toolbar button').forEach(function(x){x.classList.toggle('on',x===b);});render();};});
document.getElementById('q').oninput=function(e){q=e.target.value;render();};
render();
</script></body></html>"""


def main(argv=None):
    argv=argv or sys.argv[1:]
    w=pathlib.Path(argv[0]) if argv else pathlib.Path("bench/vulnhub10/nyx-new")
    out=pathlib.Path(argv[1]) if len(argv)>1 else w/"timeline.html"
    data=build(w)
    for e in data["events"]:
        e["detail"]=redact(e.get("detail",""))
    blob=json.dumps(data,ensure_ascii=False).replace("</","<\\/")
    out.write_text(HTML.replace("__DATA__",blob),encoding="utf-8")
    print(out)
    print("blocks",len(data["events"]),"facts",len(data["facts"]))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
