"""共享推理图 —— 比赛版推理树的数据层。

比赛版推理树（/）读的就是这张图：

- 事实节点 board.jsonl：id / kind / content / refs / evidence_status / produced_by
- 意图节点 tasks.jsonl：id / title / detail / status / worker / from_facts / produced
- 边：事实 refs -> 事实（trigger）、意图 from_facts -> 意图（trigger）、
  意图 -> produced 事实（produce）

独立 agent 之间不通过私聊消息交流，只通过这张图：
读图 -> 自己认领意图 -> 执行 -> 写事实（带 refs）-> 收尾意图。
没有 planner，也没有人派活。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from .board import Board
from .tasks import TaskStore


def _one_line(text, width: int = 160) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= width else s[:width] + "…"


class ReasoningGraph:
    def __init__(self, workdir: Path | str, target: str = "", goal: str = "",
                 lease_ttl: float = 120.0):
        self.workdir = Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.board = Board(self.workdir / "board.jsonl")
        self.store = TaskStore(self.workdir / "tasks.jsonl")
        self.target = target
        self.goal = goal
        self._lock = threading.RLock()
        # 每个 agent 上一次读图时的版本；认领要求“读过后图没变”，
        # 防止两个 agent 同时基于同一份旧快照认领同一件事（乐观锁）。
        self._seen: dict[str, str] = {}
        # 图的“决策事务锁”：一个 agent 从读图、想方向到把意图写进图，这段独占。
        # 想读图认领的新方向的人要等上一个写意图的人释放（或租约超时）。
        self._cond = threading.Condition(self._lock)
        self._lease_owner = ""
        self._lease_since = 0.0
        self.lease_ttl = float(lease_ttl)

    # -- 决策事务锁 -----------------------------------------------------------
    def acquire_turn(self, agent: str, timeout: float | None = None) -> bool:
        """等上一个正在“读图→想方向→写意图”的人结束，然后独占这段事务。"""
        deadline = None if timeout is None else time.time() + timeout
        with self._cond:
            while True:
                owner = self._lease_owner
                expired = bool(owner) and (time.time() - self._lease_since) > self.lease_ttl
                if not owner or owner == agent or expired:
                    self._lease_owner = agent
                    self._lease_since = time.time()
                    return True
                if deadline is not None:
                    remaining = deadline - time.time()
                    if remaining <= 0:
                        return False
                    self._cond.wait(timeout=min(remaining, 1.0))
                else:
                    self._cond.wait(timeout=1.0)

    def release_turn(self, agent: str) -> bool:
        with self._cond:
            if self._lease_owner == agent:
                self._lease_owner = ""
                self._cond.notify_all()
                return True
            return False

    def turn_owner(self) -> str:
        with self._cond:
            if self._lease_owner and (time.time() - self._lease_since) > self.lease_ttl:
                self._lease_owner = ""
                self._cond.notify_all()
            return self._lease_owner

    # -- 版本 / 读图 ---------------------------------------------------------
    def revision(self) -> str:
        tasks = self.store.all()
        updated = max([t.updated for t in tasks] or [0.0])
        return "f%d:t%d:%.6f" % (len(self.board.all()), len(tasks), updated)

    def read_snapshot(self, agent: str, fact_limit: int = 80,
                      task_limit: int = 60, result_width: int = 160) -> str:
        """返回当前图快照，并把 agent 的已读版本钉在生成快照之前。"""
        with self._lock:
            rev = self.revision()
            text = self.snapshot_text(fact_limit=fact_limit, task_limit=task_limit,
                                      result_width=result_width)
            self._seen[agent] = rev
            return text
    def snapshot_text(self, fact_limit: int = 80, task_limit: int = 60,
                      result_width: int = 160) -> str:
        facts = self.board.all()
        lines = ["## 事实节点（共 %d 条）" % len(facts)]
        lines.append(self.board.render(limit=fact_limit) if facts else "(空)")
        tasks = self.store.all()
        lines.append("")
        lines.append("## 意图节点（共 %d 条；worker 表示谁在跑）" % len(tasks))
        if not tasks:
            lines.append("(空)")
        else:
            for t in tasks[-task_limit:]:
                src = (" ←" + ",".join(t.from_facts)) if t.from_facts else ""
                out = (" →" + ",".join(t.produced)) if t.produced else ""
                res = (" | " + _one_line(t.result, result_width)) if t.result else ""
                lines.append("- %s [%s] worker=%s%s%s %s%s" % (
                    t.id, t.status, t.worker or "-", src, out,
                    _one_line(t.title, 100), res))
        return "\n".join(lines)

    def active_intent(self, agent: str):
        for t in self.store.all():
            if t.worker == agent and not t.ended_at and t.status in ("pending", "running"):
                return t
        return None

    def active_intent_id(self, agent: str) -> str:
        t = self.active_intent(agent)
        return t.id if t else ""

    def counts(self) -> dict:
        return {"facts": len(self.board.all()), "intents": len(self.store.all())}

    # -- 认领 / 收尾 ---------------------------------------------------------
    def claim_intent(self, agent: str, title: str, detail: str = "",
                     from_facts=None) -> dict:
        title = str(title or "").strip()
        if not title:
            return {"ok": False, "error": "title 不能为空"}
        if isinstance(from_facts, str):
            from_facts = [x.strip() for x in from_facts.split(",") if x.strip()]
        from_facts = [str(x).strip() for x in (from_facts or []) if str(x).strip()]
        with self._lock:
            known = {f.id for f in self.board.all()}
            bad = [x for x in from_facts if x not in known]
            if bad:
                return {"ok": False, "error": "unknown from_facts: " + ",".join(bad),
                        "known_facts": sorted(known)[-10:]}
            active = self.active_intent(agent)
            if active:
                return {"ok": False, "error": "你还有未收尾的意图 %s，先 graph_close_intent" % active.id,
                        "active_intent": active.id}
            current = self.revision()
            if self._seen.get(agent) != current:
                return {"ok": False, "stale": True,
                        "error": "推理图在你上次读图之后有更新（别人可能刚认领了意图或写了事实）。"
                                 "先 graph_read 看最新图，确认不和别人重复再认领。",
                        "running_intents": [{"id": x.id, "worker": x.worker,
                                             "title": _one_line(x.title, 80)}
                                            for x in self.store.all()
                                            if not x.ended_at
                                            and x.status in ("pending", "running")]}
            running = [{"id": x.id, "worker": x.worker, "title": _one_line(x.title, 80)}
                       for x in self.store.all()
                       if not x.ended_at and x.status in ("pending", "running")
                       and x.worker != agent]
            t = self.store.add(title, detail or title, from_facts)
            t.worker = agent
            t.status = "running"
            t.started_at = time.time()
            self.store.update(t)
            # 意图写进图 = 决策事务完成，放行下一个等锁的 agent 来读图。
            self.release_turn(agent)
            return {"ok": True, "intent": t.id, "worker": agent, "title": title,
                    "from_facts": t.from_facts, "running_intents": running}

    def close_intent(self, agent: str, intent_id: str, result: str = "",
                     verdict: str = "", status: str = "done") -> dict:
        intent_id = str(intent_id or "").strip()
        with self._lock:
            t = self.store.get(intent_id)
            if not t:
                return {"ok": False, "error": "没有这条意图: " + intent_id}
            if t.worker and t.worker != agent:
                return {"ok": False, "error": "意图 %s 属于 %s，不能由 %s 收尾" % (
                    intent_id, t.worker, agent)}
            if t.ended_at:
                return {"ok": True, "intent": t.id, "already_closed": True,
                        "status": t.status, "produced": t.produced}
            produced = [f.id for f in self.board.all() if f.produced_by == intent_id]
            t.produced = produced
            t.status = status if status in ("done", "failed") else "done"
            text = str(result or t.result or "")
            if verdict:
                text = (text + " [verdict=%s]" % verdict).strip()
            t.result = _one_line(text, 4000)
            t.ended_at = time.time()
            self.store.update(t)
            return {"ok": True, "intent": t.id, "status": t.status,
                    "produced": produced, "seconds": round(t.ended_at - (t.started_at or t.ended_at), 1)}

    def close_open_intents(self, reason: str = "进程结束仍未收尾") -> int:
        closed = 0
        with self._lock:
            for t in self.store.all():
                if not t.ended_at and t.status in ("pending", "running"):
                    t.status = "failed"
                    t.result = t.result or reason
                    t.ended_at = time.time()
                    t.produced = [f.id for f in self.board.all() if f.produced_by == t.id]
                    self.store.update(t)
                    closed += 1
        return closed
