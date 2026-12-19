"""预算约束下的调查主循环。诊断器只接收公开因果结构、配置与单次测量。"""
from collections import Counter
from math import ceil
from memory import Dependencies
from agents import convene


def initial(settings,identity):
    return dict(version=1,identity=identity,settings=settings,left=settings["budget"],turn=0,
                rows=[],events=[],questions={},agents={},history=[],nodes={},coverage={},
                idle=0,rank=[],audit={},phase="base",result="调查中",reason="",experiments=[])


class Office:
    def __init__(self,graph,env,state,journal,library):
        self.g,self.env,self.s,self.journal,self.lib=graph,env,state,journal,library
        self.cfg=state["settings"]
        self.dep=Dependencies(state["nodes"])
        self.buffer=[]

    def event(self,kind,text,**fields):
        self.s["events"].append(dict(turn=self.s["turn"],kind=kind,text=text,
                                      left=self.s["left"],**fields))

    def spend(self,n):
        if n<0 or n>self.s["left"]:
            raise ValueError("行动超出剩余预算")
        self.s["left"]-=n

    def save(self):
        self.journal.commit(self.s["result"],self.s,self.buffer)
        self.buffer=[]

    def receive(self,k,phase="base",blocked=()):
        s=self.s
        attempt=1+sum(r["key"]==k and r["phase"]==phase for r in s["rows"])
        data=self.env.read(k,attempt,blocked)
        if data["value"] is not None and type(data["value"]) is not bool:
            raise ValueError("读数必须是布尔值或未知")
        eid="E"+str(len(s["rows"])+1)
        r=dict(data,key=k,id=eid,phase=phase,round=s["turn"],blocked=list(blocked))
        self.buffer.append((eid,k,r["instant"],r["source"],r["raw"]))
        s["rows"].append(r)
        self.dep.add(eid,r["raw"])
        if r["value"] is not None:
            self.dep.add("V"+eid,"该版本读数仍适用",[eid])
        self.event("观测",eid+" · "+r["raw"][:150],eid=eid)
        return r

    def evaluate(self):
        p=self.g.estimate(self.s["rows"])
        ranks=self.g.ranking(p)
        audit=self.g.audit(self.s["rows"],ranks,self.cfg["threshold"])
        self.s.update(rank=ranks,audit=audit)
        return p,audit

    def rebuild(self):
        s,g=self.s,self.g
        previous=s.get("current")
        if previous and self.dep.nodes[previous]["active"]:
            stale=self.dep.revoke(previous)
            self.event("更新","旧的阶段判断已被新一轮替代",withdrawn=stale)
        p,check=self.evaluate()
        top=s["rank"][0]
        rows=g.baseline(s["rows"])
        # 命题随测量集合变化重建。原始观测保留，支持关系用版本节点隔离。
        support=[]
        for k,records in rows.items():
            if records:
                key=f"M{s['turn']}_{k}"
                deps=["V"+r["id"] for r in records]
                self.dep.add(key,f"{g.labels[k]}：{sum(r['value'] for r in records)}/{len(records)} 次异常",deps)
                support.append(key)
        if support:
            current=f"H{s['turn']}"
            self.dep.add(current,"候选："+g.title(top["roots"]),support)
            s["current"]=current
            self.dep.add(f"R{s['turn']}","证据检查："+("可复核" if check["ready"] else "有缺口"),[current])
        s["history"].append(dict(turn=s["turn"],rank=s["rank"],audit=check))
        self.event("重评",g.title(top["roots"])+f" · 条件权重 {top['weight']:.1%}")
        return p,check

    def questions(self,p,check):
        s,g=self.s,self.g
        rows=g.baseline(s["rows"])
        attempts=Counter(r["key"] for r in s["rows"] if r["phase"]=="base")
        coverage=Counter()
        for k,records in rows.items():
            if records:
                coverage[g.nodes[k]["area"]]+=1
        s["coverage"]={n["area"]:coverage[n["area"]] for n in g.nodes.values()}
        items=[]
        for k in reversed(g.order):
            n=g.nodes[k]
            if n.get("hidden") or attempts[k]>=self.cfg["samples"]:
                continue
            if k not in check["gaps"] and len(rows[k])>=2:
                continue
            gain=g.info(p,k)
            gap=k in check["gaps"]
            if not gap and gain<.0002 and rows[k]:
                continue
            count=attempts[k]
            cost=n.get("cost",1)
            parent=[x for x in g.order if k in g.parents[x] and rows[x]]
            causes=[r["id"] for x in parent+[k] for r in rows[x]]
            if k==g.goal:
                question="目标症状是否确实存在？"+n["label"]
            elif gap:
                question=check["gaps"][k]+"，能否交叉核实"+n["label"]+"？"
            elif parent:
                question="为解释"+g.labels[parent[0]]+"，检查"+n["label"]+"是否异常？"
            else:
                question="是否遗漏了"+n["label"]+"？"
            new=1/(1+coverage[n["area"]]) if not count else 0
            # 信息量单位为 bit；其余项是优先级启发式，不宣称为概率。
            base=(gain+.012+(.32 if gap else 0)+(.6 if k==g.goal and not count else 0))/cost
            scores={"鉴别":base,"探索":base+.21*new,"反证":base+.6*gap/cost,
                    "关联":base+.09*len(parent)+.08*bool(g.parents[k])}
            qid=f"{k}#{count+1}"
            prior=s["questions"].get(qid,{})
            item=dict(id=qid,key=k,question=question,cost=cost,expected_bits=gain,
                      area=n["area"],parents=causes,created=prior.get("created",s["turn"]),
                      depth=1+max([s["questions"].get(r.get("task"),{}).get("depth",0)
                                   for r in s["rows"] if r["id"] in causes]+[0]),
                      scores=scores,state="待查")
            s["questions"][qid]=item
            if cost<=s["left"]-2:
                items.append(item)
        return items

    def plan(self,items,p,check):
        s=self.s
        self.spend(1)
        proposals=convene(self.g,s,self.lib,p,check,items,self.cfg)
        for prop in proposals:
            self.event("提案",prop["role"]+" · "+prop["question"],proposal=prop)
        explore=s["idle"]>=2 or s["turn"]%4==0
        if explore:
            self.event("反思","复查未覆盖分支、冲突与停滞",coverage=s["coverage"],gaps=check["gaps"])
        votes={pr["key"] for pr in proposals}
        def score(q):
            merits=q["scores"]
            return (merits["鉴别"]+.13*(q["key"] in votes)+
                    (.8 if explore else .15)*(merits["探索"]-merits["鉴别"])+
                    .08*(merits["反证"]-merits["鉴别"]))
        # 每批优先取不同分支；资源预留最后一次复核。
        capacity=min(len(proposals),self.cfg["batch"])
        batch=[]
        funds=s["left"]-1
        while items and len(batch)<capacity:
            q=max(items,key=lambda j:score(j)-.18*sum(x["area"]==j["area"] for x in batch))
            items.remove(q)
            if funds>=q["cost"]:
                funds-=q["cost"]
                batch.append(q)
        for q in batch:
            owners=[p["role"] for p in proposals if p["key"]==q["key"]]
            q["owners"]=owners or ["调度补位"]
        return batch

    def step(self):
        s,g=self.s,self.g
        if self.env.mode=="本机只读":
            s["turn"]+=1
            return self.live()
        p,check=self.evaluate()
        if check["ready"]:
            return self.finish()
        if s["turn"]>=self.cfg["rounds"]:
            return self.finish("达到轮次上限")
        s["turn"]+=1
        items=self.questions(p,check)
        if not items:
            return self.finish("检查额度已用完，或可用来源不足")
        before=s["rank"][0]["weight"]
        for q in self.plan(items,p,check):
            self.spend(q["cost"])
            self.event("检查",q["question"],task=q["id"],cost=q["cost"])
            r=self.receive(q["key"])
            r["task"]=q["id"]
            q.update(result=r["id"],state="无读数" if r["value"] is None else "已返回")
            for name in q["owners"]:
                if name in s["agents"]:
                    s["agents"][name]["read"].append(r["id"])
        _,check=self.rebuild()
        s["idle"]=s["idle"]+1 if s["rank"][0]["weight"]-before<.025 else 0
        self.save()

    def live(self):
        # 真实机器只做描述性快照，不能将压力指标或相关性当成根因。
        s=self.s
        for k in self.g.roots:
            if s["left"]<1:
                break
            self.spend(1)
            self.receive(k)
        s["result"]="仅观测"
        s["reason"]="未干预本机。当前快照不能重建历史故障；达到阈值也不能单独证明根因。"
        self.save()

    def experiment(self,roots):
        # 只在彼此隔离的模拟副本上做消融；真实设备无此入口。
        s=self.s
        goal=self.g.goal
        # 为每个原因寻找只改变该项就能使症状翻转的一对条件。
        # OR 型需要单独保留一项，AND 型需要在其他条件齐备时撤掉一项。
        from itertools import combinations
        configs={tuple(roots):False}
        for k in roots:
            others=[x for x in roots if x!=k]
            pair=None
            for size in range(len(others)+1):
                for off in combinations(others,size):
                    without=tuple(x for x in roots if x==k or x in off)
                    if self.g.project(roots,off)[goal] and not self.g.project(roots,without)[goal]:
                        pair=(off,without)
                        break
                if pair:
                    break
            if not pair:
                return False,"没有可单独区分的对照条件："+self.g.labels[k]
            configs[pair[0]]=True
            configs[pair[1]]=False
        if len(roots)>1:
            configs.pop((),None)  # 原始基线已经由两个来源核实
        trials=[(list(blocked),expect,("移除 "+self.g.title(blocked) if blocked else "保留全部候选"))
                for blocked,expect in configs.items()]
        if s["left"]<len(trials)*2:
            return False,"预算不足，未开始隔离对照"
        ok=True
        start=len(s.get("past_experiments",[]))
        for index,(blocked,expect,name) in enumerate(trials,1+start):
            self.spend(2)
            r=self.receive(goal,"test"+str(index),blocked)
            passed=r["value"] is expect
            ok=ok and passed
            s["experiments"].append(dict(test=name,blocked=blocked,expected=expect,
                                        got=r["value"],ref=r["id"],passed=passed))
            self.event("仿真复核",name+(" · 符合预测" if passed else " · 预测失败"))
        if ok:
            self.dep.add("verified_"+s["current"],"候选解释通过隔离对照",
                         [s["current"]]+["V"+t["ref"] for t in s["experiments"]])
        return ok,"只对所给模型和仿真窗口成立，未更改真实设备。" if ok else "对照观测与预测不符，保留竞争解释。"

    def finish(self,reason=""):
        s=self.s
        if s["left"]>0:
            self.spend(1)
        s.update(result="证据不足",reason=reason or "尚有证据缺口")
        if s["audit"]["ready"]:
            if self.env.experiment:
                passed,why=self.experiment(s["rank"][0]["roots"])
                s.update(result="仿真对照通过" if passed else "尚未验证",reason=why)
            else:
                s.update(result="候选根因",reason="已有观测支持，日志回放不能证明干预效果。")
        self.event("结束",s["result"]+" · "+s["reason"])
        self.save()

    def run(self,steps=None):
        s=self.s
        start=s["turn"]
        while s["result"]=="调查中" and (steps is None or s["turn"]-start<steps):
            self.step()
        return s
