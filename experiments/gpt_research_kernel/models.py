"""不可变的值对象。Atom 的三个值都是字符串，避免把可变环境对象写入日志。"""
from dataclasses import dataclass
from enum import Enum


@dataclass(frozen=True, order=True)
class Atom:
    subject: str
    predicate: str
    value: str

    @property
    def slot(self):
        return (self.subject, self.predicate)


@dataclass(frozen=True)
class Intent:
    verb: str
    target: str = ""
    item: str = ""


@dataclass(frozen=True)
class Action:
    intent: Intent
    before: int
    after: int
    changes: tuple[tuple[str, str], ...] = ()
    cost: int = 1

    def __post_init__(self):
        object.__setattr__(self, "changes", tuple(tuple(x) for x in self.changes))
        if type(self.cost) is not int or self.cost < 1:
            raise ValueError("invalid cost")
        if self.before < 0 or self.after != self.before + int(bool(self.changes)):
            raise ValueError("state transition must match side effects")
        if any(len(x) != 2 or not all(isinstance(y, str) for y in x) for x in self.changes):
            raise ValueError("invalid changed slot")


@dataclass(frozen=True)
class Observation:
    id: str
    raw: str
    branch: str
    version: int
    tick: int
    action: Action


@dataclass(frozen=True)
class Fact:
    id: str
    atom: Atom
    version: int
    tick: int
    origin: str = ""
    depends_on: tuple[str, ...] = ()


class Cause(str, Enum):
    UNCERTAIN = "state_uncertainty"
    CONFLICT = "hypothesis_conflict"
    DEVIATION = "prediction_deviation"
    UNEXPLAINED = "unexplained_observation"


class Status(str, Enum):
    OPEN = "open"
    SUSPENDED = "suspended"
    RESOLVED = "resolved"
    PRUNED = "pruned"
    MERGED = "merged"


@dataclass(frozen=True)
class Question:
    id: str
    text: str
    cause: Cause
    entity: str = ""
    parents: tuple[str, ...] = ()
    children: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()
    budget: int = 1
    freedom: float = 0.5
    status: Status = Status.OPEN
    merged_into: str = ""
    intent: Intent | None = None


@dataclass(frozen=True)
class Hypothesis:
    id: str
    claim: Atom
    support: tuple[str, ...]
    conflicts: tuple[str, ...] = ()
    assumptions: tuple[Atom, ...] = ()
    predictions: tuple[Atom, ...] = ()
    kill_criteria: tuple[Atom, ...] = ()
