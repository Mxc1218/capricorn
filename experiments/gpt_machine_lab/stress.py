"""规模测试，动态生成一张新图和大段背景资料。只保存统计及诊断结果。"""
from pathlib import Path
import json
import random
from time import perf_counter
import argparse
from scenarios import build
from causal import Diagram
from environment import Sim
from office import Office,initial
from memory import Journal
from retrieval import Library


def trial(seed=823,lines=30000):
    rng=random.Random(seed)
    branches=[]
    for i in range(1,13):
        k=f"节点{i:02d}"
        branches.append((k,k+"作业积压",[k+n for n in ["消费暂停","缓存换入过多","后台归档争用","计算配额不足"]]))
    spec=build("多节点机器 · 批次延迟","全批次超时",branches,["奇数组处理延迟","偶数组处理延迟"])
    g=Diagram(spec)
    truth=dict(roots=rng.sample(g.roots,2),flip=[k+":1" for k in rng.sample(g.order,3)],
               lost=[k+":1" for k in rng.sample(g.order,4)])
    j=Journal(":memory:")
    lib=Library(j.db)
    def records():
        for i in range(lines):
            yield str(i),f"采样时间 {i:06d} 节点{i%12+1:02d} 例行批次 {i%43} 正在轮转，摘要已写入。"
        yield "extra","控制组对照时段标记为柳叶书签，此行仅供索引验收。"
    t=perf_counter()
    with j.db:
        lib.put(records())
    hit=any(k=="extra" for k,v in lib.find("柳叶书签"))
    length=j.db.execute("SELECT sum(length(body)) FROM library").fetchone()[0]
    index_time=perf_counter()-t
    s=initial(dict(samples=4,workers=4,context=1200,batch=3,budget=130,threshold=.9,rounds=45,model="",timeout=30),{})
    office=Office(g,Sim(spec,truth),s,j,lib)
    office.save=lambda:None
    office.run()
    j.close()
    top=s["rank"][0]["roots"]
    return dict(seed=seed,roots=len(g.roots),candidates=len(g.worlds),background_rows=lines+1,
                background_chars=length,index_hit=hit,index_seconds=round(index_time,2),
                seconds=round(perf_counter()-t,2),model_calls=0,turns=s["turn"],spent=130-s["left"],
                true_roots=g.title(truth["roots"]),predicted=g.title(top),matched=set(top)==set(truth["roots"]),
                outcome=s["result"],paths=[[g.labels[k] for k in path] for path in s["audit"]["paths"]])


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--seed",type=int,default=823)
    p.add_argument("--lines",type=int,default=30000)
    p.add_argument("--out")
    args=p.parse_args()
    res=trial(args.seed,args.lines)
    print(json.dumps(res,ensure_ascii=False,indent=2))
    if args.out:
        with Path(args.out).open("x",encoding="utf8") as f:
            json.dump(res,f,ensure_ascii=False,indent=2)
