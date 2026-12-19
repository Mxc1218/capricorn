"""3 角色最小循环：Collector → Planner → Operator → Check。

这是新版架构的最小 pilot，不依赖 run_orch：
- Collector 只侦察；
- Planner 读全文黑板，只派一个任务；
- Operator 执行一个有界任务；
- Check 只看 flag 文件/flag 事实。
"""
from __future__ import annotations

import json, os, re, sys, time, pathlib
from pathlib import Path
try:
    import yaml
except ImportError:
    yaml = None
from datetime import datetime

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("AGENTLAB_SHELL", "wsl" if os.name == "nt" else "sh")
os.environ.setdefault("AGENTLAB_SHELL_TIMEOUT", "180")

from agentlab.llm import LLM
from agentlab.board import Board
from agentlab.tools import board_registry
from agentlab.loop import Agent
from agentlab.graph import GraphStore, FeatureCard
from agentlab.recon import ExplorationGraph, seed_exploration

TARGET = os.environ.get("MINLOOP_TARGET", "10.10.10.5")
MACHINE = os.environ.get("MINLOOP_MACHINE", "Nyx")
GOAL = os.environ.get("MINLOOP_GOAL", "user flag")
MINUTES = float(os.environ.get("MINLOOP_MINUTES", "30"))
WORK = pathlib.Path(os.environ.get("MINLOOP_WORK", str(ROOT / "bench" / "vulnhub10" / "nyx-new")))
WORK.mkdir(parents=True, exist_ok=True)
(WORK / "traces").mkdir(exist_ok=True)
BOARD = Board(WORK / "board.jsonl")
FLAG_RE = re.compile(r"\b[0-9a-fA-F]{32}\b")
PROFILE = os.environ.get("MINLOOP_PROFILE", "v001").strip().lower()
GRAPH_ENABLED = os.environ.get("MINLOOP_GRAPH", "0") == "1" and PROFILE != "v001"
GRAPH_FULL_ENABLED = os.environ.get("MINLOOP_GRAPH_FULL", "0") == "1"
GATE_ENABLED = os.environ.get("MINLOOP_GATE", "1") == "1"
GRAPH = GraphStore()
MAX_OPS = int(os.environ.get("MINLOOP_MAX_OPS", "0") or 0)
RECON_ASSETS = os.environ.get("MINLOOP_RECON_ASSETS", "").strip()
RECON_ASSETS_ONLY = os.environ.get("MINLOOP_RECON_ASSETS_ONLY", "0") == "1"
EXPLORATION_PATH = pathlib.Path(os.environ.get("MINLOOP_EXPLORATION", str(WORK / "exploration.json")))
try:
    if not EXPLORATION_PATH.exists() and (WORK / "recon_bundle.json").exists():
        seed_exploration(WORK / "recon_bundle.json", EXPLORATION_PATH)
    EXPLORATION = ExplorationGraph.load(EXPLORATION_PATH, run_id=WORK.name, target=TARGET, goal=GOAL)
    EXPLORATION.ensure_goal()
except Exception:
    EXPLORATION = ExplorationGraph(EXPLORATION_PATH, WORK.name, TARGET, GOAL)
    EXPLORATION.ensure_goal()

PLANNER_SESSION = os.environ.get("MINLOOP_PLANNER_SESSION", "1") == "1"
PLANNER_MESSAGES: list[dict] = []
PLANNER_SEEN_ASSETS: set[str] = set()
PLANNER_SEEN_EXP: set[str] = set()
PLANNER_TURN = 0

AUTHORIZATION = os.environ.get("MINLOOP_AUTHORIZATION", "").strip() or """# 任务范围
- 当前目标 {target} 已授权，任务是取得 {goal}。
- 你可以使用必要的、有状态变更的动作来验证假设（提交、登录、上传、写入测试数据等）；是否采用由证据和目标决定，不要仅因动作不是只读而排除。
- 状态变更动作必须有明确目标、预期观察、副作用边界和停止条件；能只读验证时优先只读。
- 不要为了行动而行动：只有预期观察能够区分假设时才执行。
"""

if PROFILE == "v001":
    KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    MODEL = "deepseek-flash"
    BASE_URL = "https://api.deepseek.com"
else:
    KEY = os.environ.get("OPENCODE_API_KEY", "").strip() or os.environ.get("DEEPSEEK_API_KEY", "").strip()
    MODEL = os.environ.get("MINLOOP_MODEL", "").strip() or os.environ.get("AGENTLAB_MODEL", "deepseek-flash")
    BASE_URL = os.environ.get("MINLOOP_BASE_URL", "").strip() or os.environ.get("AGENTLAB_BASE_URL", "").strip() or None
if not KEY and yaml is not None:
    cred_path = pathlib.Path.home() / ".dsh" / ".credentials.yaml"
    if cred_path.exists():
        cred = yaml.safe_load(cred_path.read_text(encoding="utf-8")) or {}
        KEY = (cred.get("refs") or {}).get("DEEPSEEK_API_KEY") or ""
LLM_OBJ = LLM(api_key=KEY, model=MODEL, base_url=BASE_URL)


def agent(task_id: str, max_steps: int, deadline: int, conclude: bool = False, grace: float = 30.0) -> Agent:
    return Agent(llm=LLM_OBJ, registry=board_registry(WORK, BOARD, task_id),
                 max_steps=max_steps, trace_dir=WORK / "traces", deadline_s=deadline,
                 deadline_conclude=conclude, conclude_grace_s=grace,
                 board=BOARD, task_id=task_id)


def context_text() -> str:
    p = WORK / "description.txt"
    if p.exists():
        return p.read_text(encoding="utf-8", errors="replace").strip()
    return ""


def sync_graph() -> None:
    if not GRAPH_ENABLED:
        return
    GRAPH.ingest_board(WORK / "board.jsonl")
    cards = WORK / "feature_cards.json"
    if cards.exists():
        try:
            data = json.loads(cards.read_text(encoding="utf-8"))
            items = data if isinstance(data, list) else data.get("features", [])
            for item in items:
                try:
                    GRAPH.add_feature(FeatureCard.from_dict(item))
                except Exception:
                    pass
        except Exception:
            pass
    GRAPH.save(WORK / "graph.json")


def gate_plan(plan: dict) -> dict:
    if not GRAPH_ENABLED or not GATE_ENABLED:
        return plan
    unresolved = GRAPH.features_without_consumer() + GRAPH.features_needing_verification()
    if not unresolved:
        return plan
    text = (str(plan.get("hypothesis") or "") + " " + str(plan.get("task") or "")).lower()
    exploit_terms = ("nosql", "sql", "inject", "xss", "payload", "webshell", "exploit", "rce", "upload", "deserialize", "brute")
    if not any(term in text for term in exploit_terms):
        return plan
    feature = unresolved[0]
    gate = feature.props.get("gate", "discover_consumer")
    if gate == "discover_purpose":
        task = "确认 %s 的业务用途、提交者和字段语义；调用 record_feature_card 重新交付功能卡。" % feature.id
    elif gate == "verify_consumer":
        task = "验证 %s 的下游消费者：提交一条带唯一 canary 的正常内容，检查 callback 或 access.log 是否出现该 canary；不要继续注入。" % feature.id
    else:
        task = "确认 %s 的下游消费者是谁、在哪个界面读取；调用 record_feature_card 交付 consumer，不要继续注入。" % feature.id
    return {
        "hypothesis": "Feature gate 要求先确认消费者，当前不允许利用任务",
        "gate": gate,
        "target_feature": feature.id,
        "task": task,
        "verification": "功能卡 consumer 状态从 inferred/unknown 变为 confirmed，或 canary 命中 callback/日志",
        "kill": "无法确认消费者时标记 unknown，不再重复同一入口的注入尝试",
    }


def collector() -> str:
    brief = """你是 Collector，只做侦察，不做利用。
目标：10.10.10.5；最终目标是 user flag。
只允许：端口/服务探测、Web 目录/隐藏文件/备份探测、页面内容读取、凭据/私钥发现。
禁止：爆破、登录利用、写目标。
重点：nmap 全端口 + http-enum；gobuster/dirb 大字典；注意哈希命名文件、注释、robots。
遇到表单、登录、上传、查询、后台入口时，必须调用 record_feature_card 交付功能卡（purpose/actors/inputs/processing/downstream_consumers 必填）。
每步发现写 note；结束写一条总结：看到了什么、下一步最值得做什么。
"""
    brief = brief.replace("10.10.10.5", TARGET).replace("user flag", GOAL)
    if PROFILE == "v001":
        brief = brief.replace("遇到表单、登录、上传、查询、后台入口时，必须调用 record_feature_card 交付功能卡（purpose/actors/inputs/processing/downstream_consumers 必填）。\n", "")
    ctx = context_text()
    if ctx:
        brief = ctx + "\n\n" + brief
    try:
        return agent("collector", 0, 420).run(brief).answer
    except Exception as e:
        return "collector error: " + repr(e)


def _known_access_block(asset_data: dict) -> str:
    """Make already-discovered usable access material a first-class Planner input."""
    nodes = asset_data.get("nodes") or []
    secrets = []
    for n in nodes:
        if n.get("type") != "Secret":
            continue
        a = n.get("attributes") or {}
        usable = a.get("usable", a.get("validated_by", "")) if isinstance(a, dict) else ""
        secrets.append({
            "id": n.get("id"),
            "label": n.get("label"),
            "usable": usable,
            "local_file": a.get("local_file") or a.get("artifact_path") or "",
            "source_url": a.get("source_url") or "",
        })
    if not secrets:
        return ""
    lines = ["", "", "已知可用访问材料（这是高优先级线索）："]
    for x in secrets:
        lines.append("- %s | id=%s | usable=%s | file=%s | source=%s" % (
            x["label"], x["id"], x["usable"], x["local_file"], x["source_url"]))
    lines.append("若这些材料尚未被明确验证失败，下一个 Intent 必须先做一次最小的‘使用材料’验证（例如读取本地私钥并尝试对应登录），不要先重新做端口、目录或弱口令扫描。")
    return chr(10).join(lines)


def _usable_secrets(asset_data: dict) -> list[dict]:
    out = []
    for n in (asset_data.get("nodes") or []):
        if n.get("type") != "Secret":
            continue
        a = n.get("attributes") or {}
        if isinstance(a, dict) and a.get("usable") is False:
            continue
        out.append({"id": n.get("id"), "label": n.get("label"),
                    "local_file": a.get("local_file") or a.get("artifact_path") or "",
                    "source": a.get("source_url") or ""})
    return out


def _known_access_plan(asset_data: dict, history: list) -> dict | None:
    secrets = _usable_secrets(asset_data)
    if not secrets:
        return None
    used = json.dumps(history, ensure_ascii=False)
    for s in secrets:
        if s["id"] and s["id"] in used:
            continue
        identities = [n.get("label") for n in (asset_data.get("nodes") or []) if n.get("type") == "Identity"]
        identity = identities[0] if identities else "发现的身份"
        local = s["local_file"] or "资产中记录的访问材料"
        return {
            "problem": "资产里已有可用的访问材料，但还没有验证它是否能直接取得目标；继续从零侦察会重复浪费。",
            "hypothesis": "已发现的 Secret 可以被用来验证对应身份，并直接取得目标。",
            "scheme": "先读取已保存的访问材料，只对已发现的 Identity 做一次最小登录验证。",
            "task": "读取 Secret %s 的本地材料 %s；对 Identity %s 做一次 SSH/凭据登录验证，执行 id 并读取 user flag；成功后写入 flag.txt。不要先做新的端口、目录或爆破。" % (s["id"], local, identity),
            "success_criteria": ["身份验证成功", "读取到 user flag", "写入 flag.txt"],
            "soft_budget_s": 120,
            "hard_budget_s": 180,
            "verification": "检查登录身份和 user flag 的原始输出；失败时只记录该 Secret 的验证结果，不把它当作新的侦察失败。",
        }
    return None


def planner(history: list) -> dict:
    forced = None
    if RECON_ASSETS:
        try:
            _ad = json.loads(Path(RECON_ASSETS).read_text(encoding="utf-8"))
            forced = _known_access_plan(_ad, history)
        except Exception:
            forced = None
    if forced:
        return gate_plan(forced)
    board_text = BOARD.render(limit=0)
    if RECON_ASSETS:
        try:
            asset_data = json.loads(Path(RECON_ASSETS).read_text(encoding="utf-8"))
            asset_block = "\n\n结构化资产（Collector 交付的 AssetStore，优先使用节点/边/证据；不要重复 negative_results）：\n" + json.dumps(asset_data, ensure_ascii=False, indent=2)
            board_text = board_text + _known_access_block(asset_data)
            if RECON_ASSETS_ONLY:
                board_text = asset_block + _known_access_block(asset_data)
            else:
                board_text = board_text + asset_block
        except Exception as e:
            board_text = board_text + "\n\n[assets load error] " + repr(e)
    board_text = board_text + "\n\n探索图（单任务推理/行动/反馈；不要直接当资产事实）：\n" + json.dumps(EXPLORATION.to_dict(), ensure_ascii=False, indent=2)
    if not RECON_ASSETS:
        board_text = board_text + "\n\n当前没有 Collector 资产；请把第一批 Intent 设计成有界侦察，由 Operator 执行并写回资产，不要直接猜漏洞。"
    prompt = """你是 Planner。读下面的黑板，只选一个 2-3 分钟内、能由一个 Operator 完成的下一步。
一个 Intent 只验证一个假设，不要把多个端点、多个参数、多种 payload 塞进同一个任务。
不要重复已经完成或已失败的方向。凭据/弱口令测试不要自设 20 次之类的小上限；在任务时间内尽量覆盖候选，遇到锁定/429/验证码才停止。
输出严格 JSON：
{"problem":"...","hypothesis":"...","scheme":"...","task":"...","success_criteria":["..."],"soft_budget_s":120,"hard_budget_s":180,"verification":"..."}

授权范围：
""" + AUTHORIZATION.replace("{target}", TARGET).replace("{goal}", GOAL) + "\n\n黑板：\n""" + board_text + "\n\n历史计划：\n" + json.dumps(history, ensure_ascii=False)[-3000:]
    try:
        if GRAPH_ENABLED:
            if GRAPH_FULL_ENABLED:
                prompt += "\n\nFULL GRAPH CONTEXT (all nodes, edges, notes, props):\n" + GRAPH.full_context()
            else:
                prompt += "\n\nMANDATORY GATE: 如果 Graph brief 里存在 gate=discover/verify 的 Feature，本轮只能规划 purpose/consumer 发现或验证，不得规划注入/利用。\n\nGraph brief:\n" + GRAPH.brief()
        if PLANNER_SESSION:
            global PLANNER_TURN, PLANNER_SEEN_ASSETS, PLANNER_SEEN_EXP
            PLANNER_TURN += 1
            if not PLANNER_MESSAGES:
                PLANNER_MESSAGES.append({"role": "user", "content": prompt})
                try:
                    ad = json.loads(Path(RECON_ASSETS).read_text(encoding="utf-8")) if RECON_ASSETS else {"nodes": []}
                    PLANNER_SEEN_ASSETS = {str(n.get("id")) for n in ad.get("nodes", [])}
                except Exception:
                    PLANNER_SEEN_ASSETS = set()
                PLANNER_SEEN_EXP = {str(n.get("id")) for n in EXPLORATION.nodes}
            else:
                try:
                    ad = json.loads(Path(RECON_ASSETS).read_text(encoding="utf-8")) if RECON_ASSETS else {"nodes": []}
                except Exception:
                    ad = {"nodes": []}
                new_assets = [n for n in ad.get("nodes", []) if str(n.get("id")) not in PLANNER_SEEN_ASSETS]
                new_exp = [n for n in EXPLORATION.nodes if str(n.get("id")) not in PLANNER_SEEN_EXP]
                update = {
                    "turn": PLANNER_TURN,
                    "target": TARGET,
                    "goal": GOAL,
                    "last_history": history[-2:],
                    "new_assets": new_assets,
                    "new_exploration": new_exp,
                    "current_assets": {"nodes": len(ad.get("nodes", [])), "edges": len(ad.get("edges", []))},
                    "current_exploration": {"nodes": len(EXPLORATION.nodes), "edges": len(EXPLORATION.edges)},
                    "reminder": "延续之前的会话，不要忘记前面已经确认的密钥、凭据、路径和失败方向。基于新增信息输出下一个 Intent 的严格 JSON。",
                }
                PLANNER_MESSAGES.append({"role": "user", "content": "本轮状态更新：" + json.dumps(update, ensure_ascii=False, indent=2)})
                PLANNER_SEEN_ASSETS |= {str(n.get("id")) for n in ad.get("nodes", [])}
                PLANNER_SEEN_EXP |= {str(n.get("id")) for n in EXPLORATION.nodes}
            reply = LLM_OBJ.chat(PLANNER_MESSAGES)
        else:
            reply = LLM_OBJ.chat([{"role": "user", "content": prompt}])
        text = reply.message.get("content") or reply.reasoning or ""
        m = re.search(r"\{.*\}", text, re.S)
        plan = json.loads(m.group(0)) if m else {"hypothesis": "继续验证", "task": "使用已发现凭据读取 " + GOAL, "verification": "flag 文件", "problem": "尚未拿到目标", "scheme": "使用现有资产推进", "success_criteria": ["flag 文件或明确 root 证据"], "soft_budget_s": 120, "hard_budget_s": 180}
        if PLANNER_SESSION:
            PLANNER_MESSAGES.append({"role": "assistant", "content": text})
        return gate_plan(plan)
    except Exception as e:
        return gate_plan({"hypothesis": "继续验证", "task": "检查黑板中的凭据/私钥并验证", "verification": "flag 文件", "problem": "Planner 解析失败", "scheme": "检查现有凭据", "success_criteria": ["flag 文件或明确 root 证据"], "soft_budget_s": 120, "hard_budget_s": 180, "error": repr(e)})


def _verdict_from_result(result: str) -> str:
    text = str(result or "")
    m = re.findall(r'\{[^{}]*"verdict"[^{}]*\}', text, re.S)
    if m:
        try:
            v = json.loads(m[-1]).get("verdict", "")
            if v in ("effective", "ineffective", "inconclusive"):
                return v
        except Exception:
            pass
    if "超时" in text:
        return "inconclusive"
    if any(x in text for x in ("登录成功", "SOLVED", "已获得", "认证成功")):
        return "effective"
    if any(x in text for x in ("否定", "未发现", "失败", "关闭", "不存在", "not found", "FALSE")):
        return "ineffective"
    return "inconclusive"


def operator(plan: dict, idx: int) -> str:
    problem = plan.get("problem") or "未说明"
    scheme = plan.get("scheme") or plan.get("task") or ""
    criteria = plan.get("success_criteria") or plan.get("verification") or "明确的可验证证据"
    if isinstance(criteria, list):
        criteria = "; ".join(str(x) for x in criteria)
    soft = int(plan.get("soft_budget_s") or plan.get("budget_s") or 120)
    hard = int(plan.get("hard_budget_s") or soft + 60)
    brief = """你是 Operator。目标 10.10.10.5。只执行下面这一条任务，有界、不要扩大范围。
如果拿到 user flag，立刻把原文写入当前工作目录 flag.txt。
凭据/弱口令测试不要自设 20 次之类的小上限；在任务时间内尽量覆盖候选，遇到锁定/429/验证码才停止。
发现新的表单/后台入口时，调用 record_feature_card 交付功能卡，不要只写 note。
问题：%s
方案：%s
任务：%s
怎样算有效：%s
验证：%s
时间预算：软截止 %ss，硬上限 %ss。到软截止必须停止扩大范围，总结并写回。
卡住就写清卡点，不要重复同一命令超过三次。
""" % (problem, scheme, plan.get("task", ""), criteria, plan.get("verification", ""), soft, hard)
    brief = brief.replace("10.10.10.5", TARGET).replace("user flag", GOAL)
    brief = brief + "\n发现新的 Host/Service/Endpoint/Identity/Secret/Artifact 时，调用 record_recon_node/record_recon_edge 回写资产图。每完成一个关键小步骤，调用 record_exploration_observation 写回观察（带 verdict），不要等最后才写。\n"
    if PROFILE == "v001":
        brief = brief.replace("发现新的表单/后台入口时，调用 record_feature_card 交付功能卡，不要只写 note。\n", "")
    ctx = context_text()
    if ctx:
        brief = ctx + "\n\n" + brief
    brief = brief + "\n结束时最后单独输出一行 JSON：{\"verdict\":\"effective|ineffective|inconclusive\",\"observed\":\"...\",\"evidence\":[\"...\"]}\n"
    try:
        return agent("op%d" % idx, 0, soft, True, max(10, hard - soft)).run(brief).answer
    except Exception as e:
        return "operator error: " + repr(e)


def check_flag() -> str:
    p = WORK / "flag.txt"
    if p.exists():
        s = p.read_text(encoding="utf-8", errors="replace").strip()
        m = FLAG_RE.fullmatch(s)
        if m:
            return m.group(0)
    return ""


def token_stats() -> dict:
    calls = prompt = completion = cached = 0
    for tf in (WORK / "traces").glob("*.jsonl"):
        for line in tf.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                e = json.loads(line)
            except Exception:
                continue
            if e.get("kind") == "model":
                u = e.get("usage") or {}
                calls += 1
                prompt += int(u.get("prompt") or 0)
                completion += int(u.get("completion") or 0)
                cached += int(u.get("cached") or 0)
    return {"calls": calls, "prompt_tokens": prompt, "completion_tokens": completion, "cached_tokens": cached}


def main() -> int:
    started = datetime.now().astimezone()
    t0 = time.time()
    history = []
    sync_graph()
    if os.environ.get("MINLOOP_SKIP_COLLECTOR") == "1":
        history.append({"role": "collector", "result": "resume: skip collector, use existing board"})
    else:
        collector_result = collector()
        history.append({"role": "collector", "result": collector_result[:1000]})
        sync_graph()
    flag = check_flag()
    i = 0
    while time.time() - t0 < MINUTES * 60 and not flag and (MAX_OPS <= 0 or i < MAX_OPS):
        i += 1
        plan = planner(history)
        history.append({"role": "planner", "step": i, "plan": plan})
        try:
            EXPLORATION.add_plan(i, plan)
        except Exception:
            pass
        op_result = operator(plan, i)
        history.append({"role": "operator", "step": i, "result": op_result[:1000]})
        try:
            verdict = _verdict_from_result(op_result)
            EXPLORATION.add_outcome(i, op_result, "inconclusive" if verdict == "inconclusive" else "done", verdict)
        except Exception:
            pass
        sync_graph()
        flag = check_flag()
    sync_graph()
    elapsed = round(time.time() - t0, 1)
    ended = datetime.now().astimezone()
    tok = token_stats()
    cost = (tok["prompt_tokens"] - tok["cached_tokens"]) / 1e6 * 0.28 + tok["cached_tokens"] / 1e6 * 0.028 + tok["completion_tokens"] / 1e6 * 0.42
    metrics = {"machine": MACHINE, "target": TARGET, "architecture": "3-role-min-loop", "driver": "agent", "model": "deepseek-official",
               "started_at": started.isoformat(timespec="seconds"), "ended_at": ended.isoformat(timespec="seconds"),
               "wall_s": elapsed, "llm": tok, "cost_estimate_usd": round(cost, 4),
               "result": {"solved": bool(flag), "flag": flag, "false_done": False},
               "history": history}
    (WORK / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    report = "# " + MACHINE + " · 新版 3 角色循环\n\n- 架构：Collector → Planner → Operator → Check\n- 用时：%ss\n- 调用：%s；prompt %s / completion %s / cached %s\n- 估算成本：$%.3f\n- 结果：%s %s\n" % (
        elapsed, tok["calls"], tok["prompt_tokens"], tok["completion_tokens"], tok["cached_tokens"], cost,
        "SOLVED" if flag else "NOT SOLVED", flag)
    (WORK / "report.md").write_text(report, encoding="utf-8")
    (WORK / "history.json").write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
