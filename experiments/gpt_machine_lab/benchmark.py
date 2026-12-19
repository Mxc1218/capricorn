"""同预算成对测试。只在 Office.run 返回后才比较封存的根因集合。"""
from pathlib import Path
import random
import json
from statistics import mean
from causal import Diagram
from environment import Sim
from memory import Journal
from office import initial,Office
from retrieval import Library
from scenarios import SERVER, LINE, build


def conduct(spec,truth,workers=4,budget=70):
    j=Journal(":memory:")
    try:
        state=initial(dict(samples=4,workers=workers,batch=3,context=1500,budget=budget,
                           threshold=.90,rounds=40,timeout=30,model=""),{})
        o=Office(Diagram(spec),Sim(spec,truth),state,j,Library(j.db))
        # 批量实验不落盘，仍保留内存中的完整轨迹。
        o.save=lambda:None
        o.run()
        top=set(state["rank"][0]["roots"]) if state["rank"] else set()
        return dict(prediction=sorted(top),actual=sorted(truth["roots"]),
                    matched=top==set(truth["roots"]),passed=state["result"]=="仿真对照通过",
                    status=state["result"],rounds=state["turn"],spent=budget-state["left"])
    finally:
        j.close()


def evaluate(count=40,seed=1971,budget=70):
    rng=random.Random(seed)
    examples=[]
    for idx in range(count):
        name,spec=("server",SERVER) if idx%2==0 else ("line",LINE)
        graph=Diagram(spec)
        truth=dict(roots=rng.sample(graph.roots,1+idx//2%2),
                   flip=[k+":1" for k in rng.sample(graph.order,idx%3)],
                   lost=[k+":1" for k in rng.sample(graph.order,idx%4)])
        examples.append(dict(case=name,noise=truth,
                        single=conduct(spec,truth,1,budget),team=conduct(spec,truth,4,budget)))
    summary={}
    for role in ["single","team"]:
        rows=[x[role] for x in examples]
        summary[role]=dict(top_exact=sum(x["matched"] for x in rows),
             verified_exact=sum(x["matched"] and x["passed"] for x in rows),
             incorrect_pass=sum(x["passed"] and not x["matched"] for x in rows),
             inconclusive=sum(not x["passed"] for x in rows),
             mean_spent=round(mean(x["spent"] for x in rows),2))
    return dict(count=count,seed=seed,budget=budget,summary=summary,runs=examples)


if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("--count",type=int,default=40)
    p.add_argument("--seed",type=int,default=1971)
    p.add_argument("--budget",type=int,default=70)
    p.add_argument("--out",default="comparison.json")
    args=p.parse_args()
    result=evaluate(args.count,args.seed,args.budget)
    with Path(args.out).open("x",encoding="utf8") as fp:
        json.dump(result,fp,ensure_ascii=False,indent=2)
    print(result["summary"])
