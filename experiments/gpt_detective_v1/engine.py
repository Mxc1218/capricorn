"""调查循环。引擎只接收环境主动给出的数据，不读取环境内部的答案。"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
import json

from brains import pick, review, ROLES


class Memory:
    def __init__(self):
        self.records, self.facts, self.refs = [], {}, {}
        self.versions = 0
        self.claims, self.archive = [], []
        self.connections = []

    def add(self, reply, key, write=False):
        self.versions += int(write)
        eid = f"E{len(self.records)+1}"
        old = set(reply.clear) | {k for k,v in reply.facts.items()
                                  if k in self.facts and self.facts[k] != v}
        invalid = {k:self.refs[k] for k in old if k in self.refs}
        for k in invalid:
            self.facts.pop(k)
            self.refs.pop(k)
        for k,v in reply.facts.items():
            self.facts[k], self.refs[k] = v, eid
        item = dict(id=eid, key=key, version=self.versions, observed=datetime.now(timezone.utc).isoformat(),
                    invalid=invalid, **asdict(reply))
        # 记录跨来源的潜在联系。共同标签只用于召回，不能自动当成证据。
        for other in self.records:
            overlap = sorted(set(reply.tags) & set(other["tags"]))
            if overlap and other["key"] != key:
                self.connections.append([other["id"], eid, overlap])
        self.records.append(item)
        return item

    def evidence(self, fields):
        return list(dict.fromkeys(self.refs[k] for k in fields if k in self.refs))

    def rebuild(self, env):
        claims, answer, proof, missing = env.reason(dict(self.facts))
        current = [{"text":text,"refs":self.evidence(fields)} for text, fields in claims
                   if fields and all(k in self.refs for k in fields)]
        for previous in self.claims:
            if previous not in current:
                self.archive.append(dict(previous, until=self.records[-1]["id"]))
        self.claims = current
        # 领域规则不能在缺引用的情况下通过审查。
        if not proof or any(k not in self.refs for k in proof) or missing:
            answer = None
        return answer, self.evidence(proof), missing

    def context(self, tags, role, history, limit):
        def rank(r):
            common = len(set(tags) & set(r["tags"]))
            return common * 5 + int(r["id"] in history) * 2 + int(r is self.records[-1])
        ordered = sorted(reversed(self.records),key=rank, reverse=True)
        if role % 4 == 2 and self.connections:
            pair = max(reversed(self.connections),key=lambda link:len(set(tags)&set(link[2])))
            ordered.sort(key=lambda x:x["id"] not in pair[:2])
        if role % 4 == 1:
            ordered.sort(key=lambda x:x["id"] in history)
        lines = []
        if role % 4 == 3:
            lines.append("待复查判断："+str(self.claims[-3:])[:limit//4])
        used = []
        for r in ordered[:10]:
            active = [k for k in r["facts"] if self.refs.get(k)==r["id"]]
            line = f'{r["id"]} v{r["version"]} {r["when"]} {r.get("subject","")} {r.get("question","")} 有效字段{active} {r["raw"]}'
            room = limit - sum(len(x)+1 for x in lines)
            if room < 40:
                break
            lines.append(line[:min(room, max(100,limit//3))])
            used.append(r["id"])
        return "\n".join(lines), used


class Office:
    def __init__(self, env, model=None, budget=26, workers=3, rounds=12, context=1800, log=None):
        if min(budget,rounds)<0 or not 1<=workers<=8 or context<300:
            raise ValueError("预算和轮次不能为负，助手数1到8，上下文至少300字符")
        self.env, self.model, self.log = env, model, log
        self.free = getattr(env,"generative",False)
        if self.free and not model:
            raise ValueError("自由提问模式请指定 --mode ollama 或 --mode chat")
        self.asked = set()
        self.initial, self.left = budget, budget
        self.workers, self.rounds, self.limit = workers, rounds, context
        self.mem, self.events, self.jobs = Memory(), [], {}
        self.done, self.notebooks, self.seen = set(), [[] for _ in range(workers)], Counter()
        self.turn, self.errors, self.calls = 0, 0, 0

    def event(self, kind, text, **extra):
        entry = dict(turn=self.turn, kind=kind, text=text, left=self.left, **extra)
        self.events.append(entry)
        if self.log:
            self.log.write(json.dumps(entry,ensure_ascii=False)+"\n")
            self.log.flush()

    def receive(self, reply, key, write=False, subject='', question=''):
        row = self.mem.add(reply,key,write)
        row.update(subject=subject,question=question)
        self.seen.update(row["tags"])
        self.event("观察", row["id"]+" "+row["raw"], record=row)
        if row["invalid"]:
            self.event("状态更新","旧字段停止作为当前依据："+"、".join(row["invalid"]), fields=row["invalid"])
        return row

    def score(self, a, role):
        counts = [self.seen[t] for t in a.tags] or [0]
        fresh = sum(x==0 for x in counts)
        overlap = sum(x>=2 for x in counts)
        values = [a.value, a.value+5*fresh-sum(counts)*0.5, a.value+3*overlap,
                  a.value+2*overlap+2*int(a.write)]
        return values[role%4]/a.cost

    def plan(self, available, pool):
        self.left -= 1  # 每轮讨论统一计一单位
        self.event("讨论","独立选题与交叉阅读",cost=1)
        submitted = []
        for idx in range(min(self.workers,len(available))):
            ordered = sorted(available,key=lambda a:-self.score(a,idx))
            if self.free and idx:
                offset = (idx+self.turn-1) % len(ordered)
                ordered = ordered[offset:] + ordered[:offset]
            ordered = ordered[:6]
            ctx, ids = self.mem.context(ordered[0].tags,idx,self.notebooks[idx],self.limit)
            if self.free:
                ctx += "\n本轮重点对象："+ordered[0].subject+"。请提出新问题，避免重复。"
                if idx % 4 in (2,3):
                    ctx += "\n待查："+self.env.latest+" 备选解释："+str(self.env.hypotheses)
            future = pool.submit(pick,self.model,idx,self.env.goal,ctx,ordered)
            submitted.append((idx,ids,future))
        votes = {}
        for idx,ids,future in submitted:
            p = future.result()
            self.calls += int(self.model is not None)
            self.errors += int(bool(p["error"]))
            p["evidence"] = ids
            p["worker"] = idx
            self.event("提案",p["actor"]+" · "+p["question"],proposal=p)
            if not self.free or not p["error"]:
                votes.setdefault(p["key"],p)
        # 按动作代号去重，避免多人独立提到同一动作就重复收费。
        # 备选问题也进入任务池，避免全部助手聚在一个方向。
        def priority(a):
            return (int(a.key in votes), self.score(a,0)+0.25*self.score(a,2))
        choices = []
        remaining = self.left-1  # 预留一次结案审查
        for a in sorted(available,key=priority,reverse=True):
            if self.free and a.key not in votes:
                continue
            if not self.free and a.key not in votes and a.value < 3 and choices:
                continue
            if a.cost>remaining or (a.write and choices):
                continue
            p = votes.get(a.key,dict(question=a.prompt,worker=0,actor="调度补位"))
            marker = (a.subject, "".join(p["question"].split()).rstrip("？?"))
            if self.free and marker in self.asked:
                continue
            self.asked.add(marker)
            choices.append((a,p))
            remaining -= a.cost
            if a.write or len(choices)>=self.workers:
                break
        return choices

    def run(self):
        env = self.env
        self.receive(env.start(),"start")
        answer, refs, missing = self.mem.rebuild(env)
        status, stop = "未结案", "达到轮次上限"
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            while not answer and self.turn < self.rounds:
                self.turn += 1
                available = []
                for a in env.actions(dict(self.mem.facts)):
                    if a.key in self.done:
                        continue
                    if not isinstance(a.cost,int) or a.cost<1 or a.key in [b.key for b in available]:
                        raise ValueError("行动必须有唯一代号和正整数成本")
                    if a.key not in self.jobs:
                        links = [r["id"] for r in self.mem.records if set(r["tags"]) & set(a.tags)]
                        self.jobs[a.key] = dict(**asdict(a), created=self.turn, links=links,
                                               parent=[r["key"] for r in self.mem.records if r["id"] in links],
                                               state="待查")
                        self.event("新问题",a.prompt,job=a.key,links=links)
                    if a.cost+2 <= self.left:
                        available.append(a)
                if not available:
                    stop = "没有可执行的调查，或余额不足以支付讨论、行动和复核"
                    break
                batch = self.plan(available,pool)
                if not batch:
                    stop = "没有有效的新提问，已停止重复调用"
                    break
                # 先预扣整个批次，写动作必定单独运行。外部适配器默认串行。
                for a,p in batch:
                    self.left -= a.cost
                    self.jobs[a.key].update(state="执行中",asked=p["question"],actor=p["actor"])
                    self.event("行动",a.subject+" · "+p["question"],key=a.key,cost=a.cost,write=a.write)
                parallel = getattr(env,"parallel_reads",False) and all(not a.write for a,p in batch)
                futures = {a.key:pool.submit(env.perform,a,p["question"]) for a,p in batch} if parallel else {}
                for a,p in batch:
                    try:
                        reply = futures[a.key].result() if parallel else env.perform(a,p["question"])
                    except Exception as exc:
                        self.jobs[a.key]["state"]="结果未知"
                        self.event("中止","动作失败，保留流水，不自动重发："+type(exc).__name__)
                        raise
                    r = self.receive(reply,a.key,a.write,a.subject,p["question"])
                    self.notebooks[p["worker"]].append(r["id"])
                    self.jobs[a.key].update(state="已返回",result=r["id"])
                    self.done.add(a.key)
                    if not self.free:
                        answer, refs, missing = self.mem.rebuild(env)
                if self.free:
                    self.calls += 1
                    try:
                        answer, refs, missing = env.synthesize(self.model,self.mem,self.limit)
                    except Exception as e:
                        self.errors += 1
                        answer, refs, missing = None, [], ["汇总失败，不能结案"]
                        self.event("汇总异常",type(e).__name__)
                self.event("竞争解释"," / ".join(env.hypotheses))
                self.event("重评","；".join(c["text"] for c in self.mem.claims) or "暂缺可核实判断",
                           claims=self.mem.claims, missing=missing)
                if self.model and self.errors >= 2 and self.calls == self.errors:
                    stop = "连续模型调用失败，请检查模型服务。已记录规则补位。"
                    break
        if self.left:
            self.left -= 1
            self.event("复核","检查所需字段、来源和候选解释",cost=1,refs=refs)
            if answer:
                ok = len(set(refs))>=2
                stop = "通过领域证据检查" if ok else "需要至少两条记录"
                if self.model and ok:
                    material = [r["id"]+" "+r["subject"]+" "+r["question"]+" "+r["raw"][:300] for r in self.mem.records if r["id"] in refs]
                    ok, comment, error = review(self.model,env.goal,answer,material)
                    self.calls += 1
                    self.errors += int(bool(error))
                    self.event("模型复核",comment,passed=ok,error=error)
                    stop = "复核通过" if ok else "保留候选答案，模型复核未通过或不可用"
                if ok:
                    status = "已结案"
        if self.free and status=="已结案":
            status="待人工确认"
            stop="模型复核通过，未提交外部裁判"
        self.event("结束",status+" · "+stop)
        return dict(title=env.title,goal=env.goal,mode=self.model.kind if self.model else "离线规则",
                    model=self.model.name if self.model else "",calls=self.calls,errors=self.errors,
                    hypotheses=env.hypotheses,status=status,stop=stop,answer=answer,refs=refs,missing=missing,
                    initial=self.initial,left=self.left,turns=self.turn,workers=self.workers,
                    records=self.mem.records,connections=self.mem.connections,claims=self.mem.claims,
                    archive=self.mem.archive,jobs=self.jobs,events=self.events)
