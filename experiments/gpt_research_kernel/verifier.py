"""无会话、无环境访问、无对话历史。只做可观察命题的验证。"""
from dataclasses import dataclass
from .models import Atom, Hypothesis


@dataclass(frozen=True)
class Packet:
    claim: Atom
    support: tuple[Atom, ...]
    assumptions: tuple[Atom, ...]
    predictions: tuple[Atom, ...]
    kill_criteria: tuple[Atom, ...]


def project(store, h: Hypothesis):
    # 仅交付当前、直接观察到的原子。不能让推断为自己作证。
    # 查询全部相关槽位，不能通过省略 conflicts 隐藏负面观察。
    relevant = (h.claim,) + h.assumptions + h.predictions + h.kill_criteria
    slots = {a.slot for a in relevant}
    support = tuple(f.atom for f in store.current() if f.origin and f.atom.slot in slots)
    return Packet(h.claim, support, h.assumptions, h.predictions, h.kill_criteria)


class Verifier:
    __slots__ = ()

    def verify(self, packet: Packet):
        evidence = set(packet.support)
        if any(k in evidence for k in packet.kill_criteria):
            return "refuted"
        tests = (packet.claim,) + packet.assumptions + packet.predictions
        # 缺失不等于取反。拒绝把推断、共识或部分满足当作观测。
        if not all(t in evidence for t in tests):
            return "inconclusive"
        return "supported"
