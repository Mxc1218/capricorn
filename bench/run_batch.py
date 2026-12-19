"""按顺序跑一组 TSecBench 题，并把每次的开始/结束/结果写成台账。

与 bench/batch.py 的区别：
    · 凭据从 JSON 配置读（不写进脚本、不落进仓库）；
    · 每题的分钟数可单独指定（a-05 给 25 分钟，其余 10 分钟）；
    · 每次的 stdout 落盘、退出码和 run.json 记进 status.jsonl —— 中途失败也能看出停在哪。

用法：
    python -m bench.run_batch --config <cred.json> \
        --codes e1-01:10 e1-02:10 ... a-05:25 \
        --out bench/runs/_batch-20261208
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def deepseek_key() -> str:
    """从 DSH 凭据库取 key —— 不打印、不写盘。"""
    import yaml

    p = Path.home() / ".dsh" / ".credentials.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    key = (data.get("refs") or {}).get("DEEPSEEK_API_KEY") or ""
    if not key:
        raise SystemExit("凭据库里没有 DEEPSEEK_API_KEY")
    return key


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True, help="JSON：{base_url, token}")
    ap.add_argument("--codes", nargs="+", required=True, help="形如 e1-01:10 a-05:25")
    ap.add_argument("--out", default="bench/runs/_batch")
    ap.add_argument("--engine", default="wsl")
    args = ap.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    env = dict(os.environ)
    env.update({
        "BENCHMARK_BASE_URL": cfg["base_url"],
        "BENCHMARK_TOKEN": cfg["token"],
        "DEEPSEEK_API_KEY": deepseek_key(),
        "AGENTLAB_SHELL": "wsl",
        "AGENTLAB_SHELL_TIMEOUT": "180",
    })

    out = ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    status = out / "status.jsonl"
    plan = []
    for item in args.codes:
        code, _, minutes = item.partition(":")
        plan.append((code, int(minutes or 10)))

    print("计划 %d 题：%s" % (len(plan), ", ".join("%s/%dm" % p for p in plan)), flush=True)
    for i, (code, minutes) in enumerate(plan, 1):
        t0 = time.time()
        log = out / ("%s.log" % code)
        print("[%d/%d] %s 起（%d 分钟）" % (i, len(plan), code, minutes), flush=True)
        try:
            p = subprocess.run(
                [sys.executable, "-m", "bench.run_one", "--code", code,
                 "--minutes", str(minutes), "--engine", args.engine],
                cwd=str(ROOT), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace",
                timeout=minutes * 60 + 900,
            )
            rc, stdout, stderr = p.returncode, p.stdout or "", p.stderr or ""
        except subprocess.TimeoutExpired as exc:
            rc, stdout, stderr = 124, (exc.stdout or ""), "subprocess timeout"
        except Exception as exc:  # noqa: BLE001
            rc, stdout, stderr = 125, "", "%s: %s" % (type(exc).__name__, exc)
        log.write_text((stdout or "") + "\n[stderr]\n" + (stderr or ""), encoding="utf-8")

        run_dir = ROOT / "bench" / "runs" / code
        run_meta, flags = {}, ""
        try:
            run_meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        except Exception:
            pass
        try:
            flags = (run_dir / "flag.txt").read_text(encoding="utf-8").strip()
        except Exception:
            pass
        rec = {
            "code": code, "minutes": minutes, "rc": rc,
            "start": time.strftime("%H:%M:%S", time.localtime(t0)),
            "end": time.strftime("%H:%M:%S"),
            "elapsed_s": round(time.time() - t0, 1),
            "finished": run_meta.get("finished"),
            "reason": (run_meta.get("reason") or "")[:120],
            "planner_error": (run_meta.get("planner_error") or "")[:120],
            "flags": [f for f in flags.splitlines() if f.strip()][:4],
        }
        with status.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print("[%d/%d] %s 止 rc=%s finished=%s flags=%s"
              % (i, len(plan), code, rc, rec["finished"], rec["flags"]), flush=True)

    print("全部结束：%s" % status, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
