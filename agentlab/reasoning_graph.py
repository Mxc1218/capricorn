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

import re
import threading
import time
from pathlib import Path

from .board import Board
from .hypothesis import ExpectedObservation, Hypothesis, HypothesisStore, VALID_STATUS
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
        self.hypotheses = HypothesisStore(self.workdir / "hypotheses.jsonl")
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
        hyps = self.hypotheses.all()
        updated = max([t.updated for t in tasks] + [h.updated for h in hyps] or [0.0])
        return "f%d:t%d:h%d:%.6f" % (len(self.board.all()), len(tasks), len(hyps), updated)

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
        hyps = self.hypotheses.all()
        active = [h for h in hyps if h.status in ("proposed", "running", "inconclusive")]
        closed = [h for h in hyps if h.status not in ("proposed", "running", "inconclusive")]
        lines = []
        lines.append("## 猜想节点（共 %d 条；未结 %d 条）" % (len(hyps), len(active)))
        if not hyps:
            lines.append("(空)")
        else:
            for h in active:
                exp = h.expected
                plan = str((h.action or {}).get("plan") or "")
                kill = "；".join(h.kill_criteria or [])
                lines.append("- %s [%s] %s | %s | basis=%s | consumer=%s | owner=%s | expected=%s:%s@%ss | test=%s | kill=%s" % (
                    h.id, h.status, h.klass or "-", _one_line(h.claim, 140),
                    ",".join(h.basis) or "-", _one_line(h.consumer, 40) or "-",
                    h.owner or "-", exp.channel or "-", _one_line(exp.match, 60) or "-",
                    int(exp.window_s or 0), _one_line(plan, 120) or "-",
                    _one_line(kill, 100) or "-"))
            if closed:
                lines.append("（已结/放弃 %d 条，显示最近 %d 条）" % (len(closed), min(10, len(closed))))
                for h in closed[-10:]:
                    lines.append("- %s [%s] %s | %s | evidence=%s | result=%s" % (
                        h.id, h.status, h.klass or "-", _one_line(h.claim, 90),
                        ",".join(h.evidence) or "-", _one_line(h.result, 100) or "-"))
        lines.append("")
        lines.append("## 事实节点（共 %d 条）" % len(facts))
        lines.append(self.board.render(limit=fact_limit) if facts else "(空)")
        tasks = self.store.all()
        # 2026-12-18：新 run 已去掉意图；旧 run/归档仍有 tasks，兼容展示。
        if tasks:
            lines.append("")
            lines.append("## 意图节点（旧数据，共 %d 条；worker 表示谁在跑）" % len(tasks))
            for t in tasks[-task_limit:]:
                src = (" ←" + ",".join(t.from_facts)) if t.from_facts else ""
                out = (" →" + ",".join(t.produced)) if t.produced else ""
                res = (" | " + _one_line(t.result, result_width)) if t.result else ""
                lines.append("- %s [%s] worker=%s%s%s %s%s" % (
                    t.id, t.status, t.worker or "-", src, out,
                    _one_line(t.title, 100), res))
        return "\n".join(lines)

    def active_hypothesis(self, agent: str):
        """当前 agent 正在验证的猜想（本轮）。新模型一轮只认领一条猜想。"""
        for h in self.hypotheses.all():
            if h.status == "running" and h.owner == agent:
                return h
        return None

    def active_hypothesis_id(self, agent: str) -> str:
        h = self.active_hypothesis(agent)
        return h.id if h else ""

    def claim_hypothesis(self, agent: str, hypothesis_id: str) -> dict:
        """认领一条未结猜想，开始本轮；该猜想标 running、owner=agent。"""
        hid = str(hypothesis_id or "").strip()
        if not hid:
            return {"ok": False, "error": "hypothesis_id 不能为空"}
        with self._lock:
            h = self.hypotheses.get(hid)
            if not h:
                return {"ok": False, "error": "没有这条猜想: " + hid,
                        "known": [x.id for x in self.hypotheses.all()][-10:]}
            if h.status in ("confirmed", "rejected", "dropped"):
                return {"ok": False,
                        "error": "猜想 %s 已是 %s（已结），不再认领；有新方向请写新猜想。" % (
                            h.id, h.status),
                        "hypothesis": h.id, "status": h.status}
            active = self.active_hypothesis(agent)
            if active and active.id != h.id:
                return {"ok": False,
                        "error": "你还有正在验证的猜想 %s；先把它更新为 confirmed/rejected/inconclusive/dropped 再开始下一轮"
                                 % active.id,
                        "active_hypothesis": active.id}
            if h.status == "running" and h.owner and h.owner != agent:
                return {"ok": False,
                        "error": "猜想 %s 正由 %s 验证，不要重复认领。" % (h.id, h.owner),
                        "hypothesis": h.id, "owner": h.owner}
            current = self.revision()
            if self._seen.get(agent) != current:
                return {"ok": False, "stale": True,
                        "error": "推理图在你上次读图之后有更新。先 graph_read 看最新图，确认不和别人重复再认领。",
                        "running_hypotheses": [{"id": x.id, "owner": x.owner,
                                                "claim": _one_line(x.claim, 80)}
                                               for x in self.hypotheses.all()
                                               if x.status == "running"]}
            h.status = "running"
            h.owner = agent
            h.updated = time.time()
            try:
                self.hypotheses.update(h)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            # 认领写进图 = 决策完成，放行下一个等锁的 agent。
            self.release_turn(agent)
            self._seen[agent] = self.revision()
            return {"ok": True, "hypothesis": h.id, "status": h.status,
                    "claim": _one_line(h.claim, 160),
                    "running_hypotheses": [{"id": x.id, "owner": x.owner,
                                            "claim": _one_line(x.claim, 80)}
                                           for x in self.hypotheses.all()
                                           if x.status == "running" and x.owner != agent]}

    def active_intent(self, agent: str):
        for t in self.store.all():
            if t.worker == agent and not t.ended_at and t.status in ("pending", "running"):
                return t
        return None

    def active_intent_id(self, agent: str) -> str:
        t = self.active_intent(agent)
        return t.id if t else ""

    def counts(self) -> dict:
        hyps = self.hypotheses.all()
        return {"facts": len(self.board.all()), "intents": len(self.store.all()),
                "hypotheses": len(hyps),
                "open_hypotheses": len([h for h in hyps if h.status in ("proposed", "running", "inconclusive")])}

    # -- 猜想（2026-12-17 接入）----------------------------------------------
    @staticmethod
    def _norm_claim(text: str) -> str:
        return re.sub(r"[\s\W_]+", "", str(text or ""), flags=re.UNICODE).lower()

    def propose_hypothesis(self, agent: str, claim: str, klass: str = "other",
                           basis=None, consumer: str = "", test_plan: str = "",
                           expected_channel: str = "", expected_match: str = "",
                           window_s: int = 0, confidence: float = 0.5,
                           success_criteria: str = "", kill_criteria=None,
                           preconditions=None, target: str = "") -> dict:
        """把一条猜想正式立进推理图。所有想到的漏洞类/入口/消费者链都落在这里。"""
        claim = str(claim or "").strip()
        if not claim:
            return {"ok": False, "error": "claim 不能为空（一句话可证伪的断言）"}
        if isinstance(basis, str):
            basis = [x.strip() for x in basis.split(",") if x.strip()]
        basis = [str(x).strip() for x in (basis or []) if str(x).strip()]
        if not basis:
            return {"ok": False, "error": "basis 不能为空：请填至少 1 条依据事实 id（如 f008）"}
        if isinstance(kill_criteria, str):
            kill_criteria = [x.strip() for x in re.split(r"[;；\n]+", kill_criteria) if x.strip()]
        kill_criteria = [str(x).strip() for x in (kill_criteria or []) if str(x).strip()]
        if isinstance(preconditions, str):
            preconditions = [x.strip() for x in preconditions.split(",") if x.strip()]
        preconditions = [str(x).strip() for x in (preconditions or []) if str(x).strip()]
        try:
            window_s = int(window_s or 0)
            confidence = float(confidence if confidence is not None else 0.5)
        except (TypeError, ValueError):
            return {"ok": False, "error": "window_s 需为整数、confidence 需为 0..1 的数"}
        consumer = str(consumer or "").strip()
        test_plan = str(test_plan or "").strip()
        expected_channel = str(expected_channel or "").strip()
        expected_match = str(expected_match or "").strip()
        success_criteria = str(success_criteria or "").strip()
        missing = []
        if not consumer:
            missing.append("consumer（谁/什么会观察这个输入）")
        if not test_plan:
            missing.append("test_plan（有界的验证动作）")
        if not expected_channel:
            missing.append("expected_channel（预期观察渠道）")
        if not expected_match:
            missing.append("expected_match（预期命中特征）")
        if not success_criteria:
            missing.append("success_criteria（成功判据）")
        if not kill_criteria:
            missing.append("kill_criteria（否证/停止条件）")
        if missing:
            return {"ok": False, "error": "猜想不完整，缺: " + "；".join(missing)}
        with self._lock:
            known = {f.id for f in self.board.all()}
            bad = [x for x in basis if x not in known]
            if bad:
                return {"ok": False, "error": "unknown basis facts: " + ",".join(bad),
                        "known_facts": sorted(known)[-10:]}
            current = self.revision()
            seen = self._seen.get(agent)
            claim_norm = self._norm_claim(claim)
            for h in self.hypotheses.all():
                if h.status in ("proposed", "running", "inconclusive") and self._norm_claim(h.claim) == claim_norm:
                    return {"ok": False,
                            "error": "已有同题猜想 %s（%s）。不要重复 propose；直接认领/更新它，或换一个不同 claim。"
                                     % (h.id, h.status),
                            "existing": h.id, "existing_status": h.status}
            h = Hypothesis(
                id=self.hypotheses.next_id(),
                target=str(target or self.target or ""),
                klass=str(klass or "other"),
                claim=claim,
                action={"plan": test_plan},
                consumer=consumer,
                expected=ExpectedObservation(channel=expected_channel, match=expected_match,
                                             window_s=window_s, confidence=confidence),
                success_criteria=success_criteria,
                kill_criteria=kill_criteria,
                preconditions=preconditions,
                cost={},
                confidence=confidence,
                status="proposed",
                evidence=[],
                basis=basis,
                proposed_by=agent,
                owner="",
                tasks=[],
                result="",
            )
            errors = h.validate()
            if errors:
                return {"ok": False, "error": "猜想不完整: " + "; ".join(errors)}
            try:
                self.hypotheses.add(h)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            if seen == current:
                self._seen[agent] = self.revision()
            return {"ok": True, "hypothesis": h.id, "status": h.status,
                    "claim": _one_line(h.claim, 160)}

    def update_hypothesis(self, agent: str, hypothesis_id: str, status: str,
                          evidence="", note: str = "") -> dict:
        hid = str(hypothesis_id or "").strip()
        status = str(status or "").strip()
        if status not in VALID_STATUS:
            return {"ok": False, "error": "status 只能是: " + "/".join(sorted(VALID_STATUS))}
        if isinstance(evidence, str):
            evidence = [x.strip() for x in evidence.split(",") if x.strip()]
        evidence = [str(x).strip() for x in (evidence or []) if str(x).strip()]
        note = str(note or "").strip()
        with self._lock:
            h = self.hypotheses.get(hid)
            if not h:
                return {"ok": False, "error": "没有这条猜想: " + hid,
                        "known": [x.id for x in self.hypotheses.all()][-10:]}
            if h.status in ("confirmed", "rejected", "dropped") and status != h.status:
                return {"ok": False,
                        "error": "猜想 %s 已是 %s（已结），不能再改；有新证据请提一条新猜想。" % (h.id, h.status),
                        "hypothesis": h.id, "status": h.status}
            known = {f.id for f in self.board.all()}
            bad = [x for x in evidence if x not in known]
            if bad:
                return {"ok": False, "error": "unknown evidence facts: " + ",".join(bad),
                        "known_facts": sorted(known)[-10:]}
            if status == "dropped" and not note:
                return {"ok": False, "error": "dropped 必须写 note（为什么不测/放弃）"}
            if status in ("confirmed", "rejected", "inconclusive") and not evidence and not note:
                return {"ok": False,
                        "error": "%s 需要至少一条 evidence（事实 id）或 note 说明" % status}
            before = self.revision()
            seen = self._seen.get(agent)
            h.status = status
            if not h.owner:
                h.owner = agent
            for ev in evidence:
                if ev not in h.evidence:
                    h.evidence.append(ev)
            if note:
                h.result = _one_line(note, 1200)
            try:
                self.hypotheses.update(h)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            if seen == before:
                self._seen[agent] = self.revision()
            return {"ok": True, "hypothesis": h.id, "status": h.status,
                    "evidence": list(h.evidence), "owner": h.owner}

    # -- 认领 / 收尾 ---------------------------------------------------------
    def claim_intent(self, agent: str, title: str, detail: str = "",
                     from_facts=None, hypothesis: str = "") -> dict:
        title = str(title or "").strip()
        if not title:
            return {"ok": False, "error": "title 不能为空"}
        if isinstance(from_facts, str):
            from_facts = [x.strip() for x in from_facts.split(",") if x.strip()]
        from_facts = [str(x).strip() for x in (from_facts or []) if str(x).strip()]
        if isinstance(hypothesis, (list, tuple)):
            hypothesis = next((str(x).strip() for x in hypothesis if str(x).strip()), "")
        hid = str(hypothesis or "").strip()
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
                        "error": "推理图在你上次读图之后有更新（别人可能刚认领了意图、写了事实或改了猜想）。"
                                 "先 graph_read 看最新图，确认不和别人重复再认领。",
                        "running_intents": [{"id": x.id, "worker": x.worker,
                                             "title": _one_line(x.title, 80)}
                                            for x in self.store.all()
                                            if not x.ended_at
                                            and x.status in ("pending", "running")]}
            h = None
            if hid:
                h = self.hypotheses.get(hid)
                if not h:
                    return {"ok": False, "error": "没有这条猜想: " + hid,
                            "known": [x.id for x in self.hypotheses.all()][-10:]}
                if h.status in ("confirmed", "rejected", "dropped"):
                    return {"ok": False,
                            "error": "猜想 %s 已是 %s（已结），不再认领；有新方向请 propose 新猜想。"
                                     % (h.id, h.status),
                            "hypothesis": h.id, "status": h.status}
                for tid in h.tasks:
                    t = self.store.get(tid)
                    if (t and not t.ended_at and t.status in ("pending", "running")
                            and t.worker and t.worker != agent):
                        return {"ok": False,
                                "error": "猜想 %s 正由 %s 测试（%s），不要重复认领。" % (h.id, t.worker, tid),
                                "hypothesis": h.id, "owner": t.worker}
            running = [{"id": x.id, "worker": x.worker, "title": _one_line(x.title, 80)}
                       for x in self.store.all()
                       if not x.ended_at and x.status in ("pending", "running")
                       and x.worker != agent]
            t = self.store.add(title, detail or title, from_facts)
            t.worker = agent
            t.status = "running"
            t.started_at = time.time()
            self.store.update(t)
            if h is not None:
                h.tasks = list(h.tasks) + [t.id]
                h.owner = agent
                if h.status in ("proposed", "inconclusive"):
                    h.status = "running"
                self.hypotheses.update(h)
            # 意图写进图 = 决策事务完成，放行下一个等锁的 agent 来读图。
            self.release_turn(agent)
            self._seen[agent] = self.revision()
            out = {"ok": True, "intent": t.id, "worker": agent, "title": title,
                   "from_facts": t.from_facts, "running_intents": running}
            if h is not None:
                out["hypothesis"] = h.id
                out["hypothesis_status"] = h.status
            return out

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
