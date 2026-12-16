#!/usr/bin/env python3
"""3 free-speaking agents + mandatory structured asset-graph commits."""
from __future__ import annotations
import argparse, json, os, re, sys, time, pathlib, traceback
sys.path.insert(0, "/opt/capricorn")
from agentlab.llm import LLM
from agentlab.tools import clean_asset_registry, Finish
from agentlab.asset_graph import AssetGraph, EvidenceStore
from agentlab.blackboard_agents import Messages, Trace, FLAG_LINE_RE

class AssetAgent:
    def __init__(self, name, names, registry, trace, evidence):
        self.name = name; self.others = [n for n in names if n != name]
        self.registry = registry; self.trace = trace; self.evidence = evidence
        self.messages = [{"role": "system", "content": """你是 Agent %s。你和 %s 是多个独立执行者，能力相同，没有固定角色。
你们可以自由使用通信黑板交流，但每回合结束前必须调用 asset_commit 更新资产图：
- 发现新实体/属性/关系：提交 entities/properties/relations，并引用本轮 run_shell 返回的 observation_ref；
- 本轮没有新资产：调用 asset_commit 并设 no_change=true，说明原因；
- 不要等回合末再提交；每得到一批新观察就立即 asset_commit；
- 不调用 asset_commit 不能结束本回合。
资产图是共享的结构化记忆；通信黑板是自由消息。你的命令输出默认私有，只有你提交资产声明或写消息时才传给别人。
可用工具：run_shell、blackboard_read、blackboard_write、asset_read、asset_commit、read_file、write_file、finish。
概念约定：实体用 name/type/identifiers/description；属性用 predicate/value；关系用 source/predicate/target。
谓词尽量使用明确动词（runs_on, listens_on, hosted_on, serves, exposes, uses, writes, contains, part_of, mounted_on, authenticates_with）。
核心谓词方向固定，写反了会被自动纠正；请按正确方向提交：service/web_application runs_on host；service listens_on host；service serves web_application/web_endpoint；host exposes service/web_endpoint；service authenticates_with credential；container contains item。其他谓词用 ext.<动词> 命名。""" % (name, "、".join(self.others))}]

    def turn(self, llm, deadline, turn_no, max_rounds=8):
        self.messages.append({"role": "user", "content": "轮到你。你可以先 asset_read / blackboard_read，再决定动作；结束前必须调用 asset_commit。"})
        self.trace.write("turn_start", agent=self.name, turn=turn_no)
        asset_committed = False
        for step in range(1, max_rounds + 1):
            if time.time() >= deadline:
                self.trace.write("timeout", agent=self.name, turn=turn_no, step=step)
                return "timeout"
            llm.timeout = max(5, min(60, int(deadline - time.time())))
            t0 = time.time()
            try:
                reply = llm.chat(self.messages, tools=self.registry.schemas())
            except Exception as e:
                self.trace.write("llm_error", agent=self.name, turn=turn_no, step=step,
                                 seconds=round(time.time()-t0, 3), error=repr(e),
                                 traceback=traceback.format_exc()[:10000])
                return "llm_error:" + repr(e)
            msg = reply.message; content = msg.get("content") or ""; calls = msg.get("tool_calls") or []
            self.trace.write("model", agent=self.name, turn=turn_no, step=step,
                             seconds=round(time.time()-t0, 3), content=content,
                             reasoning=reply.reasoning or "",
                             tool_calls=[{"id": c.get("id"), "name": (c.get("function") or {}).get("name"),
                                          "arguments": (c.get("function") or {}).get("arguments")} for c in calls],
                             usage={"prompt": reply.usage.prompt_tokens, "completion": reply.usage.completion_tokens,
                                    "cached": reply.usage.cached_tokens})
            self.messages.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")})
            if not calls:
                if asset_committed:
                    self.trace.write("turn_end", agent=self.name, turn=turn_no, result="done")
                    return "done"
                self.messages.append({"role": "user", "content": "你还没有成功调用 asset_commit。请立即提交资产图更新；没有新资产就调用 no_change=true 并说明 reason。"})
                self.trace.write("asset_commit_missing", agent=self.name, turn=turn_no, step=step)
                continue
            for call in calls:
                fn = call["function"]; name = fn["name"]
                try: args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError: args = {}
                ts = time.time()
                try:
                    obs = self.registry.get(name).call(args)
                    err = ""
                except Finish as fin:
                    obs = "已结束: " + fin.answer; err = ""
                except Exception as e:
                    obs = "[工具报错] " + type(e).__name__ + ": " + str(e); err = repr(e)
                seconds = round(time.time() - ts, 3)
                # run_shell/read_file produce evidence records the agent can reference.
                if name in ("run_shell", "read_file") and not err:
                    oid = self.evidence.add(self.name, turn_no, name, args, obs)
                    obs = "[observation_ref=%s]\n%s" % (oid, obs)
                self.trace.write("tool", agent=self.name, turn=turn_no, step=step,
                                 name=name, args=args, seconds=seconds,
                                 observation=str(obs), error=err)
                if name == "asset_commit":
                    try:
                        r = json.loads(str(obs))
                        if r.get("ok"): asset_committed = True
                    except Exception: pass
                if name == "run_shell":
                    m = FLAG_LINE_RE.search(str(obs))
                    if m:
                        self.trace.write("flag", agent=self.name, turn=turn_no, step=step, flag=m.group(1))
                        return "flag:" + m.group(1)
                self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": str(obs)})
        if not asset_committed:
            self.trace.write("force_asset_commit", agent=self.name, turn=turn_no)
            self.messages.append({"role": "user", "content": "工具轮次已用完。现在强制收尾：立即调用 asset_commit 提交本轮已发现的实体/属性/关系；没有新资产就 no_change=true。不要再调用 run_shell。"})
            if time.time() < deadline:
                llm.timeout = max(5, min(60, int(deadline - time.time())))
                try:
                    reply = llm.chat(self.messages, tools=[t.schema() for t in self.registry.all() if t.name == "asset_commit"])
                    msg = reply.message; content = msg.get("content") or ""; calls = msg.get("tool_calls") or []
                    self.trace.write("model", agent=self.name, turn=turn_no, step="force",
                                     content=content, reasoning=reply.reasoning or "",
                                     tool_calls=[{"id": c.get("id"), "name": (c.get("function") or {}).get("name"),
                                                  "arguments": (c.get("function") or {}).get("arguments")} for c in calls])
                    self.messages.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")})
                    for call in calls:
                        fn = call["function"]; name = fn["name"]
                        try: args = json.loads(fn.get("arguments") or "{}")
                        except json.JSONDecodeError: args = {}
                        ts = time.time()
                        try:
                            obs = self.registry.get(name).call(args); err = ""
                        except Exception as e:
                            obs = "[工具报错] " + type(e).__name__ + ": " + str(e); err = repr(e)
                        self.trace.write("tool", agent=self.name, turn=turn_no, step="force",
                                         name=name, args=args, seconds=round(time.time()-ts, 3),
                                         observation=str(obs), error=err)
                        if name == "asset_commit":
                            try:
                                if json.loads(str(obs)).get("ok"): asset_committed = True
                            except Exception: pass
                        self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": str(obs)})
                except Exception as e:
                    self.trace.write("llm_error", agent=self.name, turn=turn_no, step="force", error=repr(e),
                                     traceback=traceback.format_exc()[:10000])
            if asset_committed:
                self.trace.write("turn_end", agent=self.name, turn=turn_no, result="done")
                return "done"
        self.trace.write("asset_commit_missing", agent=self.name, turn=turn_no, result="max_rounds")
        return "no_asset_commit"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="10.10.10.5")
    ap.add_argument("--goal", default="user flag")
    ap.add_argument("--work", required=True)
    ap.add_argument("--model", default="deepseek-v4.1-flash")
    ap.add_argument("--agents", type=int, default=3)
    ap.add_argument("--minutes", type=float, default=5.0)
    ap.add_argument("--turns", type=int, default=30)
    a = ap.parse_args()
    work = pathlib.Path(a.work); work.mkdir(parents=True, exist_ok=True)
    messages = Messages(work / "messages.jsonl")
    evidence = EvidenceStore(work / "observations.jsonl")
    graph = AssetGraph(work)
    names = ["A", "B", "C", "D", "E"][:max(2, min(a.agents, 5))]
    run_trace = Trace(work / "traces" / "run.jsonl")
    run_trace.write("run_start", target=a.target, goal=a.goal, agents=names, minutes=a.minutes, mode="asset-graph")
    traces = {n: Trace(work / "traces" / (n + ".jsonl")) for n in names}
    agents = [AssetAgent(n, names, clean_asset_registry(work, messages, n, graph, evidence), traces[n], evidence) for n in names]
    for ag in agents:
        ag.messages.insert(1, {"role": "user", "content": "目标：%s\n靶机：%s" % (a.goal, a.target)})
    llm = LLM(api_key=os.environ.get("OPENCODE_API_KEY", ""), model=a.model,
              base_url="https://opencode.ai/inference/go/v1", timeout=60, retries=1)
    deadline = time.time() + a.minutes * 60
    flag = ""; timed_out = False; turn_count = 0; errors = []
    try:
        for turn in range(1, a.turns + 1):
            if time.time() >= deadline:
                timed_out = True; break
            ag = agents[(turn - 1) % len(agents)]
            turn_count = turn
            result = ag.turn(llm, deadline, turn)
            if result.startswith("flag:"):
                flag = result.split(":", 1)[1]
                (work / "flag.txt").write_text(flag, encoding="utf-8")
                break
            if result == "timeout":
                timed_out = True; break
            if result.startswith("llm_error:"):
                errors.append({"turn": turn, "agent": ag.name, "error": result[len("llm_error:"):]})
                if time.time() >= deadline:
                    timed_out = True; break
    except Exception as e:
        errors.append({"turn": turn_count, "agent": "runner", "error": repr(e),
                       "traceback": traceback.format_exc()[:5000]})
    for ag in agents:
        (work / ("private_%s.jsonl" % ag.name)).write_text(
            "\n".join(json.dumps(m, ensure_ascii=False) for m in ag.messages if m.get("role") != "system") + "\n",
            encoding="utf-8")
    result = {"architecture": "clean-shared-blackboard+asset-graph", "agents": names,
              "target": a.target, "goal": a.goal, "flag": flag, "minutes": a.minutes,
              "elapsed_s": round(time.time() - (deadline - a.minutes * 60), 3),
              "timed_out": timed_out, "turns": turn_count, "errors": errors,
              "messages_path": str(work / "messages.jsonl"),
              "asset_graph_path": str(work / "asset_graph.json"),
              "traces": {n: str(work / "traces" / (n + ".jsonl")) for n in names}}
    (work / "asset_run_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    run_trace.write("run_end", turns=turn_count, flag=flag, timed_out=timed_out, errors=errors)
    run_trace.close()
    for tr in traces.values(): tr.close()
    print(json.dumps({"flag": flag, "agents": names, "turns": turn_count,
                      "messages": len(messages.entries), "entities": len(graph.entities),
                      "relations": len(graph.relations), "elapsed": result["elapsed_s"]}, ensure_ascii=False))

if __name__ == "__main__":
    main()
