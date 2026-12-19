"""Export a min_loop run into the files the old frontend expects.

min_loop writes board/traces/metrics/history. The legacy UI also needs
tasks.jsonl, run.json, rounds.json, and timeline.html. This script is the
bridge so every run is visible without hand-editing.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
from datetime import datetime

ROOT = pathlib.Path(__file__).resolve().parent.parent


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python -m bench.export_run <run_dir>")
        return 2
    run = pathlib.Path(sys.argv[1]).resolve()
    if not run.exists():
        print("missing run dir:", run)
        return 2

    metrics_path = run / "metrics.json"
    history_path = run / "history.json"
    metrics = json.loads(metrics_path.read_text(encoding="utf-8")) if metrics_path.exists() else {}
    history = json.loads(history_path.read_text(encoding="utf-8")) if history_path.exists() else []
    board_path = run / "board.jsonl"
    facts = []
    if board_path.exists():
        for line in board_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                facts.append(json.loads(line))
            except Exception:
                pass

    start = metrics.get("started_at") or datetime.now().astimezone().isoformat(timespec="seconds")
    end = metrics.get("ended_at") or datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        start_ts = datetime.fromisoformat(start).timestamp()
        end_ts = datetime.fromisoformat(end).timestamp()
    except Exception:
        start_ts = end_ts = datetime.now().timestamp()

    rounds = []
    pairs: dict[object, dict] = {}
    collector_result = ""
    for item in history:
        role = item.get("role")
        if role == "collector":
            collector_result = item.get("result") or ""
            rounds.append({"n": 0, "title": "Collector", "role": "collector", "result": collector_result})
        elif role == "planner":
            pairs.setdefault(item.get("step"), {})["planner"] = item.get("plan") or {}
        elif role == "operator":
            pairs.setdefault(item.get("step"), {})["operator"] = item.get("result") or ""

    tasks = [{
        "id": "t001",
        "title": "Collector 侦察",
        "detail": "端口/服务/Web/凭据",
        "status": "done" if collector_result else "pending",
        "created": start_ts,
        "started_at": start_ts,
        "ended_at": start_ts + 420,
        "worker": "collector",
        "from_facts": [],
        "produced": [f.get("id") for f in facts if f.get("id")],
        "result": collector_result[:2000],
    }]
    idx = 2
    offset = 430.0
    for n, step in enumerate(sorted(pairs, key=lambda x: (x is None, x)), 1):
        pair = pairs[step]
        plan = pair.get("planner") or {}
        text = str(pair.get("operator") or "")
        status = "failed" if any(k in text for k in ("失败", "not solved", "NOT SOLVED", "未拿到", "未取得")) else "done"
        rounds.append({
            "n": n,
            "title": "Round %d" % n,
            "role": "round",
            "planner": plan,
            "operator": text,
        })
        tasks.append({
            "id": "t%03d" % idx,
            "title": "Planner: " + str(plan.get("hypothesis") or "")[:80],
            "detail": str(plan.get("task") or ""),
            "status": status,
            "created": start_ts + offset,
            "started_at": start_ts + offset,
            "ended_at": start_ts + offset + 100,
            "worker": "operator",
            "from_facts": [],
            "produced": [],
            "result": text[:2000],
        })
        idx += 1
        offset += 110

    (run / "tasks.jsonl").write_text(
        "\n".join(json.dumps(t, ensure_ascii=False) for t in tasks) + "\n",
        encoding="utf-8",
    )
    (run / "rounds.json").write_text(
        json.dumps({"rounds": rounds}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (run / "run.json").write_text(json.dumps({
        "started_at": start_ts,
        "ended_at": end_ts,
        "elapsed_s": metrics.get("wall_s"),
        "finished": bool(metrics),
        "reason": "exported from min_loop history",
        "mode": "3-role",
        "facts": len(facts),
        "tasks": len(tasks),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("exported", run, "tasks", len(tasks), "rounds", len(rounds))
    try:
        subprocess.run([sys.executable, "-m", "bench.make_timeline", str(run)],
                       cwd=str(ROOT), check=False, timeout=120)
    except Exception as exc:
        print("timeline skipped:", exc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
