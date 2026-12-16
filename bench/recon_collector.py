#!/usr/bin/env python3
"""Collector-only run: structured ReconBundle + assets.json."""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import time
import yaml

from agentlab.llm import LLM
from agentlab.loop import Agent
from agentlab.tools import board_registry
from agentlab.board import Board


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True)
    ap.add_argument("--goal", default="root flag")
    ap.add_argument("--work", required=True)
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--model", default=os.environ.get("COLLECTOR_MODEL", "deepseek-v4.1-flash"))
    args = ap.parse_args()

    work = pathlib.Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    (work / "traces").mkdir(exist_ok=True)
    os.environ["MINLOOP_TARGET"] = args.target
    os.environ["MINLOOP_GOAL"] = args.goal
    os.environ["MINLOOP_PROFILE"] = "v001"

    key = os.environ.get("OPENCODE_API_KEY", "").strip()
    base_url = os.environ.get("MINLOOP_BASE_URL", "https://opencode.ai/inference/go/v1").strip()
    if not key:
        key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not key:
            cred = yaml.safe_load((pathlib.Path.home() / ".dsh" / ".credentials.yaml").read_text(encoding="utf-8")) or {}
            key = (cred.get("refs") or {}).get("DEEPSEEK_API_KEY") or ""
        base_url = "https://api.deepseek.com"
    if not key:
        raise SystemExit("no OPENCODE_API_KEY or DEEPSEEK_API_KEY")

    board = Board(work / "board.jsonl")
    llm = LLM(api_key=key, model=args.model, base_url=base_url)
    reg = board_registry(work, board, task_id="collector")

    prompt = """你是 Collector，只做侦察，不做利用。
目标：%s；最终目标：%s。
只允许：端口/服务探测、Web 目录/隐藏文件/备份探测、页面内容读取、凭据/私钥发现。
禁止：爆破、登录利用、写目标。
只基于本轮实测；禁止读取其他 run、父目录、历史 SUMMARY/资产文件。

这次唯一的交付物是结构化资产，不是一段总结。必须优先使用：
- record_recon_node：Host / Service / Endpoint / Identity / Secret / Artifact / Evidence
- record_recon_edge：exposes / serves / has_input / mentioned_in / found_in / supports / related_to
- record_recon_question
- record_recon_negative
结束时必须调用 finalize_recon，生成 assets.json。

要求：
1. 产品/版本放 Service.attributes；用户名/人名/邮箱放 Identity；表单/登录/API 放 Endpoint。
2. 关键信息不要只写 note；note 只做补充说明。
3. 至少记录：目标 Host、所有开放 Service、Web Endpoint、发现的所有 Identity、发现的关键 Artifact、证据。
4. 对每个关键事实写 evidence（可以是 fact id，如 f003）。
5. record_recon_edge 的 source/target 必须使用 record_recon_node 返回的 id。
6. 完成后 finalize_recon。

工作目录：%s
""" % (args.target, args.goal, work)
    (work / "collector_prompt.txt").write_text(prompt, encoding="utf-8")
    t0 = time.time()
    res = Agent(llm=llm, registry=reg, max_steps=0, trace_dir=work / "traces",
                 deadline_s=args.minutes * 60, board=board, task_id="collector").run(prompt)
    wall = time.time() - t0
    (work / "collector_answer.txt").write_text(res.answer or "", encoding="utf-8")
    try:
        from agentlab.recon import save_assets
        bp = work / "recon_bundle.json"
        if bp.exists() and not (work / "assets.json").exists():
            save_assets(bp)
    except Exception:
        pass
    usage = res.usage
    metrics = {
        "wall_s": wall,
        "model": args.model,
        "calls": len(res.steps),
        "usage": usage.__dict__ if hasattr(usage, "__dict__") else str(usage),
        "answer_chars": len(res.answer or ""),
    }
    (work / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "work": str(work), "wall_s": wall, "steps": len(res.steps)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
