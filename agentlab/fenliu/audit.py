"""Deterministic audit of Fenliu/Capricorn run logs.

First version: no LLM, no live calls.  It normalizes existing JSONL logs and
reports tool usage, per-intent cost, invalid calls, repeated tool sequences and
review candidates.  It deliberately does not declare a capability "missing";
that needs tool catalog / permission / intent judgement and A/B evidence.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

META_TOOLS = {
    "graph_read", "note", "graph_propose_hypothesis", "graph_update_hypothesis",
    "graph_propose_intent", "report_disposition", "graph_declare_goal",
    "recall", "read_fact",
}



SHELL_BUILTINS = {"cd", "echo", "printf", "export", "set", "source", "if", "then",
                  "else", "fi", "for", "do", "done", "while", "true", "false", "test"}

KNOWN_EXECUTABLES = {
    "nmap", "curl", "wget", "unzip", "zip", "zipinfo", "fcrackzip", "ssh", "nc",
    "ftp", "lftp", "dirb", "gobuster", "ffuf", "john", "hashcat", "hydra",
    "redis-cli", "smbclient", "python3", "python", "git", "rg", "grep", "find",
    "cat", "head", "tail", "ls", "pwd", "which", "file", "strings", "md5sum",
    "sha1sum", "sha256sum", "mkdir", "cd", "echo", "sed", "awk", "sort", "uniq",
    "base64", "xxd", "unzip", "tar", "sh", "bash", "openssl", "docker", "go",
}
RESOURCE_HINTS = ("wordlist", "字典", "词表", "rockyou", "seclists")


def extract_executables(command: str) -> list[str]:
    out = []
    for segment in re.split(r"[;&|\n()]+", str(command or "")):
        part = segment.strip()
        if not part or part.startswith("#"):
            continue
        parts = part.split()
        while parts and (parts[0] in ("sudo", "env", "timeout", "command", "nohup") or "=" in parts[0]):
            parts = parts[1:]
        if not parts:
            continue
        name = parts[0].strip("\"'").rsplit("/", 1)[-1]
        if not name or name in SHELL_BUILTINS:
            continue
        if name not in KNOWN_EXECUTABLES:
            continue
        if re.match(r"^[A-Za-z0-9_.+-]+$", name) and name not in out:
            out.append(name)
    return out

def _rows(path: Path):
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def _fold_tasks(rows):
    folded = {}
    for row in rows:
        tid = str(row.get("id") or "")
        if tid:
            folded[tid] = {**folded.get(tid, {}), **row}
    return folded


def audit(workdir: str | Path) -> dict:
    work = Path(workdir)
    tasks = _fold_tasks(_rows(work / "tasks.jsonl"))
    events = _rows(work / "core_events.jsonl")
    invalid = _rows(work / "bridge_invalid_calls.jsonl")
    dispositions = _rows(work / "dispositions.jsonl")
    proposals = _rows(work / "hypothesis_proposals.jsonl")
    relations = _rows(work / "hypothesis_relations.jsonl")
    hypotheses = _fold_tasks(_rows(work / "hypotheses.jsonl"))

    tool_calls = Counter()
    tool_call_tasks = defaultdict(set)
    tool_call_tokens = Counter()
    actions_by_task = Counter()
    business_actions_by_task = Counter()
    tokens_by_task = Counter()
    tool_by_task = defaultdict(Counter)
    action_calls_by_task = Counter()
    executable_calls = Counter()
    executables_by_task = defaultdict(Counter)

    for event in events:
        kind = str(event.get("kind") or "")
        task = str(event.get("task") or "")
        value = event.get("value")
        if kind == "tool_call":
            name = str(event.get("key") or "")
            if name:
                tool_calls[name] += 1
                if task:
                    tool_call_tasks[name].add(task)
                    tool_by_task[task][name] += 1
                if name == "run_shell":
                    args = event.get("value") if isinstance(event.get("value"), dict) else {}
                    for exe in extract_executables(str(args.get("command") or "")):
                        executable_calls[exe] += 1
                        if task:
                            executables_by_task[task][exe] += 1
        elif kind == "action" and isinstance(value, dict):
            call = value.get("call")
            if task:
                actions_by_task[task] += 1
                tokens_by_task[task] += int(value.get("tokens") or 0)
                if isinstance(call, dict) and call.get("name"):
                    name = str(call.get("name"))
                    action_calls_by_task[task] += 1
                    if name not in META_TOOLS:
                        business_actions_by_task[task] += 1
                    tool_call_tokens[name] += int(value.get("tokens") or 0)

    resource_mentions = []
    for d in dispositions:
        text = str(d.get("reason") or "")
        hits = [h for h in RESOURCE_HINTS if h.lower() in text.lower()]
        if hits:
            resource_mentions.append({"intent_id": d.get("intent"), "kind": d.get("kind"), "hits": hits, "reason": text[:300]})

    blockage_counts = Counter()
    resource_gaps = []
    capability_gaps = []
    blockage_rows = []
    for d in dispositions:
        b = d.get("blockage")
        if not isinstance(b, dict):
            continue
        by = str(b.get("blocked_by") or "unknown")
        blockage_counts[by] += 1
        blockage_rows.append({"intent_id": d.get("intent"), "kind": d.get("kind"),
                              "blocked_by": by, "reason": b.get("reason") or ""})
        for r in b.get("missing_resources") or []:
            if isinstance(r, dict):
                resource_gaps.append({"intent_id": d.get("intent"), "blocked_by": by,
                                      **{k: r.get(k) for k in ("resource", "type", "path", "purpose", "expected")}})
        for c in b.get("missing_capabilities") or []:
            if isinstance(c, dict):
                capability_gaps.append({"intent_id": d.get("intent"), "blocked_by": by,
                                        **{k: c.get(k) for k in ("capability", "purpose", "expected_output")}})

    # P0 historical replay: a hypothesis with multiple linked intents is a
    # fragmentation candidate for human review, not an automatic merge.
    hypothesis_groups = []
    for hid, h in sorted(hypotheses.items()):
        tids = [str(x) for x in (h.get("tasks") or [])]
        linked = [t for t in tids if t in tasks]
        if not linked:
            continue
        hypothesis_groups.append({
            "hypothesis_id": hid,
            "status": h.get("status") or "",
            "claim": str(h.get("claim") or "")[:160],
            "intent_count": len(linked),
            "intents": [{"id": tid, "title": str(tasks[tid].get("title") or "")[:120],
                         "status": tasks[tid].get("status") or "",
                         "disposition": tasks[tid].get("disposition") or "",
                         "from_facts": tasks[tid].get("from_facts") or []} for tid in linked],
            "fragmented": len(linked) > 1,
        })

    invalid_by_task = Counter(str(x.get("task") or "") for x in invalid)
    invalid_tools = Counter(str(x.get("tool") or "") for x in invalid)

    intent_rows = []
    for tid, task in sorted(tasks.items()):
        start = float(task.get("started_at") or 0)
        end = float(task.get("ended_at") or 0)
        elapsed = round(end - start, 2) if start and end and end >= start else 0.0
        intent_rows.append({
            "intent_id": tid,
            "title": str(task.get("title") or "")[:120],
            "status": task.get("status") or "",
            "worker": task.get("worker") or "",
            "disposition": task.get("disposition") or "",
            "requires_disposition": bool(task.get("requires_disposition")),
            "produced_facts": len(task.get("produced") or []),
            "action_decisions": actions_by_task[tid],
            "business_actions": business_actions_by_task[tid],
            "tool_calls": sum(tool_by_task[tid].values()),
            "invalid_calls": invalid_by_task[tid],
            "tokens": tokens_by_task[tid],
            "elapsed_s": elapsed,
            "tools": dict(tool_by_task[tid]),
        })

    tool_rows = []
    all_tools = sorted(set(tool_calls) | set(tool_call_tokens))
    for name in all_tools:
        tool_rows.append({
            "tool": name,
            "calls": tool_calls[name],
            "tasks": len(tool_call_tasks[name]),
            "invalid_calls": invalid_by_task.get(name, 0),  # usually zero; see invalid_tools
            "tokens_on_actions": tool_call_tokens[name],
            "meta": name in META_TOOLS,
        })

    # repeated tool sequences per task (concurrency is not collapsed across workers)
    patterns = Counter()
    for tid, counts in tool_by_task.items():
        seq = []
        for event in events:
            if str(event.get("task") or "") != tid:
                continue
            if event.get("kind") == "tool_call":
                name = str(event.get("key") or "")
                if name:
                    seq.append(name)
        if seq:
            patterns[" > ".join(seq)] += 1

    # candidate review items: invalid tools and high-token/low-fact intents
    candidates = []
    for name, n in invalid_tools.most_common(20):
        candidates.append({"type": "invalid_tool_call", "tool": name, "count": n})
    for row in intent_rows:
        if row["tokens"] >= 50000 and row["produced_facts"] == 0:
            candidates.append({
                "type": "high_cost_no_fact", "intent_id": row["intent_id"],
                "tokens": row["tokens"], "tools": row["tools"],
            })
        elif row["produced_facts"] and row["tokens"] / row["produced_facts"] >= 50000:
            candidates.append({
                "type": "high_cost_per_fact", "intent_id": row["intent_id"],
                "tokens": row["tokens"], "facts": row["produced_facts"],
                "disposition": row["disposition"],
            })
    for row in intent_rows:
        if row["disposition"] in ("inconclusive", "exhausted"):
            candidates.append({
                "type": "review_disposition", "intent_id": row["intent_id"],
                "disposition": row["disposition"], "tokens": row["tokens"],
                "facts": row["produced_facts"],
            })

    summary = {
        "workdir": str(work),
        "intents": len(intent_rows),
        "dispositions": len(dispositions),
        "hypothesis_proposals": len(proposals),
        "hypothesis_relations": len(relations),
        "hypothesis_groups": hypothesis_groups,
        "tools_used": len(tool_rows),
        "disposition_counts": dict(Counter(str(x.get("kind") or "") for x in dispositions)),
        "invalid_calls": len(invalid),
        "underlying_executables": dict(executable_calls.most_common()),
        "resource_mentions": resource_mentions,
        "blockage_counts": dict(blockage_counts),
        "resource_gaps": resource_gaps,
        "capability_gaps": capability_gaps,
        "tool_rows": tool_rows,
        "intent_rows": intent_rows,
        "repeated_sequences": [
            {"sequence": k, "count": v} for k, v in patterns.most_common(20)
        ],
        "candidates": candidates,
    }
    return summary


def write_report(summary: dict) -> Path:
    out = Path(summary["workdir"]) / "audit"
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# Tool audit", "",
        "这是确定性的执行日志统计，不会自动宣布“缺工具”。",
        "候选只表示需要人工复核，不代表结论。", "",
        f"- intents: {summary['intents']}",
        f"- dispositions: {summary['dispositions']}",
        f"- hypothesis proposals: {summary.get('hypothesis_proposals', 0)}",
        f"- hypothesis relations: {summary.get('hypothesis_relations', 0)}",
        f"- tools used: {summary['tools_used']}",
        f"- invalid calls: {summary['invalid_calls']}", "",
        "## Per-intent", "",
        "| intent | status | disp | actions | business | tools | facts | tokens | seconds |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in summary["intent_rows"]:
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r["intent_id"], r["status"], r["disposition"], r["action_decisions"],
            r["business_actions"], r["tool_calls"], r["produced_facts"],
            r["tokens"], r["elapsed_s"]))
    lines += ["", "## Tools", "", "| tool | calls | intents | tokens | meta |",
              "|---|---:|---:|---:|---|"]
    for r in summary["tool_rows"]:
        lines.append("| %s | %s | %s | %s | %s |" % (
            r["tool"], r["calls"], r["tasks"], r["tokens_on_actions"], r["meta"]))
    lines += ["", "## Underlying executables (from run_shell commands)", ""]
    for name, n in sorted(summary.get("underlying_executables", {}).items(), key=lambda x: -x[1]):
        lines.append("- %s x%s" % (name, n))
    lines += ["", "## Hypothesis→intent fragmentation (P0 review candidates)", ""]
    for g in summary.get("hypothesis_groups", []):
        if not g.get("fragmented"):
            continue
        lines.append("- %s [%s] intents=%s" % (g["hypothesis_id"], g["status"], g["intent_count"]))
        for it in g["intents"]:
            lines.append("  - %s [%s/%s] %s" % (it["id"], it["status"], it["disposition"], it["title"]))
    lines += ["", "## Blockers", ""]
    for name, n in summary.get("blockage_counts", {}).items():
        lines.append("- %s x%s" % (name, n))
    lines += ["", "## Missing resources", ""]
    for r in summary.get("resource_gaps", [])[:20]:
        lines.append("- intent=%s %s" % (r.get("intent_id"), json.dumps(r, ensure_ascii=False)))
    lines += ["", "## Missing capabilities", ""]
    for r in summary.get("capability_gaps", [])[:20]:
        lines.append("- intent=%s %s" % (r.get("intent_id"), json.dumps(r, ensure_ascii=False)))
    lines += ["", "## Possible resource mentions", ""]
    for r in summary.get("resource_mentions", [])[:20]:
        lines.append("- intent=%s kind=%s hits=%s" % (r["intent_id"], r["kind"], ",".join(r["hits"])))
    lines += ["", "## Repeated tool sequences", ""]
    for r in summary["repeated_sequences"][:10]:
        lines.append("- %s ×%s" % (r["sequence"], r["count"]))
    lines += ["", "## Review candidates", ""]
    for r in summary["candidates"][:20]:
        lines.append("- %s" % json.dumps(r, ensure_ascii=False))
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out / "report.md"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("workdir")
    args = ap.parse_args(argv)
    summary = audit(args.workdir)
    print(write_report(summary))


if __name__ == "__main__":
    main()
