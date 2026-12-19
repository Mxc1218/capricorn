"""Dynamic tasks for the Fenliu runtime, backed by Capricorn's TaskStore."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .core import ensure_core, log_bridge_error

ensure_core()

from engine.runtime import Finding, Task  # noqa: E402

from agentlab.hypothesis import HypothesisStore  # noqa: E402
from agentlab.tasks import TaskStore  # noqa: E402


def _parse(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("{"):
            try:
                return json.loads(text)
            except Exception:
                return value
        return value
    return value


class CapricornTaskSource:
    """Map new findings to small follow-up tasks without losing old tNNN ids."""

    def __init__(self, workdir: Path | str, *, roles: set[str] | None = None):
        self.workdir = Path(workdir)
        self.store = TaskStore(self.workdir / "tasks.jsonl")
        self.roles = frozenset(roles or {"executor"})
        self.scheduled_hypotheses: set[str] = set()
        self._seen_findings: set[str] = set()
        self._planned: set[str] = set()
        self._analysed: set[str] = set()

    # -- task factories ------------------------------------------------------
    def new_task(self, title: str, detail: str, *, from_facts=None,
                 hypothesis: str = "", kind: str = "exploration",
                 roles: set[str] | None = None, parent: str = "") -> Task:
        from_facts = [str(x) for x in (from_facts or []) if str(x).strip()]
        old = self.store.add(title, detail, from_facts)
        payload = {
            "title": title, "detail": detail, "from_facts": from_facts,
            "hypothesis": str(hypothesis or ""), "kind": kind,
            "parent": str(parent or ""),
        }
        return Task(id=old.id, payload=payload,
                    roles=frozenset(roles) if roles is not None else self.roles)

    def initial_task(self, target: str, goal: str, label: str = "") -> Task:
        facts = self._recent_fact_ids(5)
        title = "首轮信息收集 %s%s" % (target or "目标", (" " + label) if label else "")
        detail = (
            "首轮信息收集：第一步必须调用 plan_recon，把 TCP 全端口 / UDP top ports / 默认脚本-服务版本 "
            "等拆成具体任务；在 plan_recon 成功前不要先 recall/读文件/扫描。之后按自己的发现推进。"
            "围绕目标「%s」；得到可复核结论后写入事实；提出猜想必须完整并带 basis。"
        ) % (goal or "")
        return self.new_task(title, detail, from_facts=facts, kind="initial")

    def idle_task(self) -> Task:
        """Fallback continuation when all workers are idle (producer-driven)."""
        facts = self._recent_fact_ids(5)
        return self.new_task(
            "继续调查（自动续接）",
            "所有 worker 暂时空闲；查看最新黑板事实/未结猜想，选择一个新的小步继续，或提出可验证猜想。",
            from_facts=facts, kind="continuation",
        )

    # -- generic runtime hook ------------------------------------------------
    async def discover(self, parent: Task, findings: tuple[Finding, ...]):
        try:
            return self._discover(parent, findings)
        except Exception as exc:
            log_bridge_error(self.workdir, "task_source", exc)
            raise

    def _discover(self, parent: Task, findings: tuple[Finding, ...]):
        made: list[Task] = []
        new_hypothesis_task = False
        fact_ids: list[str] = []
        for finding in findings or []:
            value = _parse(getattr(finding, "value", None))
            kind = str(getattr(finding, "kind", ""))
            if kind in ("fact", "evidence") and isinstance(value, dict) and (
                    str(getattr(finding, "key", "")) == "plan_recon" or value.get("type") == "plan"):
                made.extend(self._plan_tasks(value))
                continue
            if kind == "hypothesis":
                made_one = self._hypothesis_task(parent, value)
                if made_one is not None:
                    made.append(made_one)
                    new_hypothesis_task = True
            elif kind in ("fact", "evidence"):
                key = str(getattr(finding, "key", "") or "")
                if key.startswith("f"):
                    fact_ids.append(key)
                elif isinstance(value, dict):
                    fid = str(value.get("fact") or value.get("id") or "")
                    if fid.startswith("f"):
                        fact_ids.append(fid)
        # After a real reconnaissance task produces facts, schedule one
        # analysis task that can call plan_recon for concrete follow-ups.
        # Never do this for hypothesis tests / analysis / generic continuation.
        parent_kind = str((parent.payload or {}).get("kind") or "")
        skip = parent_kind in ("initial", "analysis", "hypothesis_test", "continuation")
        if fact_ids and not new_hypothesis_task and not skip and parent.id not in self._analysed:
            self._analysed.add(parent.id)
            facts = list(dict.fromkeys(fact_ids))[-5:]
            made.append(self.new_task(
                "分析侦察结果并规划下一步",
                "根据最新事实调用 plan_recon，提交下一步具体任务（Web/FTP/服务深入/漏洞验证等）；"
                "不要重复已完成的扫描。完成后写计划事实并结束本任务。",
                from_facts=facts, kind="analysis", parent=parent.id,
            ))
        return made

    # -- helpers -------------------------------------------------------------
    def _plan_tasks(self, value: dict) -> list[Task]:
        made: list[Task] = []
        for item in value.get("tasks") or []:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            detail = str(item.get("detail") or title).strip()
            if not title:
                continue
            token = title + "|" + detail[:120]
            if token in self._planned:
                continue
            self._planned.add(token)
            made.append(self.new_task(
                title, detail,
                from_facts=item.get("from_facts") or [],
                kind=str(item.get("kind") or "planned"),
            ))
        return made

    def _hypothesis_task(self, parent: Task, value: Any) -> Task | None:
        data = value if isinstance(value, dict) else {}
        hid = str(data.get("hypothesis_id") or data.get("id") or "")
        if not hid:
            return None
        if hid in self.scheduled_hypotheses:
            return None
        store = HypothesisStore(self.workdir / "hypotheses.jsonl")
        h = store.get(hid)
        if h is None or h.status not in ("proposed", "running", "inconclusive"):
            return None
        self.scheduled_hypotheses.add(hid)
        title = "验证 %s：%s" % (h.id, h.claim[:80])
        plan = str((h.action or {}).get("plan") or "")
        detail = "%s\n成功：%s\n停止：%s" % (
            plan, h.success_criteria, "; ".join(h.kill_criteria or []))
        return self.new_task(
            title, detail, from_facts=h.basis, hypothesis=hid,
            kind="hypothesis_test", parent=parent.id,
            roles=set(parent.roles) if parent.roles is not None else None,
        )

    def _recent_fact_ids(self, limit: int = 5) -> list[str]:
        try:
            lines = (self.workdir / "board.jsonl").read_text(
                encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        ids = []
        for line in lines[-limit:]:
            try:
                fact = json.loads(line)
            except Exception:
                continue
            if fact.get("id"):
                ids.append(str(fact["id"]))
        return ids
