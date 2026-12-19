#!/usr/bin/env python3
"""Two peer agents sharing one append-only blackboard; both read/write freely."""
from __future__ import annotations
import json, os, re, subprocess, sys, time, pathlib
sys.path.insert(0, "/opt/capricorn")
from agentlab.llm import LLM

FLAG_LINE_RE = re.compile(r"(?m)^\s*([0-9a-fA-F]{32})\s*$")

class Board:
    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.n = 0
        self.entries = []
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                self.entries.append(e)
                m = re.match(r"f(\d+)", str(e.get("id", "")))
                if m:
                    self.n = max(self.n, int(m.group(1)))
    def append(self, agent, kind, content, refs=None):
        self.n += 1
        e = {"id": "f%03d" % self.n, "kind": kind, "content": content,
             "produced_by": agent, "refs": refs or [], "ts": time.time()}
        self.entries.append(e)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
        return e

def board_text(board, limit=18):
    rows = []
    for e in board.entries[-limit:]:
        rows.append("[%s] %s (%s): %s" % (e["id"], e["kind"], e.get("produced_by", "?"), str(e.get("content", ""))[:2500]))
    return "\n".join(rows) if rows else "(空)"

def prompt_for(agent, board, shared, target, goal, used):
    return """你是 Agent %s。你和另一个对等 Agent 共用一块追加式通信黑板：
- 你只能通过通信黑板交流，不能直接联系另一个 Agent；
- 只有你自己写下的 message 才会进入通信黑板；命令和命令输出是执行日志，不会自动进入通信黑板；
- 每个回合都必须给通信黑板写一条 message（内容由你决定，告诉对方你的发现/判断/问题），可以同时提交一个 shell 命令；
- 两个 Agent 能力相同，没有固定角色；
- 不要重复已经做过且失败的命令。

目标：%s
靶机：%s

通信黑板（只有 Agent 自己写给对方的消息）：
%s

执行日志（命令与输出，供你观察；不等于通信）：
%s

已用命令：
%s

请输出 JSON，二选一，都必须带 message：
1. 只写消息：{"action":"note","message":"..."}
2. 提交命令：{"action":"shell","command":"...","message":"..."}
只输出 JSON。""" % (agent, goal, target, board_text(shared, 20), board_text(board, 16), "; ".join(used[-10:]) or "(none)")

def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="10.10.10.5")
    ap.add_argument("--goal", default="user flag")
    ap.add_argument("--work", required=True)
    ap.add_argument("--model", default="deepseek-v4.1-flash")
    ap.add_argument("--turns", type=int, default=12)
    a = ap.parse_args()
    work = pathlib.Path(a.work); work.mkdir(parents=True, exist_ok=True)
    board = Board(work / "board.jsonl")
    shared = Board(work / "shared.jsonl")
    llm = LLM(api_key=os.environ.get("OPENCODE_API_KEY", ""), model=a.model,
              base_url="https://opencode.ai/inference/go/v1")
    used = []; flag = ""; steps = []
    for turn in range(1, a.turns + 1):
        agent = "A" if turn % 2 else "B"
        try:
            reply = llm.chat([{"role": "user", "content": prompt_for(agent, board, shared, a.target, a.goal, used)}])
            text = reply.message.get("content") or reply.reasoning or ""
            m = re.search(r"\{.*\}", text, re.S)
            if not m:
                board.append(agent, "note", "模型没有返回 JSON: " + text[:300])
                continue
            obj = json.loads(m.group(0))
            action = str(obj.get("action", "")).strip()
            if action == "note":
                msg = str(obj.get("message") or obj.get("text") or "")[:4000]
                if msg:
                    shared.append(agent, "message", msg)
                steps.append({"turn": turn, "agent": agent, "action": "note"})
                continue
            cmd = str(obj.get("command", "")).strip()
            note = str(obj.get("message") or obj.get("note") or "")[:1000]
            if action != "shell" or not cmd:
                board.append(agent, "note", "无效动作: " + json.dumps(obj, ensure_ascii=False)[:300])
                continue
            if note:
                shared.append(agent, "message", note)
            ce = board.append(agent, "command", cmd)
            p = subprocess.run(cmd, shell=True, executable="/bin/bash", cwd=str(work),
                               capture_output=True, text=True, timeout=180)
            out = (p.stdout or "") + ("\n" + p.stderr if p.stderr else "")
            out = out or "(no output)"
            m = FLAG_LINE_RE.search(out)
            if m:
                flag = m.group(1)
                (work / "flag.txt").write_text(flag, encoding="utf-8")
            rf = board.append("executor", "result", out[:6000], refs=[ce["id"]])
            if len(out) > 6000:
                (work / ("output_" + rf["id"] + ".txt")).write_text(out, encoding="utf-8", errors="replace")
            used.append(cmd)
            steps.append({"turn": turn, "agent": agent, "action": "shell", "command": cmd,
                          "exit_code": p.returncode, "seconds": 0.0, "flag": bool(flag)})
            if flag:
                break
        except Exception as e:
            board.append(agent, "note", "Agent 错误: " + repr(e)[:500])
            steps.append({"turn": turn, "agent": agent, "error": repr(e)[:500]})
    result = {"architecture": "shared-blackboard", "agents": ["A", "B"],
              "target": a.target, "goal": a.goal, "flag": flag,
              "turns": len(steps), "steps": steps,
              "board_path": str(work / "board.jsonl"),
              "shared_path": str(work / "shared.jsonl")}
    (work / "blackboard_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"flag": flag, "turns": len(steps), "board": str(work / "board.jsonl")}, ensure_ascii=False))

if __name__ == "__main__":
    main()
