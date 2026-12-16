"""经验库 v2：案例（case）与规则（rule）分开；规则必须带边界和验证状态。"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import time
from pathlib import Path

DEFAULT_DIR = Path(os.environ.get("AGENTLAB_EXPERIENCE_DIR") or (Path.home() / ".agentlab" / "experience"))
FLAG_RE = re.compile(r"flag\{[^}\n]{2,}\}")


def _flag_like(text: str) -> bool:
    import re as _re
    s = (text or "").strip()
    if not s:
        return False
    if _re.search(r"[A-Za-z0-9_]{2,20}\{[^}\n]{2,}\}", s):
        return True
    if _re.search(r"\b[0-9a-fA-F]{32}\b", s):
        return True
    if "\n" in s or _re.search(r"\s", s) or not (4 <= len(s) <= 128):
        return False
    if _re.search(r"(?i)banner|login|anonymous|ftp|ssh|http|220|230", s):
        return False
    return True
IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b")
CJK_RE = re.compile("[" + chr(0x4e00) + "-" + chr(0x9fff) + "]+")
WORD_RE = re.compile(r"[a-z0-9_.\-]{2,}")
CONDITION_RE = re.compile(
    r"(Content-Length|返回\s*0|0\s*字节|状态码\s*\d{3}|\b4\d\d\b|\b5\d\d\b|"
    r"mountinfo|挂载|/proc/|WAF|黑名单|白名单|编码|截断|拒绝|超时|404|403|405)", re.I)
TECHNIQUE_RE = re.compile(
    r"(raw socket|ignore-content-length|mountinfo|readfile|绕过|编码|/proc/self|"
    r"路径穿越|traversal|sqlmap|union select|上传|unpickler|反序列化)", re.I)
GENERIC_RE = re.compile(r"(多尝试|换思路|再试|继续|注意|小心|深入|仔细|多看|多测)")
# ★ 条件和动作都按"具体优先"排：先认 Content-Length / raw socket，再认泛的"路径穿越"。
#   不排序的话，a-05 会抽出"看到 /proc 就试路径穿越"这种没用的规则。
COND_PATTERNS = [
    ("Content-Length", r"Content-Length\s*[:=]?\s*0|Content-Length.{0,12}0"),
    ("0 字节", r"返回\s*0\s*字节|0\s*字节"),
    ("mountinfo", r"mountinfo|挂载"),
    ("状态码", r"状态码\s*\d{3}|\b4\d\d\b|\b5\d\d\b"),
    ("WAF/白名单", r"WAF|黑名单|白名单"),
    ("编码/截断", r"编码|截断"),
    ("/proc", r"/proc/"),
]
TECH_PATTERNS = [
    ("raw socket", r"raw socket|ignore-content-length"),
    ("mountinfo", r"mountinfo"),
    ("unpickler", r"unpickler|反序列化"),
    ("union select", r"union select|sqlmap"),
    ("绕过", r"绕过|变形|编码"),
    ("路径穿越", r"路径穿越|traversal"),
    ("上传", r"上传|webshell"),
]

TAG_RULES = [
    ("lfi", r"lfi|路径穿越|traversal|任意文件读取|file read|download\.php|include\("),
    ("sqli", r"sql.?注入|sqli|sqlmap|union select|盲注|布尔注入"),
    ("upload", r"upload|上传|webshell|multipart"),
    ("idor", r"idor|越权|合同详情|审批|对象引用"),
    ("auth", r"登录|认证|绕过|默认口令|弱口令|凭据|login|admin"),
    ("waf", r"waf|modsecurity|拦截|过滤|黑名单"),
    ("api", r"/api/|接口|endpoint|swagger|openapi"),
    ("git", r"\.git|备份|源码泄露|backup|\.env"),
    ("rce", r"rce|命令执行|command injection|反序列化|代码执行"),
    ("privesc", r"提权|privesc|sudo|suid|内核漏洞"),
    ("web", r"http|web|apache|nginx|php|tomcat"),
]


def _load_jsonl(path):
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


def _fold(rows):
    d = {}
    for r in rows:
        if r.get("id"):
            d[r["id"]] = r
    return d


def redact(text):
    text = FLAG_RE.sub("flag{***}", text or "")
    text = re.sub(r"(?i)(phpsessid|session|token)=[A-Za-z0-9._%-]+", r"\1=***", text)
    text = re.sub(r"(?i)(password|passwd|pwd)=[^&\s\"']+", r"\1=***", text)
    return text


def tags_of(text):
    low = (text or "").lower()
    return [name for name, pat in TAG_RULES if re.search(pat, low)]


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _goal_text(run_dir):
    try:
        return (run_dir / "goal.txt").read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def _usage(run_dir):
    worker = planner = 0
    for tf in (run_dir / "traces").glob("*.jsonl"):
        for e in _load_jsonl(tf):
            if e.get("kind") == "model":
                u = e.get("usage") or {}
                worker += int(u.get("prompt") or 0) + int(u.get("completion") or 0)
    pdir = run_dir / "prompts"
    if pdir.is_dir():
        for f in pdir.glob("*.json"):
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if rec.get("role") == "planner":
                u = rec.get("usage") or {}
                planner += int(u.get("prompt") or 0) + int(u.get("completion") or 0)
    return {"worker_tokens": worker, "planner_tokens": planner}


def _trace_of(run_dir, title):
    for tf in sorted((run_dir / "traces").glob("*.jsonl")):
        events = _load_jsonl(tf)
        start = next((e for e in events if e.get("kind") == "run_start"), {})
        if title and title in str(start.get("task") or ""):
            return events
    return []


def _fact_sources(events):
    out = {}
    for e in events:
        if e.get("kind") != "tool" or e.get("name") != "note":
            continue
        m = re.search(r"(f\d{3,})", str(e.get("observation") or ""))
        if m:
            out.setdefault(m.group(1), {"step": e.get("step"), "tool": "note"})
    return out


def _winner(run_dir, facts, tasks, flag_txt):
    flag_facts = [f for f in facts if FLAG_RE.search(f.get("content") or "")]
    if flag_facts:
        f = flag_facts[-1]
        return tasks.get(f.get("produced_by") or "") or {}, f
    by_id = {f.get("id"): f for f in facts}

    def has_flag(t):
        return any(FLAG_RE.search((by_id.get(x) or {}).get("content") or "") for x in (t.get("produced") or []))

    cand = [t for t in tasks.values() if t.get("status") not in ("pending", "cancelled")]
    flagged = [t for t in cand if has_flag(t)]
    if flagged:
        return flagged[-1], {}
    cand.sort(key=lambda t: len(t.get("produced") or []), reverse=True)
    return (cand[0] if cand else {}), {}


def _strip_specifics(text, target, title):
    s = text or ""
    if title:
        s = s.replace(title, "")
    if target:
        s = s.replace(target, "")
    s = FLAG_RE.sub("", s)
    s = IP_RE.sub("", s)
    s = re.sub(r"(/[A-Za-z0-9_.\-]+){2,}", "", s)
    s = re.sub(r"\d+", "", s)
    s = re.sub(r"[\s，。；、：（）()\[\]{}<>\"']+", "", s)
    return s


def _snippet(text, m, width=30):
    return text[max(0, m.start() - width):min(len(text), m.end() + width)].replace("\n", " ")


def candidate_rule(case, tags):
    """从结论（inference）推一条候选规则；不成立返回 None。

    ★ 只用 inference，不用 observations：观察里出现过的词不代表结论，
      e1-02 的侦察结论里提到 WAF 和 UNION SELECT，并不等于这轮学到了它们。
    成立条件：
      1. 结论里有【可观察条件】（Content-Length/0 字节/状态码/WAF…）；
      2. 有【可执行动作】（raw socket/绕过/unpickler…）；
      3. 去掉题名、IP、路径、flag 后不是空话；
      4. 有可核对的验证证据。
    """
    text = case.get("inference") or ""
    if not text:
        return None
    cond = None
    for label, pat in COND_PATTERNS:
        m = re.search(pat, text, re.I)
        if m:
            cond = (label, _snippet(text, m, 28))
            break
    tech = None
    for label, pat in TECH_PATTERNS:
        m = re.search(pat, text, re.I)
        if m:
            tech = (label, _snippet(text, m, 36))
            break
    if not cond or not tech:
        return None
    if not case.get("verification"):
        return None
    stripped = _strip_specifics(text, case.get("target") or "", case.get("task") or "")
    if len(stripped) < 25 or GENERIC_RE.search(stripped):
        return None
    pair = (cond[0], tech[0])
    CLEAN = {
        ("Content-Length", "raw socket"): (
            "当回包 Content-Length 为 0（或返回 0 字节）时",
            "改用 raw socket / ignore-content-length 读取；对 /proc 下的文件尤其有效",
            r"Content-Length|0 字节"),
    }
    if pair in CLEAN:
        when, judge, when_pattern = CLEAN[pair]
    else:
        when = "当出现「%s」这类可观察信号时（例：%s）" % (cond[0], cond[1])
        judge = "可尝试「%s」这条路（成功记录里的用法：%s）；是否成立要用后续状态码/内容/回执核对。" % (tech[0], tech[1])
        when_pattern = cond[0]

    boundary = {
        "lfi": "目标不是 PHP/readfile、或没有 /proc 可读时不适用",
        "waf": "目标没有对应过滤规则时不适用",
        "sqli": "参数未进入 SQL 或目标有预编译时不适用",
        "upload": "上传目录不可执行/有白名单时不适用",
    }.get(tags[0] if tags else "", "目标技术栈或部署方式不同时不适用")
    return {
        "when": when,
        "judge": judge,
        "not_applicable": boundary,
        "when_pattern": when_pattern,
        "verification_state": "unverified",
        "independent_checks": [],
    }


def extract_from_run(run_dir, include_failed=False):
    run_dir = Path(run_dir)
    facts = _load_jsonl(run_dir / "board.jsonl")
    tasks = _fold(_load_jsonl(run_dir / "tasks.jsonl"))
    try:
        flag_txt = (run_dir / "flag.txt").read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        flag_txt = ""
    if (not any(FLAG_RE.search(f.get("content") or "") for f in facts)
            and not _flag_like(flag_txt) and not include_failed):
        return None
    goal = _goal_text(run_dir)
    m = IP_RE.search(goal)
    target = m.group(0) if m else ""
    task, flag_fact = _winner(run_dir, facts, tasks, flag_txt)
    events = _trace_of(run_dir, task.get("title") or "")
    sources = _fact_sources(events)
    observations = []
    for fid in (task.get("produced") or []):
        f = next((x for x in facts if x.get("id") == fid), None)
        if not f:
            continue
        observations.append({
            "fact": fid, "kind": f.get("kind"),
            "text": redact((f.get("content") or "")[:400]),
            "source_event": {"task": task.get("id"),
                             "step": (sources.get(fid) or {}).get("step"),
                             "tool": (sources.get(fid) or {}).get("tool") or "note"},
        })
    if not observations and flag_fact:
        observations.append({
            "fact": flag_fact.get("id"), "kind": flag_fact.get("kind"),
            "text": redact((flag_fact.get("content") or "")[:400]),
            "source_event": {"task": task.get("id"), "step": None, "tool": "note"},
        })
    insight = redact((flag_fact.get("content") or task.get("result") or "")[:400])
    if (not insight) or insight.startswith(("（提前收工", "（超时", "（步数用尽")):
        insight = "；".join(redact((o.get("text") or "")[:120]) for o in observations[:2])
    if not insight:
        return None
    observed_steps = []
    for e in events:
        if e.get("kind") != "tool":
            continue
        cmd = str((e.get("args") or {}).get("command") or "").strip()
        if not cmd:
            continue
        obs = str(e.get("observation") or "")
        if re.search(r"flag\{|mountinfo|challenge", cmd + " " + obs, re.I):
            observed_steps.append({
                "step": e.get("step"), "tool": e.get("name") or "",
                "command": redact(cmd)[:200],
                "observation": redact(obs)[:160],
                "note": "出现在成功记录里，不代表这一步是必要的",
            })
        if len(observed_steps) >= 4:
            break

    verification = []
    if flag_fact:
        verification.append({"kind": "observed", "detail": "返回内容包含 flag，且已写入 flag.txt", "fact": flag_fact.get("id")})
    elif _flag_like(flag_txt):
        verification.append({"kind": "observed", "detail": "flag.txt 内容像 flag", "fact": ""})
    tags = tags_of(" ".join([task.get("title") or "", insight]))
    if not tags:
        tags = ["misc"]
    card = {
        "id": "%s-%s-%s" % (run_dir.name, task.get("id") or "x", time.strftime("%Y%m%d")),
        "created_at": time.time(),
        "status": "unverified",
        "source": {"run": run_dir.name, "task_id": task.get("id") or "", "target": target,
                   "trace_events": len(events)},
        "case": {"task": task.get("title") or "", "goal": goal[:600], "target": target,
                 "scope": "单实例观察；未验证普适性",
                 "observations": observations,
                 "observed_steps": observed_steps,
                 "inference": insight,
                 "verification": verification},
        "rule": None,
        "contains_solution": bool(IP_RE.search(insight) or FLAG_RE.search(insight) or "/challenge" in insight),
        "inject": False,
        "tags": tags,
        "metrics": {"elapsed_s": _read_json(run_dir / "run.json").get("elapsed_s"), **_usage(run_dir)},
    }
    card["rule"] = candidate_rule(card["case"], tags)
    return card


def save_card(card, directory=None):
    d = Path(directory or DEFAULT_DIR)
    d.mkdir(parents=True, exist_ok=True)
    p = d / (re.sub(r"[^A-Za-z0-9_.-]", "_", card["id"]) + ".json")
    p.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def load_cards(directory=None):
    d = Path(directory or DEFAULT_DIR)
    out = []
    if not d.exists():
        return out
    for f in sorted(d.glob("*.json")):
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(c, dict):
            out.append(c)
    return out


def tokenize(text):
    low = (text or "").lower()
    toks = set(WORD_RE.findall(low))
    for seg in CJK_RE.findall(low):
        for i in range(len(seg) - 1):
            toks.add(seg[i:i + 2])
    return toks


def score(query, card):
    q = tokenize(query)
    qtags = set(tags_of(query))
    ctext = " ".join([(card.get("case") or {}).get("task") or "",
                      (card.get("case") or {}).get("inference") or "",
                      " ".join(card.get("tags") or []),
                      (card.get("source") or {}).get("target") or ""])
    c = tokenize(ctext)
    if not q or not c:
        return 0.0
    return 4.0 * len(qtags & set(card.get("tags") or [])) + len(q & c) / math.sqrt(max(1, len(c)))


def search(query, top_k=2, directory=None, min_score=3.0):
    scored = [(score(query, c), c) for c in load_cards(directory)]
    scored = [(s, c) for s, c in scored if s >= min_score]
    scored.sort(key=lambda x: -x[0])
    return [c for _, c in scored[:top_k]]


def injectable(card):
    return bool(card.get("inject")) and card.get("status") == "validated" and isinstance(card.get("rule"), dict)


def render(cards, max_chars=900):
    cards = [c for c in cards if injectable(c)]
    if not cards:
        return ""
    lines = ["# 已验证经验（独立样本验证过；目标不同时先用一步验证）"]
    for i, c in enumerate(cards, 1):
        r = c.get("rule") or {}
        lines.append("%d. %s" % (i, r.get("when") or ""))
        lines.append("   → " + (r.get("judge") or ""))
        lines.append("   边界：" + (r.get("not_applicable") or ""))
    text = "\n".join(lines)
    return text if len(text) <= max_chars else text[:max_chars] + "\n…（已截断）"


def inject(query, top_k=2, directory=None, max_chars=900):
    return render(search(query, top_k=top_k, directory=directory), max_chars=max_chars)


def main(argv=None):
    ap = argparse.ArgumentParser(description="经验库 v2：案例/规则分开，规则默认不注入")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract")
    e.add_argument("--run", required=True)
    e.add_argument("--dir", default="")
    e.add_argument("--include-failed", action="store_true")
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--dir", default="")
    s.add_argument("--top", type=int, default=2)
    l = sub.add_parser("list")
    l.add_argument("--dir", default="")
    show = sub.add_parser("show")
    show.add_argument("id")
    show.add_argument("--dir", default="")
    args = ap.parse_args(argv)
    d = Path(args.dir) if getattr(args, "dir", "") else None
    if args.cmd == "extract":
        card = extract_from_run(Path(args.run), include_failed=args.include_failed)
        if not card:
            print("没有可提的案例（未解出，或缺证据）")
            return 1
        p = save_card(card, d)
        print("已存：%s" % p)
        print(json.dumps(card, ensure_ascii=False, indent=2)[:1600])
        return 0
    if args.cmd == "search":
        print(render(search(args.query, top_k=args.top, directory=d)))
        return 0
    if args.cmd == "list":
        for c in load_cards(d):
            print("%-42s %-22s rule=%s  %s" % (c.get("id"), ",".join(c.get("tags") or []),
                                               "yes" if c.get("rule") else "no",
                                               ((c.get("case") or {}).get("task") or "")[:28]))
        return 0
    if args.cmd == "show":
        for c in load_cards(d):
            if c.get("id") == args.id:
                print(json.dumps(c, ensure_ascii=False, indent=2))
                return 0
        print("没有这张卡")
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
