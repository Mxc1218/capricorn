"""Run a Capricorn target on the generic Fenliu 0.4.0 runtime.

This is the first end-to-end runner for the private bridge.  It keeps the old
on-disk artifacts (board/tasks/hypotheses/assets/result) as a compatibility
view while core_run.json/core_events.jsonl remain the source of truth.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import os
import pathlib
import time
from typing import Any

from .core import ensure_core

ensure_core()

from engine.runtime import (  # noqa: E402
    AgentRuntime, AgentSpec, Limits, TaskQueue,
)

from .snapshot import CapricornEnvironment  # noqa: E402
from .events import EventMapper  # noqa: E402
from .export import export_run_result  # noqa: E402
from .goals import CapricornGoalEvaluator, build_capricorn_goal  # noqa: E402
from .model import MAX_ACTIONS, CapricornModel  # noqa: E402
from .tasks import CapricornTaskSource  # noqa: E402
from .tools import build_capricorn_tools  # noqa: E402

from agentlab.goal import GoalSpec, write_spec  # noqa: E402
from agentlab.hypothesis import HypothesisStore  # noqa: E402
from agentlab.llm import LLM  # noqa: E402


def _kind_for_goal(goal: str) -> str:
    value = (goal or "").lower()
    if "root" in value:
        return "root_txt"
    if "user" in value:
        return "user_txt"
    return "flag"


def _json(path: pathlib.Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write(path: pathlib.Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _counts(work: pathlib.Path) -> dict[str, int]:
    def lines(name):
        try:
            return [json.loads(x) for x in (work / name).read_text(encoding="utf-8").splitlines() if x.strip()]
        except Exception:
            return []
    facts = lines("board.jsonl")
    tasks = {x.get("id"): x for x in lines("tasks.jsonl") if x.get("id")}
    hyps = {x.get("id"): x for x in lines("hypotheses.jsonl") if x.get("id")}
    open_h = [h for h in hyps.values()
              if h.get("status") in ("proposed", "running", "inconclusive")]
    return {"facts": len(facts), "intents": len(tasks), "hypotheses": len(hyps),
            "open_hypotheses": len(open_h)}


def _read_goal(work: pathlib.Path) -> dict[str, Any]:
    value = _json(work / "goal.json", {})
    return value if isinstance(value, dict) else {}


async def run(args, llm=None) -> int:
    os.environ["FENLIU_SANDBOX"] = "1"
    work = pathlib.Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    (work / "traces").mkdir(exist_ok=True)
    if os.name != "nt":
        os.environ.setdefault("AGENTLAB_SHELL", "sh")
    os.environ.setdefault("MINLOOP_TARGET", args.target)
    os.environ.setdefault("MINLOOP_GOAL", args.goal)

    # Old runner compatibility files.
    spec = GoalSpec.load(work, default=_kind_for_goal(args.goal))
    if not (work / "target.json").exists():
        write_spec(work, _kind_for_goal(args.goal), text=args.goal)
        spec = GoalSpec.load(work, default=_kind_for_goal(args.goal))
    (work / "goal.txt").write_text(
        "任务：%s\n目标：%s\n" % (args.goal, args.target), encoding="utf-8")
    (work / "hint.txt").write_text("", encoding="utf-8")
    (work / "tasks.jsonl").touch(exist_ok=True)
    # The viewer can resolve fact producers while the run is still live.
    (work / "core_events.jsonl").write_text("", encoding="utf-8")

    # Explicitly no pre-collection. Agents start with an empty board and must
    # discover and record everything through their own tools.
    preflight_meta = None
    # Keep old result schemas tolerant: no assets/board files are synthesized
    # here, because that would recreate the removed preflight hints.

    started_at = time.time()
    total_seconds = max(30.0, float(args.minutes) * 60.0)
    per_worker_seconds = total_seconds
    names = ["A", "B", "C", "D", "E"][:max(1, min(args.agents, 5))]
    model = CapricornModel(
        llm or LLM(api_key=os.environ.get("OPENCODE_API_KEY", ""), model=args.model,
                   base_url=args.base_url, timeout=90, retries=2),
        work, target=args.target, goal=args.goal,
    )
    # model needs tool descriptions for the prompt; build them after builder.
    tools, policies = build_capricorn_tools(work)
    model.tool_descriptions = {t.name: getattr(t, "description", "") for t in tools}
    try:
        (work / "tool_catalog.json").write_text(json.dumps({"tools": [
            {"name": t.name, "risk": getattr(t, "risk", ""),
             "description": getattr(t, "description", "")}
            for t in tools]}, ensure_ascii=False, indent=2), encoding="utf-8")
        (work / "granularity.json").write_text(json.dumps({
            "profile": "current_v1",
            "attempt_max_actions": MAX_ACTIONS,
            "intent_max_attempts": 3,
            "intent_max_total_actions": 12,
            "max_active_attempts_per_intent": 1,
            "max_intent_depth": 2,
            "max_active_intents": 6,
            "max_new_intents_per_review": 1,
            "hypothesis_auto_materialization": "once",
            "objective_dedupe": "normalized_string_active_only",
            "method_merge": True,
            "attempt_model": "legacy_task_plus_attempt_id",
            "prompt": "objective_method_v1",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        (work / "run_metadata.json").write_text(json.dumps({
            "agents": names, "model": getattr(args, "model", ""),
            "max_actions": MAX_ACTIONS, "tool_catalog": "tool_catalog.json",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        inventory = {
            "binaries": {name: shutil.which(name) for name in [
                "python3", "nmap", "curl", "wget", "unzip", "zip", "fcrackzip",
                "ssh", "nc", "dirb", "gobuster", "ffuf", "john", "hashcat", "hydra", "zip2john",
                "redis-cli", "smbclient", "ftp", "git", "rg"]},
            "wordlist_paths": [],
            "workspace_wordlists": [],
        }
        workspace_wl = pathlib.Path(__file__).resolve().parents[2] / "resources" / "wordlists"
        try:
            if workspace_wl.is_dir():
                inventory["workspace_wordlists"].append({
                    "path": str(workspace_wl),
                    "entries": sorted(__import__("os").listdir(workspace_wl))[:80],
                })
        except OSError:
            pass
        for base in ["/usr/share/wordlists", "/usr/share/seclists", "/usr/share/dict"]:
            try:
                if __import__("os").path.isdir(base):
                    inventory["wordlist_paths"].append({
                        "path": base,
                        "entries": sorted(__import__("os").listdir(base))[:80],
                    })
            except OSError:
                pass
        (work / "environment_inventory.json").write_text(
            json.dumps(inventory, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass

    source = CapricornTaskSource(work, roles={"executor"}, attempts=True)
    initial = [source.initial_task(args.target, args.goal)]
    queue = TaskQueue()
    runtime = AgentRuntime(
        environment=CapricornEnvironment(work),
        goals=[build_capricorn_goal(work)],
        evaluator=CapricornGoalEvaluator(),
        budget=Limits(tokens=args.total_tokens, steps=args.total_steps, seconds=total_seconds),
        tools=tools, policies=policies,
        task_queue=queue, task_source=source,
    )
    workers = [AgentSpec(
        name=name, role="executor", model=model,
        limits=Limits(tokens=args.worker_tokens, steps=args.worker_steps,
                      seconds=per_worker_seconds),
        max_tokens=args.max_tokens,
    ) for name in names]
    mapper = EventMapper(work, started_at)
    queue_holder = {"closed": False}

    async def observe():
        async for event in runtime.stream_events():
            data = event.model_dump(mode="json")
            try:
                with (work / "core_events.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(data, ensure_ascii=False) + "\n")
            except OSError:
                pass
            mapper.feed(event)
            if event.kind == "stop":
                return

    async def produce():
        # Do not invent work just because one worker is idle.  Only a fully
        # idle fleet that stays idle for --idle-continue-seconds can get one
        # fallback task; 0 disables this safety net entirely.
        keep = float(getattr(args, "idle_continue_seconds", 0.0) or 0.0)
        if keep <= 0:
            return
        last_submit = 0.0
        idle_since = None
        saw_active = False
        while True:
            reports = runtime.workers()
            if reports:
                active = any(w.current_task for w in reports)
                saw_active = saw_active or active
                all_idle = not active and all(
                    w.status in ("ready", "waiting") for w in reports)
                now = time.monotonic()
                if saw_active and all_idle:
                    idle_since = idle_since or now
                    if now - idle_since >= keep and now - last_submit >= keep:
                        if queue.closed:
                            return
                        try:
                            queue.submit(source.idle_task())
                            last_submit = now
                        except Exception:
                            pass
                else:
                    idle_since = None
            await asyncio.sleep(2.0)

    initial_run = _json(work / "goal.json", {})
    if not initial_run:
        _write(work / "goal.json", {"achieved": False, "flag": "", "flag_kind": "",
                                    "goal_kind": spec.kind, "expected_flag_kind": "",
                                    "evidence_fact": "", "decided_by": "", "declared_by": "",
                                    "note": "", "ts": time.time()})
    _write(work / "run.json", {
        "started_at": started_at, "status": "running", "mode": "fenliu-runtime",
        "agent_mode": "dynamic", "target": args.target, "goal": args.goal,
        "agents": names, "max_agents": len(names), "preflight": preflight_meta,
        "budget": {"total_minutes": args.minutes, "session_seconds": args.minutes * 60,
                   "stagger_seconds": 0.0, "lease_ttl": 0.0, "reserve_seconds": 0.0},
    })

    result = None
    try:
        async with asyncio.TaskGroup() as group:
            producer = group.create_task(produce())
            group.create_task(observe())
            result = await runtime.run(workers, initial)
            producer.cancel()
    finally:
        try:
            queue.close()
        except Exception:
            pass

    mapper.finish(result)
    export_run_result(work, result)

    goal_state = _read_goal(work)
    counts = _counts(work)
    elapsed = round(float(getattr(result.usage, "seconds", 0.0) or 0.0), 1)
    timed_out = not bool(result.success)
    goal_record = goal_state or {"achieved": False, "flag": ""}
    report = {
        "architecture": "fenliu-runtime",
        "agents": names, "agent_mode": "dynamic", "max_agents": len(names),
        "preflight": preflight_meta,
        "target": args.target, "goal": args.goal, "flag": goal_record.get("flag", ""),
        "flag_kind": goal_record.get("flag_kind", ""),
        "decided_by": goal_record.get("decided_by", ""),
        "evidence_fact": goal_record.get("evidence_fact", ""),
        "goal_state": goal_record,
        "minutes": args.minutes, "elapsed_s": elapsed, "timed_out": timed_out,
        "token_usage": dict(model.usage),
        "budget": {"total_minutes": args.minutes, "session_seconds": args.minutes * 60,
                   "stagger_seconds": 0.0, "lease_ttl": 0.0, "reserve_seconds": 0.0},
        "sessions": {w.name: {
            "sessions": 1, "steps": w.usage.steps,
            "finished": 1 if w.status == "completed" else 0, "last_answer": w.reason or "",
        } for w in result.workers},
        "errors": [e.model_dump(mode="json") for e in result.events
                   if e.kind in ("error", "failure")],
        **counts,
        "paths": {"board": str(work / "board.jsonl"), "tasks": str(work / "tasks.jsonl"),
                  "traces": str(work / "traces"), "run": str(work / "run.json"),
                  "core_run": str(work / "core_run.json"),
                  "core_events": str(work / "core_events.jsonl")},
    }
    _write(work / "result.json", report)
    _write(work / "run.json", {
        "started_at": started_at, "ended_at": time.time(), "elapsed_s": elapsed,
        "finished": bool(result.success), "reason": result.reason,
        "mode": "fenliu-runtime", "agent_mode": "dynamic",
        "target": args.target, "goal": args.goal, "agents": names,
        "max_agents": len(names), "preflight": preflight_meta,
        "facts": counts["facts"], "tasks": counts["intents"],
        "hypotheses": counts["hypotheses"], "open_hypotheses": counts["open_hypotheses"],
        "goal": goal_record,
        "budget": {"total_minutes": args.minutes, "session_seconds": args.minutes * 60,
                   "stagger_seconds": 0.0, "lease_ttl": 0.0, "reserve_seconds": 0.0},
    })
    print(json.dumps({"success": bool(result.success), "reason": result.reason,
                      "flag": report["flag"], "elapsed_s": elapsed,
                      "facts": counts["facts"], "intents": counts["intents"],
                      "tokens": model.usage}, ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="agentlab.fenliu.runner")
    ap.add_argument("--target", default="10.10.10.5")
    ap.add_argument("--goal", default="user flag")
    ap.add_argument("--work", required=True)
    ap.add_argument("--agents", type=int, default=3)
    ap.add_argument("--minutes", type=float, default=40.0)
    ap.add_argument("--model", default="deepseek-v4.1-flash")
    ap.add_argument("--base-url", default=os.environ.get(
        "OPENCODE_BASE_URL", "https://opencode.ai/inference/go/v1"))
    ap.add_argument("--total-tokens", type=int, default=24_000_000)
    ap.add_argument("--worker-tokens", type=int, default=8_000_000)
    ap.add_argument("--total-steps", type=int, default=1200)
    ap.add_argument("--worker-steps", type=int, default=400)
    ap.add_argument("--max-tokens", type=int, default=100_000)
    ap.add_argument("--idle-continue-seconds", type=float, default=0.0,
                    help="默认禁用；所有 worker 持续空闲多少秒后才允许补一条兜底续接任务")
    # accepted for old launchers; this runtime is one continuous worker budget.
    ap.add_argument("--session-seconds", type=float, default=600.0)
    args = ap.parse_args(argv)
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
