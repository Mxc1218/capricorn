"""原始日志只追加。撤销通过失效事件表达，保留按版本回看的能力。"""
import json
from .models import Action, Atom, Fact, Observation


class WorldStore:
    def __init__(self):
        self._obs = []
        self._facts = {}
        self._expired = {}
        self._hypotheses = []
        self._version = 0

    @property
    def version(self):
        return self._version

    @property
    def observations(self):
        return tuple(self._obs)

    @property
    def actions(self):
        return tuple(o.action for o in self._obs)

    @property
    def facts(self):
        return tuple(self._facts.values())

    @property
    def hypotheses(self):
        return tuple(self._hypotheses)

    @property
    def invalidations(self):
        return tuple(self._expired.items())

    def fact(self, fid):
        return self._facts[fid]

    def stale(self, fid, at=None):
        at = self.version if at is None else at
        f = self.fact(fid)
        return f.version > at or self._expired.get(fid, at + 1) <= at

    def current(self, at=None):
        if at is not None and not 0 <= at <= self.version:
            raise ValueError("invalid version")
        return tuple(f for f in self.facts if not self.stale(f.id, at))

    def entities(self, at=None):
        return frozenset(f.atom.subject for f in self.current(at))

    def observation_status(self, oid):
        if not any(o.id == oid for o in self._obs):
            raise KeyError(oid)
        states = {self.stale(f.id) for f in self.facts if f.origin == oid}
        return "partial" if len(states) == 2 else "stale" if True in states else "current"

    def _insert(self, atom, origin="", deps=()):
        fid = f"F{len(self._facts)+1}"
        fact = Fact(fid, atom, self.version, len(self._obs), origin, tuple(deps))
        self._facts[fid] = fact
        return fact

    def record(self, action: Action, raw: str, branch=""):
        if action.before != self.version:
            raise ValueError("stale action")
        if not isinstance(raw, str) or not isinstance(branch, str):
            raise TypeError("expected immutable text")
        # 先完整解析，错误输入不留下半条记录。
        triples = json.loads(raw)["facts"]
        if not isinstance(triples, list) or any(
            not isinstance(row, list) or len(row) != 3 or
            not all(isinstance(x, str) and x for x in row) for row in triples
        ):
            raise ValueError("bad observation")
        atoms = [Atom(*row) for row in triples]
        tick = len(self._obs) + 1
        obs = Observation(f"O{tick}", raw, branch, action.after, tick, action)
        # 推断只能引用过去的节点，插入顺序就是拓扑序。一次扫描可传播任意深度。
        if action.changes:
            for f in self.facts:
                if f.id in self._expired:
                    continue
                if f.atom.slot in action.changes or any(d in self._expired for d in f.depends_on):
                    self._expired[f.id] = action.after
        self._obs.append(obs)
        self._version = action.after
        return tuple(self._insert(a, obs.id) for a in atoms)

    def derive(self, atom, parents):
        ids = tuple(dict.fromkeys(parents))
        if not ids or any(self.stale(i) for i in ids):
            raise ValueError("no current basis")
        return self._insert(atom, deps=ids)

    def sources(self, fid):
        pending, seen, result = [fid], set(), set()
        while pending:
            key = pending.pop()
            if key in seen:
                continue
            seen.add(key)
            fact = self.fact(key)
            if fact.origin:
                result.add(fact.origin)
            pending.extend(fact.depends_on)
        return frozenset(result)

    def propose(self, h):
        if any(x.id == h.id for x in self._hypotheses):
            raise ValueError("hypothesis id already used")
        if any(self.stale(i) for i in h.support + h.conflicts):
            raise ValueError("stale grounds")
        self._hypotheses.append(h)
