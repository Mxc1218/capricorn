"""每次改变均追加一个问题快照；当前视图可由 history 重建。"""
from dataclasses import replace
from .models import Question, Status


def union(*groups):
    return tuple(dict.fromkeys(i for group in groups for i in group))


class QuestionGraph:
    def __init__(self):
        self._view = {}
        self._history = []

    @property
    def history(self):
        return tuple(self._history)

    def __getitem__(self, qid):
        return self._view[qid]

    def __iter__(self):
        return iter(tuple(self._view.values()))

    def _write(self, q):
        self._view[q.id] = q
        self._history.append(q)
        return q

    def add(self, text, cause, *, parents=(), evidence=(), entity="", budget=1,
            freedom=.5, intent=None):
        if not 0 <= freedom <= 1 or type(budget) is not int or budget < 0:
            raise ValueError("invalid allocation")
        parents = union(parents)
        for p in parents:
            if self[p].status == Status.MERGED:
                raise ValueError("reference the surviving question")
        qid = f"Q{len(self._view)+1}"
        q = Question(qid, text, cause, entity, parents, (), union(evidence),
                     budget, freedom, intent=intent)
        self._write(q)
        for p in parents:
            self._write(replace(self[p], children=union(self[p].children, [qid])))
        return q

    def _transition(self, key, status, **changes):
        q = self[key]
        if q.status == Status.MERGED:
            raise ValueError("merged question is an archive")
        if status != Status.OPEN and q.status != Status.OPEN:
            raise ValueError("question must be open")
        return self._write(replace(q, status=status, **changes))

    def suspend(self, key):
        return self._transition(key, Status.SUSPENDED)

    def prune(self, key):
        return self._transition(key, Status.PRUNED)

    def resolve(self, key):
        return self._transition(key, Status.RESOLVED)

    def reopen(self, key, *, evidence=(), extra=0):
        if type(extra) is not int or extra < 0:
            raise ValueError("invalid extra budget")
        q = self[key]
        return self._transition(key, Status.OPEN, evidence=union(q.evidence, evidence),
                                budget=q.budget+extra)

    def charge(self, key, cost):
        q = self[key]
        if q.status != Status.OPEN or type(cost) is not int or not 0 < cost <= q.budget:
            raise ValueError("cannot charge this question")
        return self._write(replace(q, budget=q.budget-cost))

    def _below(self, key):
        seen, todo = set(), [key]
        while todo:
            node = todo.pop()
            if node not in seen:
                seen.add(node)
                todo.extend(self[node].children)
        return seen

    def merge(self, keep, other):
        a, b = self[keep], self[other]
        if Status.MERGED in (a.status, b.status):
            raise ValueError("already merged")
        if other in self._below(keep) or keep in self._below(other):
            raise ValueError("merge would introduce cycle")
        if a.intent and b.intent and a.intent != b.intent:
            raise ValueError("different actions")
        for p in b.parents:
            values = union(keep if x == other else x for x in self[p].children)
            self._write(replace(self[p], children=values))
        for c in b.children:
            values = union(keep if x == other else x for x in self[c].parents)
            self._write(replace(self[c], parents=values))
        self._write(replace(b, parents=(), children=(), budget=0,
                            status=Status.MERGED, merged_into=keep))
        # 同一调查的重复提案不叠加预算。
        return self._write(replace(a, parents=union(a.parents,b.parents),
                             children=union(a.children,b.children), intent=a.intent or b.intent,
                             evidence=union(a.evidence,b.evidence), budget=max(a.budget,b.budget)))
