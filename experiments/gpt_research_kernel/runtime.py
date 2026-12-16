"""事件驱动最小内核。只有提交行动时调用环境，所有知识从回执产生。"""
from dataclasses import asdict, replace
from .context_builder import ContextBuilder
from .generic_agent import GenericAgent
from .models import Atom, Cause, Intent, Status
from .question_graph import QuestionGraph
from .store import WorldStore
from .verifier import Verifier, project


class Runtime:
    def __init__(self, environment, *, budget=16, agents=3, window=12):
        if agents<1 or budget<0 or window<1:
            raise ValueError("invalid limits")
        self._step=environment.step
        self.store=WorldStore()
        self.graph=QuestionGraph()
        self.builder=ContextBuilder()
        self.agents=[GenericAgent(f"A{i+1}") for i in range(agents)]
        self.initial=self.remaining=budget
        self.window=window
        self.trace=[]
        self.contexts=[]
        self.decisions={}
        self._provenance={}
        self._unknown={}
        self._tests={}
        self._conflicts={}
        self.goal=None
        root=self.graph.add("找到并独立确认未知目标",Cause.UNCERTAIN,budget=budget)
        self.root=root.id
        self.graph.suspend(root.id)
        self.graph.add("首次观察",Cause.UNCERTAIN,parents=(self.root,),
                       intent=Intent("look"),freedom=1)

    def _read(self,q,agent,h=None):
        ctx=self.builder.build(self.store,q,self.window,h)
        self.contexts.append(dict(agent=agent.name,question=q.id,coverage=ctx.coverage,
                       selected=[dict(id=x.fact.id,why=x.reasons) for x in ctx.selected]))
        return ctx

    def _link(self, q, agent, facts):
        # 从当前观察和可见的关系端点创建任务，不枚举未见过的对象。
        for f in facts:
            self._provenance[f.id]=q.id
            a=f.atom
            if a.predicate=="state" and a.value=="locked" and a.subject not in self._unknown:
                gap=self.graph.add("什么条件允许通过？",Cause.UNCERTAIN,entity=a.subject,
                                   parents=(q.id,),evidence=(f.id,),freedom=.8)
                self._unknown[a.subject]=gap.id
                self.graph.suspend(gap.id)
        for f in facts:
            a=f.atom
            if a.predicate not in ("offers","requires","mark","goal"):
                continue
            # 使最新观察成为焦点，旧分支通过相同实体或关系值回到窗口。
            focus=replace(q,entity=a.subject,evidence=(f.id,))
            ctx=self._read(focus,agent)
            if a.predicate=="offers":
                for move, fid in agent.explore(ctx):
                    if fid != f.id:
                        continue
                    self.graph.add("新入口："+move.verb+" "+move.target,
                                   Cause.UNEXPLAINED,entity=move.target,parents=(q.id,),
                                   evidence=(fid,),intent=move,freedom=.9)
            if a.predicate in ("mark","requires"):
                for h in agent.infer(ctx):
                    if f.id in h.support:
                        self._candidate(h)
            if a.predicate=="goal":
                for h in agent.verify_target(ctx):
                    if f.id in h.support:
                        self.store.propose(h)

    def _candidate(self,h):
        if h.id in self._tests:
            return
        self.store.propose(h)
        gate,tool=h.claim.subject,h.claim.value
        self.store.derive(Atom(tool,"possibly_fits",gate),h.support)
        parents=list(dict.fromkeys(self._provenance[i] for i in h.support))
        gap=self._unknown.get(gate)
        if gap and self.graph[gap].status==Status.SUSPENDED:
            self.graph.reopen(gap,evidence=h.support)
        if gap:
            parents.append(gap)
        rivals=[r for r in self.store.hypotheses if r.claim.slot==h.claim.slot and
                r.claim!=h.claim and self.decisions.get(r.id)!="refuted"]
        if rivals:
            conflict=self.graph.add("同一入口有不同解释，哪一个经得起验证？",Cause.CONFLICT,
                parents=parents,entity=gate,evidence=tuple(dict.fromkeys(
                    i for other in [h,*rivals] for i in other.support)),freedom=.2)
            parents.append(conflict.id)
            self._conflicts.setdefault(gate,[]).append(conflict.id)
        job=self.graph.add("验证 "+tool+" 与 "+gate+" 的关联",Cause.UNCERTAIN,
                           parents=parents,entity=gate,evidence=h.support,
                           intent=Intent("try",gate,tool),freedom=.15)
        self._tests[h.id]=job.id

    def _retry_relations(self, agent):
        # 被否决后，问题重新打开。对曾被窗口截掉的关系做分批联结；
        # 每次只让 Agent 看到一个原始值和它的另一端。
        if self.window < 2:
            return
        for gate, gap in tuple(self._unknown.items()):
            if self.graph[gap].status != Status.OPEN:
                continue
            live = self.store.current()
            for anchor in live:
                if anchor.atom.slot != (gate,"requires"):
                    continue
                for other in live:
                    if other.atom.subject == gate or other.atom.value != anchor.atom.value:
                        continue
                    ids = (anchor.id,other.id)
                    if any(h.support == ids for h in self.store.hypotheses):
                        continue
                    focus=replace(self.graph[gap],evidence=ids)
                    ctx=self._read(focus,agent)
                    for h in agent.infer(ctx):
                        self._candidate(h)

    def _review(self):
        self.goal=None
        for h in self.store.hypotheses:
            status=Verifier().verify(project(self.store,h))
            previous=self.decisions.get(h.id)
            self.decisions[h.id]=status
            if previous!=status:
                self.trace.append(dict(kind="verify",hypothesis=h.id,verdict=status,
                                       previous=previous,version=self.store.version))
            if h.claim.predicate=="goal" and status=="supported":
                self.goal=h.claim.subject
            if h.id not in self._tests:
                continue
            gate=h.claim.subject
            if status=="refuted" and previous!="refuted":
                refs=tuple(f.id for f in self.store.current() if f.atom in h.kill_criteria)
                deviation=self.graph.add("预测落空，还能检验什么？",Cause.DEVIATION,
                          parents=(self._tests[h.id],),entity=gate,evidence=refs,freedom=1)
                self.graph.suspend(deviation.id)
                gap=self._unknown.get(gate)
                if gap:
                    self.graph.reopen(gap,evidence=refs)
            if status=="supported":
                for job in list(self.graph):
                    if job.entity!=gate:
                        continue
                    if job.cause==Cause.DEVIATION and job.status==Status.SUSPENDED:
                        self.graph.reopen(job.id)
                        self.graph.resolve(job.id)
                    elif job.status==Status.OPEN:
                        if job.intent:
                            self.graph.prune(job.id)
                        else:
                            self.graph.resolve(job.id)
        if self.goal and self.graph[self.root].status != Status.RESOLVED:
            self.graph.reopen(self.root)
            self.graph.resolve(self.root)
        elif not self.goal and self.graph[self.root].status==Status.RESOLVED:
            self.graph.reopen(self.root)

    def tick(self):
        if self.remaining<=0 or self.goal:
            return False
        step=len(self.store.observations)
        agent=self.agents[step%len(self.agents)]
        jobs=[q for q in self.graph if q.status==Status.OPEN and q.intent and q.budget>0]
        # 在存在已发现的独立分支时，先探索再提交有副作用的候选检验。
        jobs.sort(key=lambda q:(-q.freedom,int(q.id[1:])))
        for q in jobs:
            ctx=self._read(q,agent)
            intent=agent.choose(q,ctx)
            if intent is None:
                self.graph.suspend(q.id)
                continue
            # 本协议中每次动作价格固定为 1，动作串行提交，版本由环境核对。
            action,raw=self._step(intent,self.store.version)
            if action.cost!=1 or action.intent!=intent:
                raise ValueError("invalid receipt")
            facts=self.store.record(action,raw,q.id)
            self.remaining-=1
            self.graph.charge(q.id,1)
            self.graph.resolve(q.id)
            self.trace.append(dict(kind="action",agent=agent.name,question=q.id,
                            intent=asdict(intent),before=action.before,after=action.after,
                            facts=[f.id for f in facts],remaining=self.remaining))
            self._link(q,agent,facts)
            self._review()
            if intent.verb == "try" and "refuted" in self.decisions.values():
                self._retry_relations(agent)
            return True
        return False

    def run(self):
        while self.tick():
            pass
        return self.snapshot()

    def snapshot(self):
        return dict(status="supported" if self.goal else "inconclusive",goal=self.goal,
                    remaining=self.remaining,trace=list(self.trace),contexts=list(self.contexts),
                    verdicts=dict(self.decisions),entities=sorted(self.store.entities()),
                    observations=[asdict(o) for o in self.store.observations],
                    facts=[asdict(f) for f in self.store.facts],
                    invalidations=list(self.store.invalidations),
                    hypotheses=[asdict(h) for h in self.store.hypotheses],
                    questions=[asdict(q) for q in self.graph],
                    question_history=[asdict(q) for q in self.graph.history])
