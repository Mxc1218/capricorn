"""跑一次编排（规划者 + N 执行者），并把实时状态写到 live/ 给调试台看。

    python -m agentlab.run_orch "拿下 localhost:8080 上的 flag" --workers 2 --minutes 10

2026-11-23 按 Cairn 的调度语义补了几件事（都对应一次真实事故）：
    · --preflight   起跑前先确认模型可用（e1-06/e2-01/e2-02：三次 10 分钟全废在 401 上）
    · --bootstrap   起跑先派一条兜底侦察方向（规划者不可靠是已知事实）
    · --probe-seconds / --max-chain-seconds  方向分档 + 方向寿命上限（Cairn 的两条判据）
    · --policy-file 授权闸门；不给就自动找 <workdir>/policy.json
"""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

from .board import Board
from .llm import LLM
from .orchestrator import Orchestrator

DEFAULT_BOOTSTRAP = "侦察与入口发现（起跑兜底）"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="agentlab.orchestrate")
    ap.add_argument("goal", nargs="?", default="", help="这次要达成的目标，一句话")
    # ★ 中文目标不要走批处理参数：cmd 按 GBK 解析 .bat，UTF-8 的中文会把后面的引号吃掉，
    #   结果所有命令行参数被并进 goal，静默退化成默认值。走文件最稳。
    ap.add_argument("--goal-file", default="", help="从 UTF-8 文件读目标（中文推荐用这个）")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--task-steps", type=int, default=10, help="0 = 不限步数，只靠时间预算")
    ap.add_argument("--task-seconds", type=int, default=300)
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--board", default="board.jsonl")
    ap.add_argument("--live-dir", default="live")
    ap.add_argument("--trace-dir", default="runs")
    ap.add_argument("--model", default=None)
    ap.add_argument("--mode", choices=["tick", "round"], default="tick", help="调度模式：tick=按槽位，round=旧的按轮")
    ap.add_argument("--flag-count", type=int, default=1, help="这题要收几个 flag（b 系列每题 4 个）")
    ap.add_argument("--seed-title", default="", help="起跑前先塞一条 P1 方向（续跑用）")
    ap.add_argument("--seed-detail", default="", help="那条方向的细节")
    ap.add_argument("--done-when", default="", help="这个文件一出现就收工（例如 <workdir>/flag.txt）")
    ap.add_argument("--check-url", default="", help="开跑前先探测这个 URL，不通就中止")
    ap.add_argument("--total-minutes", type=int, default=0, help="整轮总时长上限（分钟），0 = 不限")

    # ── 新增：按 Cairn 的调度语义 ──────────────────────────────────
    ap.add_argument("--preflight", choices=["on", "off"], default="on",
                    help="起跑前用一次极小的调用确认模型可用（默认 on）")
    ap.add_argument("--bootstrap", default=DEFAULT_BOOTSTRAP,
                    help="起跑兜底方向；空字符串 = 不启用")
    ap.add_argument("--probe-seconds", type=int, default=0,
                    help="没产出过的方向先给这么长的短片（0 = 不分档，全部给 --task-seconds）")
    ap.add_argument("--max-chain-seconds", type=int, default=1800,
                    help="同一方向的总存活上限；零产出且超限就不再派发（0 = 不限）")
    ap.add_argument("--no-conclude", action="store_true",
                    help="关掉超时收尾（默认开：到点先用一次 note 抢救已确认的结论）")
    ap.add_argument("--reserve-seconds", type=float, default=45.0,
                    help="给收尾/写报告留的预算，任务不许吃光")
    ap.add_argument("--policy-file", default="", help="授权策略 JSON；不给就自动找 <workdir>/policy.json")
    ap.add_argument("--audit-log", default="", help="审计日志路径（JSONL；默认 <workdir>/policy_audit.jsonl）")
    ap.add_argument("--no-policy", action="store_true", help="显式关闭授权闸门（不建议）")
    ap.add_argument("--experience-dir", default="",
                    help="经验库目录；不给就用 AGENTLAB_EXPERIENCE_DIR 或 ~/.agentlab/experience")
    ap.add_argument("--no-experience", action="store_true", help="不提取/不加载历史案例")
    ap.add_argument("--inject-experience", action="store_true",
                    help="把已验证的规则注入执行者（默认关：目前没有任何卡通过验证）")
    ap.add_argument("--scout", action="store_true",
                    help="常驻侦察：始终保留一条低优先级侦察任务，持续扩攻击面")
    args = ap.parse_args(argv)

    goal = args.goal
    if args.goal_file:
        goal = Path(args.goal_file).read_text(encoding="utf-8").strip()
    if not goal:
        print("缺少目标：给一个参数，或用 --goal-file")
        return 2

    key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not key:
        print("缺少 DEEPSEEK_API_KEY")
        return 2

    if os.environ.get("AGENTLAB_NO_EXPERIENCE") == "1":
        args.no_experience = True

    workdir = Path(args.workdir).resolve()

    # ★ 起跑前先确认模型活着。这一条对应真实事故：2026-11-23 的批量跑分里，
    #   有三次是"10 分钟 0 任务 0 事实"，prompts 目录全空 —— 事后只能反推是鉴权/配额问题。
    #   机器不该替人数这种事，花 1 秒试一下就知道了。
    if args.preflight == "on":
        try:
            probe = LLM(api_key=key, model=args.model, timeout=30, retries=1).chat(
                [{"role": "user", "content": "这是一次连通性检查，只回复 OK"}])
            preview = ((probe.message.get("content") or "").strip() or "(空)")[:20]
            print("[preflight] 模型可用：%s" % preview, flush=True)
        except Exception as exc:
            print("[preflight] 模型不可用，已中止（不要用 10 分钟预算去验证这件事）：%s" % exc, flush=True)
            return 3

    # ★ 开跑前先确认目标活着。这一条是血的教训：
    #   靶场崩了以后，执行者不会说"目标不可达"，而是去翻 docker / wsl / 路由表，
    #   十分钟烧完才失败。机器不该替人数这种事。
    if args.check_url:
        import urllib.request
        # ★ 必须绕开系统代理：这台机器上 HTTP_PROXY 指向 Clash，
        #   打内网/靶机时它会代答一个 502，看起来像"目标挂了"。
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(args.check_url, timeout=6) as resp:
                print("目标可达：%s → HTTP %s" % (args.check_url, resp.status))
        except Exception as exc:
            print("目标不可达，已中止：%s（%s）" % (args.check_url, exc))
            return 3

    live_dir = Path(args.live_dir)
    if live_dir.exists():
        for stale in live_dir.glob("*.json"):
            stale.unlink(missing_ok=True)   # 上一轮的残留会冒充"正在跑"

    board = Board(Path(args.board))

    # ★ 授权闸门：策略从文件来，规划者拿不到它，也就改不了它。
    policy = None
    policy_path = args.policy_file
    if not policy_path and (workdir / "policy.json").exists():
        policy_path = str(workdir / "policy.json")
    audit_path = args.audit_log or str(workdir / "policy_audit.jsonl")
    if policy_path and not args.no_policy:
        from .policy import Policy

        policy = Policy.from_file(policy_path)
        print("[policy] 已加载 %s：授权目标=%s；shell=%s"
              % (policy_path, list(policy.allowed_hosts) or "空", policy.allow_shell), flush=True)
    elif args.no_policy:
        print("[policy] 已显式关闭（--no-policy）")

    # ★ 规划者和执行者各一个记录器：调提示词时要能分开看，混在一起等于没有
    from .promptlog import PromptRecorder

    prompt_dir = workdir / "prompts"
    planner_rec = PromptRecorder(prompt_dir, role="planner")
    worker_rec = PromptRecorder(prompt_dir, role="worker")

    shell_timeout = float(os.environ.get("AGENTLAB_SHELL_TIMEOUT", "60") or 60)

    # ★ 经验库：把成功 run 截出来的同类结论注入执行者 brief。默认开，--no-experience 可关。
    # ★ 默认不注入：案例卡含原题解法，规则卡全部 unverified。
    #   只有显式 --inject-experience 才把目录交给编排器（它还会再过滤 validated+inject）。
    experience_dir = ""
    if args.inject_experience and not args.no_experience:
        experience_dir = (args.experience_dir or os.environ.get("AGENTLAB_EXPERIENCE_DIR")
                          or str(Path.home() / ".agentlab" / "experience"))
        try:
            from .experience import load_cards
            print("[experience] 注入已开启：%d 张卡（只有已验证规则会生效）"
                  % len(load_cards(experience_dir)), flush=True)
        except Exception:
            pass
    orch = Orchestrator(
        llm=LLM(api_key=key, model=args.model, recorder=worker_rec),
        board=board,
        workdir=workdir,
        workers=args.workers,
        max_rounds=args.rounds,
        steps_per_task=args.task_steps,
        seconds_per_task=args.task_seconds,
        trace_dir=Path(args.trace_dir),
        live_dir=Path(args.live_dir),
        total_seconds=int(args.total_minutes) * 60,
        mode=args.mode,
        flag_count=args.flag_count,
        done_when=args.done_when,
        seed_tasks=([(args.seed_title, args.seed_detail)] if args.seed_title else []),
        planner_llm=LLM(api_key=key, model=args.model, recorder=planner_rec),
        policy=policy,
        audit_path=audit_path,
        bootstrap_title=args.bootstrap,
        bootstrap_detail=("%s\n先做一次最基础的侦察：端口、Web 指纹、常见入口。"
                          "注意记录覆盖边界：哪些面是系统验证过的（完整端口、系统枚举），"
                          "哪些只是手工点过；把'还没系统看过的面'写成 note。"
                          "不要只扎进第一个入口，也不要为了快而跳过覆盖记录。" % args.bootstrap),
        probe_seconds=args.probe_seconds,
        max_chain_seconds=args.max_chain_seconds,
        conclude=not args.no_conclude,
        reserve_seconds=args.reserve_seconds,
        shell_timeout=shell_timeout,
        experience_dir=experience_dir,
        scout=args.scout,
    )
    t0 = time.time()
    report = orch.run(goal)
    print("=" * 60)
    for r in report.rounds:
        print("第 %d 轮：%s" % (r.index, r.plan_reason[:80]))
        for t in r.dispatched:
            print("   [%s] %s → %s" % (t.status, t.title, (t.result or "")[:100]))
    print("=" * 60)
    print("结束: %s（%s）耗时 %.0fs" % ("已达成" if report.finished else "未达成",
                                     report.reason[:80], time.time() - t0))
    if report.planner_error:
        print("规划者最后一次失败：%s" % report.planner_error[:200])
    if report.merged_duplicates or report.chain_cancelled:
        print("方向去重 %d 条、方向结案 %d 条" % (report.merged_duplicates, report.chain_cancelled))
    if getattr(report, "experience_injected", 0):
        print("经验注入：%d 条任务带了历史经验" % report.experience_injected)
    print("黑板 %d 条：%s" % (len(board.all()), Path(args.board).resolve()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
