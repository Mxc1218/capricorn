"""只读分析连续故障窗口，禁止把恢复后数据倒灌到事发窗口。"""
from datetime import datetime
from pathlib import Path
from html import escape
import argparse
import json
import tempfile
import sqlite3

from causal import Diagram
from environment import Replay
from memory import Journal
from retrieval import Library
from office import initial,Office
from report import write_report

ROOT=Path(__file__).resolve().parent


def process(path,graph,out,budget=70):
    out.mkdir(exist_ok=False,parents=True)
    g=Diagram(graph)
    history=[]
    with tempfile.TemporaryDirectory() as temp:
        db=sqlite3.connect(str(Path(temp)/"group.db"))
        try:
            db.execute("CREATE TABLE chunks (win TEXT, line TEXT)")
            with Path(path).open(encoding="utf-8-sig") as data,db:
                for line in data:
                    if not line.strip():
                        continue
                    item=json.loads(line)
                    window=item["window"]
                    if not isinstance(window,str) or not window:
                        raise ValueError("每行必须带 window 字符串")
                    db.execute("INSERT INTO chunks VALUES (?,?)",(window,line))
            db.execute("CREATE INDEX ix ON chunks(win)")
            for idx,(win,) in enumerate(db.execute("SELECT DISTINCT win FROM chunks ORDER BY win"),1):
                part=Path(temp)/"window.jsonl"
                with part.open("w",encoding="utf8") as f:
                    for line, in db.execute("SELECT line FROM chunks WHERE win=? ORDER BY rowid",(win,)):
                        f.write(line.strip()+"\n")
                folder=out/str(idx)
                folder.mkdir()
                journal=Journal(":memory:")
                try:
                    env=Replay(journal.db,part,set(g.nodes))
                    s=initial(dict(workers=4,context=1600,batch=3,samples=4,threshold=.9,
                              budget=budget,rounds=32,model="",timeout=90),{"window":win})
                    s.update(mode="日志窗口 "+win)
                    Office(g,env,s,journal,Library(journal.db)).run()
                    write_report(folder,s,g)
                finally:
                    journal.close()
                readings=g.baseline(s["rows"])[g.goal]
                pos=sum(r["value"] for r in readings)
                symptom="异常" if pos>=2 and pos>len(readings)/2 else (
                    "未见异常" if len(readings)-pos>=2 and pos<len(readings)/2 else "未知")
                history.append(dict(id=idx,window=win,symptom=symptom,result=s["result"],
                      candidate=g.title(s["rank"][0]["roots"]) if s["rank"] else "未知"))
        finally:
            db.close()
    if not history:
        raise ValueError("没有记录")
    html=['<!doctype html><html lang="zh"><meta charset="utf-8"><title>时间窗口</title>',
          '<style>body{font:16px/1.8 "Microsoft YaHei",sans-serif;color:#153b43;max-width:840px;margin:5% auto;padding:1em;background:#f5f5ef}article{background:white;border-left:4px solid #168075;padding:20px;margin:16px auto}a{color:#125959}</style>',
          '<h1>症状随时间如何变化</h1><p>每个窗口独立估计。点击时段查看当时的依据，后续恢复不代表原始根因已证实。</p>']
    for stage in history:
        html.append(f'<article><a href="{stage["id"]}/report.html">{escape(stage["window"])}</a>　{stage["symptom"]} · {stage["result"]}<br>窗口内第一候选　{escape(stage["candidate"])}</article>')
    (out/"report.html").write_text("".join(html)+"</html>",encoding="utf8")
    (out/"timeline.json").write_text(json.dumps(history,ensure_ascii=False,indent=2),encoding="utf8")
    return history


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--log",default=ROOT/"data"/"windows.jsonl")
    p.add_argument("--graph",default=ROOT/"data"/"server.json")
    p.add_argument("--budget",type=int,default=70)
    args=p.parse_args()
    out=ROOT/"runs"/datetime.now().strftime("windows-%Y%m%d-%H%M%S-%f")
    for row in process(args.log,json.loads(Path(args.graph).read_text(encoding="utf-8-sig")),out,args.budget):
        print(row["window"],row["symptom"],row["candidate"],row["result"])
    print(out/"report.html")
