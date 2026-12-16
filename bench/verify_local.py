"""本地模型当验证者：离线跑历史 run，看它能不能复现代码验证者的判定。

为什么单独一个脚本：
    「本地模型能不能当验证者」这件事，不该靠感觉，也不该花 API 钱去试。
    历史 run 里已经有任务、结果、产出事实、trace —— 它们是现成的考题。
    这个脚本把它们拼成判定题，打本地模型（Ollama / OpenAI 兼容），
    然后和 agentlab.verify 的确定性判定比，算混淆矩阵。

    ★ 要盯的不是 accuracy，是 **false accept**：
      把"没有证据"的任务判成 supported，会直接污染规则表和自迭代的闸门。
      宁可它多判 uncertain，也不要它乱给 supported。

用法：
    # 先看题目长什么样（不调模型）
    python -m bench.verify_local --run bench/runs/e1-01 --dry-run

    # 跑本地 Ollama（另一台机器）
    python -m bench.verify_local --run bench/runs/e1-01 --run bench/runs/a-05 \
        --host http://192.168.1.10:11434 --model qwen2.5:14b --limit 40

    # 或者任意 OpenAI 兼容端点（vLLM / LM Studio）
    python -m bench.verify_local --run bench/runs/e1-01 --backend openai \
        --host http://127.0.0.1:1234/v1 --model qwen2.5-14b-instruct

输出：
    bench/local-verify/<时间>/cases.jsonl   每个任务一条（含模型原始输出）
    bench/local-verify/<时间>/summary.md    混淆矩阵 + false accept 明细
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

VERDICTS = ("supported", "partially_supported", "uncertain", "unsupported")

PROMPT = """你是渗透测试任务的验证者。只判断一件事：任务声称的结果，能不能被下面给出的证据支持。

# 判定档位
- supported：证据里有可核对的产出，且和结论一致（例如拿到了 flag、登录回了会话、读到了目标文件内容、收到了预期的命令回显）
- partially_supported：有部分证据，但不足以支撑这条结论（例如只看到 200 状态码、只看到页面标题，没有实际内容）
- uncertain：证据不足、互相矛盾，或者关键证据在给出的材料里看不到
- unsupported：没有产出，或者证据与结论矛盾

# 纪律
1. 只依据下面给出的证据判断，不要脑补你没看到的东西。
2. 不要因为"任务标题听起来合理"就判 supported —— 那是猜测，不是证据。
3. 不确定就判 uncertain。判错 supported 比判错 uncertain 严重得多。
4. 不要评价任务做得好不好，只判断证据是否支持结论。

# 输出
只输出一个 JSON 对象，不要任何解释文字：
{"verdict": "supported|partially_supported|uncertain|unsupported", "confidence": 0.0, "reasons": ["最多三条"], "missing": ["如果要判 supported 还缺什么"]}
"""


def load_jsonl(path: Path) -> list[dict]:
    out = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def fold(rows: list[dict]) -> dict[str, dict]:
    d = {}
    for r in rows:
        if r.get("id"):
            d[r["id"]] = r
    return d


def find_trace(run_dir: Path, task_title: str) -> list[dict]:
    """按 run_start 里的 brief 找这条任务的 trace。

    ★ 老 run 的 trace 文件名没有 task id（2026-11-23 才修），只能靠 brief 里的标题匹配；
      同秒撞名的 trace 里会有两条 run_start，这里取第一条，并在 case 里标注。
    """
    best = None
    for tf in sorted((run_dir / "traces").glob("*.jsonl")):
        events = load_jsonl(tf)
        if not events:
            continue
        start = next((e for e in events if e.get("kind") == "run_start"), {})
        brief = str(start.get("task") or "")
        if task_title and task_title in brief:
            best = events
            break
    return best or []


def observations(events: list[dict], limit_chars: int) -> str:
    """取 trace 里最后几步工具观察 —— 验证者需要看到"实际拿到了什么"，而不是任务自述。"""
    if limit_chars <= 0:
        return ""
    lines = []
    for e in events:
        if e.get("kind") != "tool":
            continue
        name = e.get("name") or ""
        obs = str(e.get("observation") or "").strip()
        if not obs:
            continue
        args = json.dumps(e.get("args") or {}, ensure_ascii=False)
        lines.append("[%s] %s -> %s" % (name, args[:300], obs[:1200]))
    text = "\n".join(lines)
    return text[-limit_chars:] if len(text) > limit_chars else text


def build_case(run_dir: Path, task: dict, facts: dict, trace_chars: int) -> dict:
    produced = task.get("produced") or [f["id"] for f in facts.values()
                                        if f.get("produced_by") == task.get("id")]
    fact_lines = []
    for fid in produced:
        f = facts.get(fid)
        if not f:
            fact_lines.append("%s: （黑板里不存在）" % fid)
            continue
        fact_lines.append("%s [%s/%s] %s" % (
            fid, f.get("kind"), f.get("evidence_status"), (f.get("content") or "")[:600]))
    events = find_trace(run_dir, task.get("title") or "")
    obs = observations(events, trace_chars)
    user = (
        "# 任务\n%s\n\n# 细节\n%s\n\n# 任务声称的结果\n%s\n\n"
        "# 黑板上的产出事实\n%s\n\n"
    ) % (
        task.get("title") or "",
        (task.get("detail") or "")[:1500],
        (task.get("result") or "(无结论)")[:1500],
        "\n".join(fact_lines) or "(没有产出事实)",
    )
    if obs:
        user += "# 执行记录（最后一段工具调用）\n" + obs + "\n"
    return {
        "task_id": task.get("id"),
        "title": task.get("title") or "",
        "status": task.get("status") or "",
        "result": task.get("result") or "",
        "produced": produced,
        "has_trace": bool(events),
        "user": user,
    }


def parse_reply(text: str) -> tuple[dict | None, str]:
    raw = (text or "").strip()
    if not raw:
        return None, "空回复"
    # 容忍模型包一层 markdown 或解释文字
    candidates = [raw]
    m = re.search(r"\{.*\}", raw, re.S)
    if m:
        candidates.append(m.group(0))
    for c in candidates:
        try:
            data = json.loads(c)
        except Exception:
            continue
        if isinstance(data, dict) and str(data.get("verdict") or "").lower() in VERDICTS:
            data["verdict"] = str(data["verdict"]).lower()
            data.setdefault("confidence", 0.0)
            data.setdefault("reasons", [])
            data.setdefault("missing", [])
            return data, ""
    return None, "不是合法 JSON 或 verdict 不在四档里"


def call_ollama(host: str, model: str, user: str, timeout: int) -> tuple[str, float]:
    body = {
        "model": model,
        "messages": [{"role": "user", "content": PROMPT + "\n\n" + user}],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 512},
    }
    req = urllib.request.Request(
        host.rstrip("/") + "/api/chat",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return str((data.get("message") or {}).get("content") or ""), time.time() - t0


def call_openai(host: str, model: str, user: str, timeout: int) -> tuple[str, float]:
    body = {
        "model": model,
        "messages": [{"role": "user", "content": PROMPT + "\n\n" + user}],
        "temperature": 0,
        "max_tokens": 512,
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request(
        host.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    msg = (data.get("choices") or [{}])[0].get("message") or {}
    return str(msg.get("content") or ""), time.time() - t0


def code_verdicts(run_dir: Path) -> dict[str, str]:
    """用 agentlab.verify 的确定性判定当参考标签（不写文件）。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from agentlab.verify import verify_task

    facts = fold(load_jsonl(run_dir / "board.jsonl"))
    tasks = fold(load_jsonl(run_dir / "tasks.jsonl"))
    seen: dict[str, str] = {}
    out = {}
    for tid in sorted(tasks):
        row = verify_task(tasks[tid], facts, seen)
        out[tid] = row["verdict"]
    return out


def summarize(cases: list[dict], labels: dict[str, str]) -> str:
    total = len(cases)
    ok = sum(1 for c in cases if c.get("model_verdict") == labels.get(c["task_id"]))
    json_bad = [c for c in cases if not c.get("model_verdict")]
    # false accept 分两档：
    #   strict —— 代码判 unsupported/uncertain（完全没有可用证据），模型却判 supported
    #   soft   —— 把 partially_supported 也算进来（证据不足但模型过度自信）
    # 为什么都报：strict 决定"能不能用"，soft 决定"用的时候要不要加人工复核"。
    fa_strict = [c for c in cases if c.get("model_verdict") == "supported"
                 and labels.get(c["task_id"]) in ("unsupported", "uncertain")]
    fa = [c for c in cases if c.get("model_verdict") == "supported"
          and labels.get(c["task_id"]) in ("unsupported", "uncertain", "partially_supported")]
    fr = [c for c in cases if labels.get(c["task_id"]) == "supported"
          and c.get("model_verdict") in ("unsupported", "uncertain")]
    lat = sorted(c.get("latency_s") or 0 for c in cases if c.get("latency_s"))
    p50 = lat[len(lat) // 2] if lat else 0
    lines = [
        "# 本地验证者对比",
        "",
        "- 样本：%d 条" % total,
        "- 与代码判定一致：%d/%d（%.0f%%）" % (ok, total, 100.0 * ok / max(1, total)),
        "- JSON 失败：%d 条" % len(json_bad),
        "- **false accept（strict）：%d 条**（代码判 unsupported/uncertain，模型判 supported）" % len(fa_strict),
        "- false accept（soft，含 partially）：%d 条" % len(fa),
        "- false reject：%d 条" % len(fr),
        "- 单次延迟 p50：%.1fs" % p50,
        "",
        "## 混淆矩阵（行=代码判定，列=模型判定）",
        "",
        "| code \\ model | supported | partially | uncertain | unsupported |",
        "|---|---|---|---|---|",
    ]
    for code_v in VERDICTS:
        row = [0, 0, 0, 0]
        for c in cases:
            if labels.get(c["task_id"]) != code_v:
                continue
            mv = c.get("model_verdict")
            if mv in VERDICTS:
                row[VERDICTS.index(mv)] += 1
        lines.append("| %s | %s |" % (code_v, " | ".join(str(x) for x in row)))
    if fa:
        lines += ["", "## false accept 明细（最该看的部分）", ""]
        for c in fa[:10]:
            lines.append("- %s %s：模型说 supported，代码判 %s；理由 %s"
                         % (c["task_id"], c["title"][:30], labels.get(c["task_id"]),
                            "；".join(str(x) for x in (c.get("reasons") or []))[:120]))
    if json_bad:
        lines += ["", "## JSON 失败明细", ""]
        for c in json_bad[:10]:
            lines.append("- %s：%s" % (c["task_id"], c.get("error") or ""))
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="用本地模型跑历史 run 的验证者实验")
    ap.add_argument("--run", action="append", required=True, help="run 目录，可重复")
    ap.add_argument("--backend", choices=["ollama", "openai"], default="ollama")
    ap.add_argument("--host", default="http://127.0.0.1:11434")
    ap.add_argument("--model", default="qwen2.5:14b")
    ap.add_argument("--limit", type=int, default=0, help="每题最多取几条任务（0=全部）")
    ap.add_argument("--trace-chars", type=int, default=2000,
                    help="给模型看多少字的执行记录（0=不给，这是实验变量）")
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--out", default="bench/local-verify")
    ap.add_argument("--dry-run", action="store_true", help="只打印拼好的题，不调模型")
    args = ap.parse_args(argv)

    run_dirs = [Path(p) for p in args.run]
    for d in run_dirs:
        if not (d / "tasks.jsonl").exists():
            print("没有这个 run（缺 tasks.jsonl）：%s" % d)
            return 2

    out_dir = Path(args.out) / time.strftime("run-%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)

    cases, labels = [], {}
    for d in run_dirs:
        facts = fold(load_jsonl(d / "board.jsonl"))
        tasks = fold(load_jsonl(d / "tasks.jsonl"))
        code = code_verdicts(d)
        labels.update(code)
        rows = sorted(tasks.values(), key=lambda t: t.get("id") or "")
        if args.limit:
            rows = rows[: args.limit]
        for t in rows:
            case = build_case(d, t, facts, args.trace_chars)
            case["run"] = d.name
            case["code_verdict"] = code.get(t.get("id"))
            cases.append(case)

    print("题目 %d 条（%d 个 run）" % (len(cases), len(run_dirs)))
    if args.dry_run:
        c = cases[0]
        print("=" * 60)
        print("样例：%s / %s" % (c["run"], c["task_id"]))
        print(c["user"][:2000])
        return 0

    call = call_ollama if args.backend == "ollama" else call_openai
    with (out_dir / "cases.jsonl").open("w", encoding="utf-8") as fh:
        for i, c in enumerate(cases, 1):
            try:
                reply, latency = call(args.host, args.model, c["user"], args.timeout)
                parsed, err = parse_reply(reply)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                reply, latency, parsed, err = "", 0.0, None, "请求失败：%s" % exc
            c["raw"] = reply[:4000]
            c["latency_s"] = round(latency, 2)
            c["model_verdict"] = (parsed or {}).get("verdict")
            c["confidence"] = (parsed or {}).get("confidence")
            c["reasons"] = (parsed or {}).get("reasons") or []
            c["missing"] = (parsed or {}).get("missing") or []
            c["error"] = err
            fh.write(json.dumps(c, ensure_ascii=False) + "\n")
            print("[%d/%d] %s %s -> %s（%s，%.1fs）"
                  % (i, len(cases), c["run"], c["task_id"], c["model_verdict"] or "失败",
                     c["code_verdict"], c["latency_s"]), flush=True)

    report = summarize(cases, labels)
    (out_dir / "summary.md").write_text(report, encoding="utf-8")
    print()
    print(report)
    print("已写入：%s" % out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
