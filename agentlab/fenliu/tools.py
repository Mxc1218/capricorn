"""Tool adapter for the Capricorn work directory.

Only metadata, permissions and generic tool protocol are adapted here.  Real
Capricorn tools are expected to be replaced/extended as the bridge grows.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Any

from .core import ensure_core, log_bridge_error

ensure_core()

from engine.runtime import Capability, Finding, Observation, RolePolicy  # noqa: E402

from agentlab.board import Board  # noqa: E402
from agentlab.tools import Tool as CapricornTool  # noqa: E402
from agentlab.tools import board_registry  # noqa: E402
from .evidence import EvidenceStore  # noqa: E402

ROLES = ("researcher", "executor", "verifier")


def _target_of(workdir: Path) -> str:
    try:
        data = json.loads((workdir / "run.json").read_text(encoding="utf-8"))
        if data.get("target"):
            return str(data["target"])
    except Exception:
        pass
    try:
        data = json.loads((workdir / "target.json").read_text(encoding="utf-8"))
        return str(data.get("target") or "")
    except Exception:
        return ""


def _clean_arguments(parameters: dict, arguments: dict[str, Any]) -> dict[str, Any]:
    props = (parameters or {}).get("properties") or {}
    if not isinstance(arguments, dict):
        return {}
    if not props:
        return dict(arguments)
    return {k: v for k, v in arguments.items() if k in props}


class CapricornToolAdapter:
    """Adapt a synchronous Capricorn tool to the async generic Tool protocol."""

    def __init__(self, tool: CapricornTool, risk: str, workdir: Path | None = None):
        self.name = tool.name
        self.description = tool.description
        self.parameters = tool.parameters
        self.risk = risk
        self.allowed_roles = frozenset(ROLES)
        self.capability = (Capability.INVESTIGATE.value if risk == "read"
                           else Capability.EXECUTE.value)
        self._tool = tool
        self._workdir = workdir
        self._evidence = EvidenceStore(workdir) if workdir is not None else None

    async def execute(self, arguments: dict[str, Any]) -> Observation:
        try:
            value = await asyncio.to_thread(
                self._tool.call, _clean_arguments(self.parameters, dict(arguments)))
        except FileNotFoundError as exc:
            log_bridge_error(self._workdir, "tool:" + self.name, exc)
            return Observation(value="工具执行失败：文件不存在：%s" % exc, findings=[])
        except Exception as exc:
            log_bridge_error(self._workdir, "tool:" + self.name, exc)
            raise
        findings: list[Finding] = []
        if self.name == "note":
            match = re.search(r"已记入黑板\s+(f\d+)", str(value))
            if match:
                findings.append(Finding(
                    kind="fact", key=match.group(1),
                    value={
                        "kind": arguments.get("kind", "note"),
                        "content": arguments.get("content", ""),
                        "refs": arguments.get("refs", ""),
                        "status": arguments.get("status", "unverified"),
                    },
                ))
            return Observation(value=value, findings=findings)
        # Raw observations are evidence, not facts.  The model writes the
        # interpretation as a note/fact and can reopen the raw output on demand.
        meta = {"graph_read", "graph_propose_hypothesis", "graph_update_hypothesis",
                "graph_propose_intent", "graph_declare_goal", "report_disposition",
                "recall", "read_fact", "read_evidence"}
        if self._evidence is not None and self.name not in meta:
            epath = self._evidence.add(tool=self.name, arguments=arguments,
                                       output=str(value), task_id="")
            preview = str(value)
            if len(preview) > 3000:
                preview = preview[:3000] + "\n...[truncated]"
            value = ("[evidence path: %s]\n%s\n[evidence path: %s; read this log if needed]"
                     % (epath, preview, epath))
        return Observation(value=value, findings=findings)


class CapricornFunctionTool:
    """Small adapter for bridge tools with arguments but no worker object."""

    def __init__(self, name: str, description: str, parameters: dict, fn, *, risk: str = "write",
                 workdir: Path | None = None, finding_factory=None):
        self.name = name
        self.description = description
        self.parameters = parameters
        self.risk = risk
        self.allowed_roles = frozenset(ROLES)
        self.capability = (Capability.INVESTIGATE.value if risk == "read"
                           else Capability.EXECUTE.value)
        self._fn = fn
        self._workdir = workdir
        self._finding_factory = finding_factory

    async def execute(self, arguments: dict[str, Any]) -> Observation:
        clean = _clean_arguments(self.parameters, dict(arguments))
        try:
            value = await asyncio.to_thread(self._fn, clean)
        except Exception as exc:
            log_bridge_error(self._workdir, "tool:" + self.name, exc)
            raise
        findings = []
        if self._finding_factory is not None:
            try:
                findings = list(self._finding_factory(clean, value) or [])
            except Exception as exc:
                log_bridge_error(self._workdir, "tool_findings:" + self.name, exc)
        return Observation(value=value, findings=findings)


def _graph_tools(workdir: Path):
    from agentlab.reasoning_graph import ReasoningGraph

    def g():
        return ReasoningGraph(workdir)

    def read_graph(arguments: dict[str, Any]) -> str:
        return g().read_snapshot("agent", fact_limit=int(arguments.get("limit") or 80))

    def propose_hypothesis(arguments: dict[str, Any]) -> str:
        basis = arguments.get("basis") or []
        if isinstance(basis, str):
            basis = [x.strip() for x in basis.split(",") if x.strip()]
        out = g().propose_hypothesis(
            "agent", str(arguments.get("claim") or ""),
            target=_target_of(workdir),
            klass=str(arguments.get("class") or "other"),
            basis=[str(x) for x in basis],
            consumer=str(arguments.get("consumer") or ""),
            test_plan=str(arguments.get("test_plan") or ""),
            expected_channel=str(arguments.get("expected_channel") or ""),
            expected_match=str(arguments.get("expected_match") or ""),
            success_criteria=str(arguments.get("success_criteria") or ""),
            kill_criteria=str(arguments.get("kill_criteria") or ""),
            window_s=int(arguments.get("window_s") or 0),
            confidence=float(arguments.get("confidence") or 0.5),
        )
        return json.dumps(out, ensure_ascii=False)

    def update_hypothesis(arguments: dict[str, Any]) -> str:
        out = g().update_hypothesis(
            "agent", str(arguments.get("hypothesis_id") or ""),
            str(arguments.get("status") or ""),
            evidence=arguments.get("evidence") or [],
            note=str(arguments.get("note") or ""),
        )
        return json.dumps(out, ensure_ascii=False)

    def propose_intent(arguments: dict[str, Any]) -> str:
        out = g().propose_intent(
            "agent", str(arguments.get("title") or ""),
            str(arguments.get("detail") or ""),
            from_facts=arguments.get("from_facts") or [],
            hypothesis=str(arguments.get("hypothesis") or ""),
            priority=int(arguments.get("priority") or 2),
            objective=str(arguments.get("objective") or arguments.get("title") or ""),
            method=str(arguments.get("method") or ""),
            source="graph_propose_intent",
        )
        return json.dumps(out, ensure_ascii=False)

    def intent_finding(arguments, value):
        try:
            data = json.loads(value) if isinstance(value, str) else {}
        except Exception:
            data = {}
        if not data.get("intent"):
            return []
        return [Finding(kind="evidence", key="intent_proposed",
                        value={"intent_id": data.get("intent"), "title": data.get("title", "")})]

    hschema = {
        "type": "object",
        "properties": {
            "claim": {"type": "string"}, "class": {"type": "string"},
            "basis": {"type": "array", "items": {"type": "string"}},
            "consumer": {"type": "string"}, "test_plan": {"type": "string"},
            "expected_channel": {"type": "string"}, "expected_match": {"type": "string"},
            "window_s": {"type": "integer"}, "confidence": {"type": "number"},
            "success_criteria": {"type": "string"}, "kill_criteria": {"type": "string"},
        },
        "required": ["claim", "basis", "test_plan", "success_criteria", "kill_criteria"],
    }
    return [
        CapricornFunctionTool(
            "graph_read",
            "读共享推理图：未结/已结猜想、事实摘要、意图/任务状态。开始一项任务或想了解其他 agent 进展时调用。",
            {"type": "object", "properties": {"limit": {"type": "integer"}}},
            read_graph, risk="read", workdir=workdir,
        ),
        CapricornFunctionTool(
            "graph_propose_hypothesis",
            "向共享推理图提出一条完整、可证伪的猜想。basis 必须是已有事实 id；不确定未来方向先 graph_read。",
            hschema, propose_hypothesis, risk="write", workdir=workdir,
        ),
        CapricornFunctionTool(
            "graph_update_hypothesis",
            "更新猜想状态：running/confirmed/rejected/inconclusive/dropped；confirmed/rejected 要带 evidence 事实 id。",
            {"type": "object", "properties": {
                "hypothesis_id": {"type": "string"},
                "status": {"type": "string"},
                "evidence": {"type": "array", "items": {"type": "string"}},
                "note": {"type": "string"},
            }, "required": ["hypothesis_id", "status"]},
            update_hypothesis, risk="write", workdir=workdir,
        ),
        CapricornFunctionTool(
            "graph_propose_intent",
            "向共享推理图提交一个下一步的小意图（pending），由调度器物化成任务给空闲 agent。"
            "title 要具体；from_facts 填依据事实 id；要验证某条猜想时 hypothesis 填它的 id。"
            "不要提交“继续调查”这类空意图；每步只做一件小事。",
            {"type": "object", "properties": {
                "title": {"type": "string"},
                "detail": {"type": "string"},
                "from_facts": {"type": "array", "items": {"type": "string"}},
                "hypothesis": {"type": "string"},
                "priority": {"type": "integer"},
            }, "required": ["title", "detail"]},
            propose_intent, risk="write", workdir=workdir, finding_factory=intent_finding,
        ),
    ]


def _disposition_tool(workdir: Path):
    def compact_kill(value):
        if isinstance(value, (list, tuple)):
            return "; ".join(str(x) for x in value if str(x).strip())
        return str(value or "")

    def report(arguments: dict[str, Any]) -> str:
        from agentlab.reasoning_graph import ReasoningGraph
        graph = ReasoningGraph(workdir)
        worker = str(arguments.get("worker") or "agent")
        intent_id = str(arguments.get("intent_id") or "")
        if not intent_id:
            # Models sometimes call report_disposition directly (not through
            # the review injection).  Recover the current attempt from the
            # last runtime event instead of losing the disposition.
            try:
                lines = (workdir / "core_events.jsonl").read_text(
                    encoding="utf-8", errors="replace").splitlines()
                for line in reversed(lines[-80:]):
                    e = json.loads(line)
                    raw = str(e.get("task") or "")
                    if raw:
                        intent_id = raw.split(":", 1)[0]
                        break
            except Exception:
                pass
        kind = str(arguments.get("kind") or "")
        reason = str(arguments.get("reason") or "")
        next_action = str(arguments.get("next_action") or "").strip().lower()
        next_attempt = arguments.get("next_attempt") if isinstance(arguments.get("next_attempt"), dict) else {}
        evidence = [str(x) for x in (arguments.get("evidence_fact_ids") or [])]
        known = {f.id for f in graph.board.all()}
        bad = [x for x in evidence if x not in known]
        if bad:
            return json.dumps({"ok": False, "error": "unknown evidence facts: " + ",".join(bad)}, ensure_ascii=False)
        # Causal-chain guard: confirming/strengthening/rejecting a
        # hypothesis requires evidence created in this task, not only older
        # facts.  A successful tool call without a note must not silently
        # become a confirmed hypothesis.
        if kind in ("strengthen", "confirm", "reject") and intent_id:
            task = graph.store.get(intent_id)
            if task is not None:
                produced = [str(x) for x in (getattr(task, "produced", None) or [])]
                if not evidence:
                    return json.dumps({"ok": False, "error": "kind=%s requires evidence_fact_ids produced by this task; record the result with note first" % kind}, ensure_ascii=False)
                if produced and not (set(evidence) & set(produced)):
                    return json.dumps({"ok": False, "error": "evidence_fact_ids must include a fact produced by this task: " + ",".join(produced)}, ensure_ascii=False)
                if not produced:
                    return json.dumps({"ok": False, "error": "this task has not produced a result fact; record the outcome with note before " + kind}, ensure_ascii=False)
        target = str(arguments.get("target_hypothesis_id") or "")
        if not target and intent_id:
            for h in graph.hypotheses.all():
                if intent_id in (h.tasks or []):
                    target = h.id
                    break
        if kind in ("strengthen", "weaken", "confirm", "reject", "inconclusive") and not target:
            return json.dumps({"ok": False, "error": "target_hypothesis_id required for " + kind}, ensure_ascii=False)
        created_h = []
        local_map = {}
        batch_claims = {}
        proposal_records = []
        relation_records = []

        def canonical_id(hid):
            seen = set()
            cur = str(hid or "")
            while cur and cur not in seen:
                seen.add(cur)
                h = graph.hypotheses.get(cur)
                if h is None or not getattr(h, "merged_into", ""):
                    return cur
                cur = h.merged_into
            return cur

        def merge_basis(hid, extra):
            h = graph.hypotheses.get(hid)
            if h is None:
                return
            merged = list(dict.fromkeys(list(h.basis or []) + [str(x) for x in extra if str(x).strip()]))
            if merged != list(h.basis or []):
                h.basis = merged
                graph.hypotheses.update(h)

        def norm_claim(text):
            import re as _re
            return _re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(text or "").lower())

        proposed = arguments.get("proposed_hypotheses") or []
        if kind == "propose" and not proposed:
            return json.dumps({"ok": False, "error": "propose requires at least one proposed_hypothesis"}, ensure_ascii=False)
        for idx, item in enumerate(proposed):
            if not isinstance(item, dict):
                continue
            claim = str(item.get("claim") or item.get("statement") or "").strip()
            basis = item.get("basis") or item.get("from_facts") or []
            if isinstance(basis, str):
                basis = [x.strip() for x in basis.split(",") if x.strip()]
            if not claim or not basis:
                return json.dumps({"ok": False, "error": "hypothesis needs claim and basis"}, ensure_ascii=False)
            local = str(item.get("local_id") or "new-%d" % idx)
            explicit_dup = str(item.get("duplicate_of") or "")
            canonical = ""
            if explicit_dup:
                canonical = canonical_id(explicit_dup)
                if not canonical or graph.hypotheses.get(canonical) is None:
                    return json.dumps({"ok": False, "error": "duplicate_of points to unknown hypothesis: " + explicit_dup}, ensure_ascii=False)
            nclaim = norm_claim(claim)
            if not canonical and nclaim in batch_claims:
                canonical = batch_claims[nclaim]
            if canonical:
                local_map[local] = canonical
                merge_basis(canonical, basis)
                relation_records.append({"source": local, "target": canonical,
                    "relation": "duplicate", "method": "explicit" if explicit_dup else "batch_exact"})
                proposal_records.append({"proposal_id": "p%d-%d" % (int(time.time() * 1000), idx),
                    "intent_id": intent_id, "worker": worker, "claim": claim, "basis": basis,
                    "canonical_hypothesis_id": canonical, "created": False})
                continue
            out = graph.propose_hypothesis(
                worker, claim, target=_target_of(workdir), klass=str(item.get("class") or "other"),
                basis=[str(x) for x in basis],
                consumer=str(item.get("consumer") or ""),
                test_plan=str(item.get("test_plan") or ""),
                expected_channel=str(item.get("expected_channel") or ""),
                expected_match=str(item.get("expected_match") or ""),
                window_s=int(item.get("window_s") or 0),
                confidence=float(item.get("confidence") or 0.5),
                success_criteria=str(item.get("success_criteria") or ""),
                kill_criteria=compact_kill(item.get("kill_criteria")),
            )
            if not out.get("ok"):
                existing = canonical_id(out.get("existing") or "")
                if existing and graph.hypotheses.get(existing) is not None:
                    local_map[local] = existing
                    merge_basis(existing, basis)
                    relation_records.append({"source": local, "target": existing,
                        "relation": "duplicate", "method": "graph_exact"})
                    proposal_records.append({"proposal_id": "p%d-%d" % (int(time.time() * 1000), idx),
                        "intent_id": intent_id, "worker": worker, "claim": claim, "basis": basis,
                        "canonical_hypothesis_id": existing, "created": False})
                    continue
                return json.dumps({"ok": False, "error": "hypothesis rejected: %s" % (out.get("error") or out)}, ensure_ascii=False)
            hid_new = out.get("hypothesis")
            local_map[local] = hid_new
            batch_claims[nclaim] = hid_new
            created_h.append(hid_new)
            proposal_records.append({"proposal_id": "p%d-%d" % (int(time.time() * 1000), idx),
                "intent_id": intent_id, "worker": worker, "claim": claim, "basis": basis,
                "canonical_hypothesis_id": hid_new, "created": True})
        if target:
            h = graph.hypotheses.get(target)
            if h is None:
                return json.dumps({"ok": False, "error": "unknown hypothesis: " + target}, ensure_ascii=False)
            if kind in ("confirm", "reject", "inconclusive"):
                status = {"confirm": "confirmed", "reject": "rejected", "inconclusive": "inconclusive"}[kind]
                out = graph.update_hypothesis(worker, target, status, evidence=evidence, note=reason)
            elif kind in ("strengthen", "weaken", "exhausted"):
                status = "dropped" if kind == "exhausted" else h.status
                out = graph.update_hypothesis(worker, target, status, evidence=evidence, note=reason)
            else:
                out = {"ok": True}
            if not out.get("ok"):
                return json.dumps({"ok": False, "error": "hypothesis update failed: %s" % (out.get("error") or out)}, ensure_ascii=False)
        proposed_intents = arguments.get("proposed_intents") or []
        if proposed and proposed_intents:
            for item in proposed_intents:
                if not isinstance(item, dict):
                    continue
                raw_hid = str(item.get("hypothesis") or item.get("hypothesis_id") or "")
                mapped = local_map.get(raw_hid, raw_hid)
                if item.get("unbound") or not raw_hid or (mapped and not graph.hypotheses.get(mapped) and raw_hid not in local_map):
                    return json.dumps({"ok": False, "error":
                        "本次同时提交了 proposed_hypotheses，proposed_intent %r 不能 unbound；"
                        "必须填对应 hypothesis id。独立探索请另拆一次不提交新猜想的 disposition。"
                        % (item.get("title") or item.get("objective") or "?")},
                        ensure_ascii=False)
        created_i = []
        deferred_i = []
        from .granularity import load as _gran
        _gcfg = _gran(workdir)
        for item in proposed_intents:
            if not isinstance(item, dict):
                continue
            objective = str(item.get("objective") or "").strip()
            title = str(objective or item.get("title") or "").strip()
            detail = str(item.get("detail") or title).strip()
            method = str(item.get("method") or "").strip()
            if objective and method and method not in detail:
                detail = detail + "\n方法: " + method
            if not title:
                continue
            allow_new = len(created_i) < int(_gcfg.get("max_new_intents_per_review") or 1)
            out = graph.propose_intent(
                worker, title, detail,
                from_facts=item.get("from_facts") or [],
                hypothesis=local_map.get(str(item.get("hypothesis") or item.get("hypothesis_id") or ""), str(item.get("hypothesis") or item.get("hypothesis_id") or "")),
                objective=objective or title, method=method,
                source="proposed_intents", parent_intent=intent_id,
                allow_new=allow_new,
            )
            if not out.get("ok"):
                return json.dumps({"ok": False, "error": "intent rejected: %s" % (out.get("error") or out)}, ensure_ascii=False)
            if out.get("deferred"):
                deferred_i.append({"title": title, "objective": objective or title,
                                   "reason": out.get("reason") or "granularity_limit"})
                try:
                    with (workdir / "intent_backlog.jsonl").open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps({"ts": time.time(), "intent_id": intent_id,
                                             "reason": out.get("reason") or "granularity_limit",
                                             "title": title, "detail": detail,
                                             "objective": objective or title,
                                             "method": method, "from_facts": item.get("from_facts") or [],
                                             "hypothesis": item.get("hypothesis") or ""}, ensure_ascii=False) + "\n")
                except OSError:
                    pass
            elif out.get("intent"):
                created_i.append(out.get("intent"))
        blockage = arguments.get("blockage")
        if not isinstance(blockage, dict):
            blockage = None
        if next_action in ("continue", "retry", "change_method") and intent_id:
            try:
                from .intent_model import AttemptStore
                AttemptStore(workdir).close_active_for_intent(intent_id, "continued", reason)
            except Exception:
                pass
        record = {"ts": time.time(), "worker": worker, "intent": intent_id, "kind": kind,
                  "next_action": next_action, "next_attempt": next_attempt,
                  "deferred_intents": deferred_i,
                  "reason": reason, "evidence_fact_ids": evidence,
                  "target_hypothesis_id": target, "hypotheses": created_h, "intents": created_i,
                  "blockage": blockage, "resolved_hypotheses": local_map,
                  "dedup_relations": relation_records}
        for fn, items in (("hypothesis_proposals.jsonl", proposal_records),
                          ("hypothesis_relations.jsonl", relation_records)):
            try:
                with (workdir / fn).open("a", encoding="utf-8") as fh:
                    for row in items:
                        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            except OSError:
                pass
        try:
            with (workdir / "dispositions.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass
        if intent_id:
            t = graph.store.get(intent_id)
            if t is not None:
                t.disposition = kind
                graph.store.update(t)
        return json.dumps({"ok": True, **record}, ensure_ascii=False)

    def finding(arguments, value):
        try:
            data = json.loads(value) if isinstance(value, str) else {}
        except Exception:
            data = {}
        if not data.get("ok"):
            return []
        return [Finding(kind="evidence", key="disposition", value=data)]

    hschema = {
        "type": "object",
        "properties": {
            "claim": {"type": "string"}, "statement": {"type": "string"},
            "local_id": {"type": "string"},
            "duplicate_of": {"type": "string"},
            "related_hypothesis_ids": {"type": "array", "items": {"type": "string"}},
            "class": {"type": "string"},
            "basis": {"type": "array", "items": {"type": "string"}},
            "from_facts": {"type": "array", "items": {"type": "string"}},
            "consumer": {"type": "string"}, "test_plan": {"type": "string"},
            "expected_channel": {"type": "string"}, "expected_match": {"type": "string"},
            "window_s": {"type": "integer"}, "confidence": {"type": "number"},
            "success_criteria": {"type": "string"}, "kill_criteria": {"type": "string"},
        },
    }
    schema = {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": [
                "propose", "strengthen", "weaken", "confirm", "reject",
                "inconclusive", "exhausted"]},
            "reason": {"type": "string"},
            "next_action": {"type": "string", "enum": ["resolve", "continue", "retry", "change_method", "wait", "stop"]},
            "next_attempt": {"type": "object", "properties": {
                "kind": {"type": "string"}, "method": {"type": "string"},
                "max_actions": {"type": "integer"},
                "checkpoint_ref": {"type": "string"},
            }},
            "evidence_fact_ids": {"type": "array", "items": {"type": "string"}},
            "target_hypothesis_id": {"type": "string"},
            "proposed_hypotheses": {"type": "array", "items": hschema},
            "proposed_intents": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"}, "objective": {"type": "string"},
                    "method": {"type": "string"},
                    "detail": {"type": "string"},
                    "from_facts": {"type": "array", "items": {"type": "string"}},
                    "hypothesis": {"type": "string"}, "hypothesis_id": {"type": "string"},
                    "unbound": {"type": "boolean"},
                },
            }},
            "blockage": {"type": "object", "properties": {
                "blocked_by": {"type": "string", "enum": [
                    "tool", "resource", "permission", "knowledge", "budget",
                    "planning", "evidence", "environment", "unknown", "none"]},
                "reason": {"type": "string"},
                "missing_resources": {"type": "array", "items": {"anyOf": [
                    {"type": "string"},
                    {"type": "object", "properties": {
                        "resource": {"type": "string"}, "type": {"type": "string"},
                        "path": {"type": "string"}, "purpose": {"type": "string"},
                        "expected": {"type": "string"},
                        "evidence": {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]},
                    }},
                ]}},
                "missing_capabilities": {"type": "array", "items": {"anyOf": [
                    {"type": "string"},
                    {"type": "object", "properties": {
                        "capability": {"type": "string"}, "purpose": {"type": "string"},
                        "expected_output": {"type": "string"},
                        "evidence": {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]},
                    }},
                ]}},
            }},
            "worker": {"type": "string"},
            "intent_id": {"type": "string"},
        },
        "required": ["kind", "reason"],
    }
    return CapricornFunctionTool(
        "report_disposition",
        "任务 review 阶段提交结构化推理处置：propose/strengthen/weaken/confirm/reject/inconclusive/exhausted。"
        "必须依据真实事实；propose 至少给出一条完整 hypothesis；可同时提交 proposed_intents。"
        "这是任务结束的正式入口，不能提交“继续调查”这类空意图。",
        schema, report, risk="write", workdir=workdir, finding_factory=finding,
    )


def _goal_tool(workdir: Path):
    def declare(arguments: dict[str, Any]) -> str:
        from agentlab.goal import GoalSpec
        from agentlab.reasoning_graph import ReasoningGraph
        from agentlab.reasoning_agents import _validate_goal_claim

        flag = str(arguments.get("flag") or "").strip()
        flag_kind = str(arguments.get("flag_kind") or "").strip().lower()
        evidence_fact = str(arguments.get("evidence_fact") or "").strip()
        note = str(arguments.get("note") or "")
        declared_by = str(arguments.get("declared_by") or "agent")
        spec = GoalSpec.load(workdir)
        goal_text = spec.text
        try:
            run = json.loads((workdir / "run.json").read_text(encoding="utf-8"))
            if isinstance(run.get("goal"), str):
                goal_text = str(run.get("goal"))
        except Exception:
            pass
        graph = ReasoningGraph(workdir)
        ok, reason, info = _validate_goal_claim(spec, goal_text, graph, flag,
                                                flag_kind, evidence_fact)
        now = time.time()
        rec = {"ok": bool(ok), "reason": reason, "flag": flag,
               "flag_kind": flag_kind, "evidence_fact": evidence_fact,
               "declared_by": declared_by, "note": note, "ts": now}
        try:
            with (workdir / "goal_claims.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass
        if ok:
            goal_path = workdir / "goal.json"
            current = {}
            try:
                current = json.loads(goal_path.read_text(encoding="utf-8"))
            except Exception:
                pass
            if current.get("achieved"):
                return json.dumps({"ok": False, "reason": "已有其他 agent 完成目标声明"},
                                  ensure_ascii=False)
            record = {
                "achieved": True, "flag": info.get("flag", flag),
                "flag_kind": info.get("flag_kind", flag_kind),
                "goal_kind": spec.kind,
                "expected_flag_kind": info.get("expected_flag_kind", ""),
                "evidence_fact": info.get("evidence_fact", evidence_fact),
                "decided_by": "agent", "declared_by": declared_by,
                "note": note, "ts": now,
            }
            goal_path.write_text(json.dumps(record, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
            (workdir / "goal_declared.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            return json.dumps({"ok": True, **record}, ensure_ascii=False)
        return json.dumps(rec, ensure_ascii=False)

    return CapricornFunctionTool(
        "graph_declare_goal",
        "声明目标已达成。flag 填原文；flag_kind 只能是 user 或 root，必须与目标要求和 "
        "evidence_fact 内容一致；evidence_fact 填包含该 flag 原文的事实 id。"
        "拿到 flag 后：先把原文写入 flag.txt，note 一条 kind=flag、status=accepted 的事实，"
        "再调用本工具（declared_by 填自己的 worker 名）。格式/级别/证据不通过会被拒绝并返回原因。",
        {"type": "object", "properties": {
            "flag": {"type": "string"},
            "flag_kind": {"type": "string", "enum": ["user", "root"]},
            "evidence_fact": {"type": "string", "description": "包含 flag 原文的事实 id，如 f022"},
            "note": {"type": "string"},
            "declared_by": {"type": "string", "description": "声明者 worker 名，如 A"},
        }, "required": ["flag", "flag_kind", "evidence_fact"]},
        declare,
        risk="write",
        workdir=workdir,
    )


def _evidence_tool(workdir: Path):
    def read(arguments: dict[str, Any]) -> str:
        store = EvidenceStore(workdir)
        eid = str(arguments.get("id") or "")
        row = store.get(eid)
        if row is None:
            return "evidence not found: " + eid
        text = str(row.get("output") or "")
        if not text and row.get("path"):
            try:
                text = (workdir / str(row["path"])).read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
        off = max(0, int(arguments.get("offset") or 0))
        limit = max(1, int(arguments.get("limit") or 4000))
        return text[off:off + limit]

    return CapricornFunctionTool(
        "read_evidence",
        "按需读取工具原始输出证据日志路径（evidence/eNNN.log）；事实应由模型用 note 总结，不要把原始输出直接当事实。",
        {"type": "object", "properties": {
            "id": {"type": "string", "description": "evidence path 或 eNNN"},
            "offset": {"type": "integer"},
            "limit": {"type": "integer"},
        }, "required": ["id"]},
        read, risk="read", workdir=workdir,
    )


def build_capricorn_tools(workdir: Path | str):
    """Return (tools, policies) for the generic AgentRuntime."""
    workdir = Path(workdir)
    board = Board(workdir / "board.jsonl")
    registry = board_registry(workdir, board)
    tools = []
    for item in registry.all():
        if item.name == "finish":
            continue
        risk = "read" if item.risk == "read" else "write"
        tools.append(CapricornToolAdapter(item, risk, workdir=workdir))
    tools.extend(_graph_tools(workdir))
    tools.append(_disposition_tool(workdir))
    tools.append(_goal_tool(workdir))
    tools.append(_evidence_tool(workdir))

    read_names = frozenset(t.name for t in tools if t.risk == "read")
    all_names = frozenset(t.name for t in tools)
    policies = {
        "researcher": RolePolicy(
            tools=read_names, capabilities=frozenset({Capability.INVESTIGATE}), read_only=True),
        "executor": RolePolicy(
            tools=all_names, capabilities=frozenset({Capability.EXECUTE}), read_only=False),
        "verifier": RolePolicy(
            tools=read_names, capabilities=frozenset({Capability.VERIFY}), read_only=True),
    }
    return tools, policies
