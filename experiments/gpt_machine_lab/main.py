"""MachineLab 1.0 入口。默认只用合成数据。"""
import argparse
import hashlib
from datetime import datetime
import json
from pathlib import Path
import re

from causal import Diagram
from environment import Local, Replay, Sim, fingerprint
from memory import Journal
from office import Office,initial
from report import write_report
from retrieval import Library
from scenarios import LIVE

HOME=Path(__file__).resolve().parent


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def inputs(args):
    if args.live:
        return LIVE,Local(),{"live":True}
    path=Path(args.graph) if args.graph else HOME/"data"/(args.case+".json")
    g=load(path)
    files={"graph":fingerprint(path)}
    if args.log:
        files["log"]=fingerprint(args.log)
        return g,None,files
    if args.graph and not args.scenario:
        raise ValueError("自定义因果图需要 --log 或 --scenario")
    truth=Path(args.scenario) if args.scenario else path.with_suffix(".sealed.json")
    files["scenario"]=fingerprint(truth)
    return g,Sim(g,load(truth)),files


def withdraw(office,eid):
    s=office.s
    row=next((r for r in s["rows"] if r["id"]==eid and r["phase"]=="base"),None)
    if not row or row.get("void") or row["value"] is None:
        raise ValueError("只允许撤回仍有效的基线读数")
    row["void"]=True
    removed=office.dep.revoke("V"+eid)
    for e in s["experiments"]:
        e["archived"]=True
    s.setdefault("past_experiments",[]).extend(s["experiments"])
    s["experiments"]=[]
    s.update(result="调查中",reason="",turn=s["turn"]+1)
    office.event("纠错",eid+" 失效，撤下依赖它的推断",withdrawn=removed)
    office.rebuild()
    office.save()


def execute(a):
    spec,env,identity=inputs(a)
    if a.library:
        identity["library"]=fingerprint(a.library)
    if a.live and (a.model or a.retract or a.resume or a.library):
        raise ValueError("本机模式为一次性只读采样，不支持模型、导入、撤回或续跑")
    g=Diagram(spec)
    if a.resume:
        out=Path(a.resume).resolve()
        if not (out/"session.db").is_file():
            raise ValueError("缺少会话文件")
    else:
        out=HOME/"runs"/datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        out.mkdir(parents=True)
    j=Journal(out/"session.db")
    try:
        state=j.latest()
        if state:
            if state["identity"]!=identity:
                raise ValueError("场景或日志改变，拒绝混用不同调查的记录")
            if a.add_budget:
                state["left"]+=a.add_budget
                state["settings"]["budget"]+=a.add_budget
                state["events"].append(dict(turn=state["turn"],kind="追加额度",text=str(a.add_budget),left=state["left"]))
                if state["result"]=="证据不足" or (state["result"]=="尚未验证" and not state["experiments"]):
                    state.update(result="调查中",reason="")
        elif a.resume:
            raise ValueError("没有可恢复的轮次")
        else:
            settings={k:getattr(a,k) for k in ("samples","workers","rounds","budget","threshold","batch","context","timeout","model")}
            state=initial(settings,identity)
        if env is None:
            env=Replay(j.db,a.log,set(g.nodes))
        lib=Library(j.db,spec.get("aliases",[]))
        if not a.resume:
            state.update(mode=env.mode,title=spec["title"])
            if a.library:
                with Path(a.library).open(encoding="utf-8-sig") as f,j.db:
                    lib.put((str(n),text.strip()) for n,text in enumerate(f,1) if text.strip())
            j.commit("开局",state)
        office=Office(g,env,state,j,lib)
        if a.retract:
            withdraw(office,a.retract)
        result=office.run(a.steps)
        write_report(out,result,g)
        print(f'{spec["title"]}  |  {env.mode}  |  {result["result"]}')
        for rank in result["rank"][:3]:
            print(f'{rank["weight"]:7.2%}  {g.title(rank["roots"])}')
        if a.live:
            for row in result["rows"]:
                print(row["raw"])
        print(result["reason"] or "已保存进度。使用原场景参数和 --resume 目录继续。")
        print(f'轮次 {state["turn"]}，剩余额度 {state["left"]}/{state["settings"]["budget"]}')
        failures=[e["proposal"]["error"] for e in result["events"] if e.get("proposal",{}).get("error")]
        if failures:
            print(f"模型调用失败 {len(failures)} 次，已用策略补位。",failures[0])
        print("报告",out/"report.html")
        return out
    finally:
        j.close()


def parser():
    p=argparse.ArgumentParser(description="MachineLab 1.0 · 多智能体故障诊断")
    p.add_argument("--case",choices=["server","line"],default="server")
    p.add_argument("--graph",help="公开故障图 JSON")
    src=p.add_mutually_exclusive_group()
    src.add_argument("--scenario",help="私有仿真参数，仅交由仿真适配器读取")
    src.add_argument("--log",help="同一故障窗口内的已归一化 JSONL")
    src.add_argument("--live",action="store_true",help="仅本机资源快照，不执行操作")
    p.add_argument("--library",help="外部背景材料 TXT，每行一条；不作为确证")
    p.add_argument("--model",default="",help="可选的本机 Ollama 模型名称")
    p.add_argument("--resume",help="恢复含 session.db 的上轮目录")
    p.add_argument("--retract",help="纠正已知错误的 E 编号，需搭配 --resume")
    p.add_argument("--threshold",type=float,default=.90)
    for name,val in dict(workers=4,rounds=32,budget=70,batch=3,samples=4,context=1600,timeout=90,steps=None,add_budget=0).items():
        p.add_argument("--"+name.replace("_","-"),type=int,default=val)
    return p


def main():
    p=parser()
    args=p.parse_args()
    if not (1<=args.workers<=4 and 1<=args.batch<=4 and 0<=args.budget and args.rounds>=1 and args.samples>=1
            and args.context>=200 and args.timeout>=1 and 0.5<args.threshold<1 and args.add_budget>=0
            and (args.steps is None or args.steps>=0)):
        p.error("参数超出范围，请检查预算、轮次、助手数、阈值等设置")
    if (args.retract or args.add_budget) and not args.resume:
        p.error("撤回或追加额度需要 --resume")
    if args.live and args.graph:
        p.error("本机快照不读取外部故障图")
    try:
        execute(args)
    except (ValueError,KeyError,OSError,ImportError) as e:
        p.error(str(e))


if __name__=="__main__":
    main()
