"""限制可见事实数。优先保留反证和直接证据，再平衡关系、时效、依赖与覆盖。"""
from collections import Counter
from dataclasses import dataclass
from .models import Fact


@dataclass(frozen=True)
class Selection:
    fact: Fact
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class Context:
    selected: tuple[Selection, ...]
    coverage: dict

    @property
    def facts(self):
        return tuple(x.fact for x in self.selected)


class ContextBuilder:
    def __init__(self):
        self.seen = Counter()

    def build(self, store, question, limit=10, hypothesis=None):
        if limit < 0:
            raise ValueError("invalid window")
        live = store.current()
        ids = set(question.evidence)
        conflict, kills = set(), set()
        if hypothesis:
            ids.update(hypothesis.support)
            conflict.update(hypothesis.conflicts)
            kills.update(hypothesis.kill_criteria)
        deps, todo = set(), list(ids | conflict)
        while todo:
            f = store.fact(todo.pop())
            for p in f.depends_on:
                if p not in deps:
                    deps.add(p)
                    todo.append(p)
        focus = {question.entity} if question.entity else set()
        for f in live:
            if f.id in ids or f.atom.subject == question.entity:
                focus.update((f.atom.subject, f.atom.value))
        # 同一实体可能有大量属性。显式引用优先于泛泛的实体重合。
        # 若值可跨来源连接两个实体，给另一端保留位置。
        join_values = {f.atom.value for f in live if f.id in ids}
        anchors = {f.atom.subject for f in live if f.id in ids}
        low = min((self.seen[f.id] for f in live), default=0)
        newest = len(store.observations)
        candidates = []
        for f in live:
            a = f.atom
            reasons = []
            if f.id in conflict or a in kills:
                reasons.append("counterevidence")
            if f.id in ids:
                reasons.append("direct")
            if f.id in deps:
                reasons.append("dependency")
            if a.subject in focus or a.value in focus:
                reasons.append("relation")
            if newest - f.tick <= 1:
                reasons.append("recent")
            if self.seen[f.id] == low:
                reasons.append("low_coverage")
            candidates.append(Selection(f,tuple(reasons)))
        def join(x):
            return x.fact.atom.value in join_values and x.fact.atom.subject not in anchors

        weights = dict(counterevidence=200, direct=80, dependency=25, relation=10,
                       recent=3, low_coverage=2)
        candidates.sort(key=lambda x: (-sum(weights[r] for r in x.reasons)-35*join(x),
                                       self.seen[x.fact.id], -x.fact.tick, x.fact.id))
        chosen = []
        # 有限窗口先容纳反证、明确引用及跨实体的联结，再按信号轮选。
        for x in candidates:
            if len(chosen) < limit and (join(x) or set(x.reasons) & {"counterevidence","direct"}):
                chosen.append(x)
        for reason in ("dependency","relation","recent","low_coverage"):
            if len(chosen)>=limit:
                break
            if any(reason in item.reasons for item in chosen):
                continue
            item = next((x for x in candidates if reason in x.reasons),None)
            if item:
                chosen.append(item)
        for x in candidates:
            if len(chosen)>=limit:
                break
            if x.reasons and x not in chosen:
                chosen.append(x)
        self.seen.update(item.fact.id for item in chosen)
        coverage = {"selected":len(chosen), "available":len(live),
                    "fraction":len(chosen)/len(live) if live else 0,
                    "ever_read":sum(self.seen[f.id]>0 for f in live),
                    "joined_ids":[x.fact.id for x in chosen if join(x)],
                    "by_reason":{r:sum(r in x.reasons for x in chosen) for r in weights},
                    "branches":sorted({store.observations[int(x.fact.origin[1:])-1].branch
                                       for x in chosen if x.fact.origin})}
        return Context(tuple(chosen),coverage)
