"""有限二值因果图。根节点是候选故障，边表示父异常足以引起子异常。
any/all 由场景定义，推断只看公开的图与测量。无设备访问、无模型调用。
"""
from itertools import combinations
from math import exp, log, log2
from collections import deque


def entropy(p):
    return -p*log2(p)-(1-p)*log2(1-p) if 0<p<1 else 0.0


class Diagram:
    def __init__(self, spec):
        self.spec=spec
        self.goal=spec["goal"]
        self.nodes={n["id"]:n for n in spec["nodes"]}
        if len(self.nodes)!=len(spec["nodes"]) or self.goal not in self.nodes:
            raise ValueError("节点重复或目标不存在")
        self.parents={k:tuple(n.get("parents",[])) for k,n in self.nodes.items()}
        self.roots=[k for k,p in self.parents.items() if not p]
        self.order=[]
        pending=set(self.nodes)
        while pending:
            ready=[k for k in self.nodes if k in pending and set(self.parents[k])<=set(self.order)]
            if not ready:
                raise ValueError("因果图成环或存在未定义的上游节点")
            self.order.extend(ready)
            pending.difference_update(ready)
        for k,n in self.nodes.items():
            if not k or not k.isidentifier() or n.get("gate","any") not in ("any","all"):
                raise ValueError("非法节点或门类型")
            if not 0.001 <= n.get("error",.04) < .5 or type(n.get("cost",1))!=int or n.get("cost",1)<1:
                raise ValueError("误差率或检查成本错误")
        maximum=spec.get("max_faults",2)
        if not 1<=maximum<=4:
            raise ValueError("并发故障上限须为1至4")
        self.worlds=[]
        self.pred=[]
        for size in range(maximum+1):
            for subset in combinations(self.roots,size):
                self.worlds.append(subset)
                self.pred.append(self.project(subset))
                if len(self.worlds)>20000:
                    raise ValueError("组合过多，请缩小候选范围")
        self.labels={k:n["label"] for k,n in self.nodes.items()}

    def project(self, roots, blocked=()):
        values={}
        for k in self.order:
            p=self.parents[k]
            gate=all if self.nodes[k].get("gate")=="all" else any
            values[k]=k not in blocked and (k in roots if not p else gate(values[x] for x in p))
        return values

    def paths(self, roots):
        values=self.project(roots)
        paths=[]
        def visit(k,tail):
            if not values[k]:
                return
            if not self.parents[k]:
                paths.append([k]+tail)
            else:
                for x in self.parents[k]:
                    visit(x,[k]+tail)
        visit(self.goal,[])
        return paths

    def estimate(self, rows):
        # 每一列只计一次独立来源，重传同一测量不会虚增支持度。
        by_source={(r["key"],r["source"]):r for r in rows
                   if r["value"] is not None and r["phase"]=="base" and not r.get("void")}
        scores=[]
        for roots,world in zip(self.worlds,self.pred):
            score=len(roots)*log(self.spec.get("prior_odds",.12))
            for (k,_),r in by_source.items():
                err=self.nodes[k].get("error",.04)
                score+=log(1-err if world[k]==r["value"] else err)
            scores.append(score)
        m=max(scores)
        weights=[exp(s-m) for s in scores]
        total=sum(weights)
        return [x/total for x in weights]

    def ranking(self,p,n=5):
        return [dict(roots=list(self.worlds[i]),weight=p[i]) for i in
                sorted(range(len(p)),key=lambda i:-p[i])[:n]]

    def info(self,p,k):
        chance=sum(w for w,state in zip(p,self.pred) if state[k])
        e=self.nodes[k].get("error",.04)
        return max(0,entropy(e+(1-2*e)*chance)-entropy(e))

    def baseline(self,rows):
        records={k:{} for k in self.nodes}
        for r in rows:
            if r["phase"]=="base" and r["value"] is not None and not r.get("void"):
                records[r["key"]][r["source"]]=r
        return {k:list(v.values()) for k,v in records.items()}

    def audit(self, rows, ranking, threshold=.90):
        """对最强解释做独立规则复核，证据不足时输出可操作的待查问题。"""
        best=ranking[0]
        roots=best["roots"]
        pred=self.project(roots)
        by=self.baseline(rows)
        paths=self.paths(roots)
        gaps={}
        risks=[]
        needed={self.goal,*roots}
        for path in paths:
            needed.update(path)
        if best["weight"]<threshold:
            risks.append("竞争解释尚未拉开差距")
        if not pred[self.goal]:
            risks.append("没有足够证据解释目标异常")
        if set(roots)!={path[0] for path in paths}:
            risks.append("存在与目标无已知因果通路的异常")
        for k in self.order:
            rs=by[k]
            good=sum(r["value"]==pred[k] for r in rs)
            bad=len(rs)-good
            if k in needed and good<(2 if k in roots or k==self.goal else 1):
                gaps[k]="关键路径需要独立测量"
            if bad and good<=bad:
                gaps[k]="现有读数与首选解释矛盾，需另一来源"
            if bad>0 and bad>good:
                risks.append(self.labels[k]+"存在反例")
        return dict(gaps=gaps,risks=risks,paths=paths,ready=not gaps and not risks)

    def title(self, roots):
        return " + ".join(self.labels[k] for k in roots) or "没有已建模根因"

    def ancestry(self, k):
        visited=set()
        q=deque([k])
        while q:
            x=q.popleft()
            if x in visited:
                continue
            visited.add(x)
            q.extend(self.parents[x])
        return visited
