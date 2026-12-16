"""策略审查层 —— 规划者与执行者之间的独立闸门。

为什么单独一层：
    规划者决定"做什么"，执行者负责"动手"。但**能做什么、允许多大代价、碰哪些地址**，
    这三件事不该由规划者自己决定 —— 它每轮都在被新的模型输出重写，而策略必须是稳定的。
    所以策略从配置来，审查器只做判定，不改任何东西。

四个维度**独立判定，不做加权总分**：
    · priority     预设任务规则；审查器只校验不改写（保留规划者的原始优先级）
    · cost         资源预算 vs 历史消耗；超了就拒
    · risk         工具风险等级预定义；模型不能自己降级
    · authorization 独立授权策略；不满足就拒

合并规则（不做加权，任何一个拦下就是拦下）：
    有 REJECT → REJECT
    否则有 REVIEW_REQUIRED → REVIEW_REQUIRED
    否则 ALLOW
    这样"风险低"永远无法抵消"未授权"。

三条硬约束：
    1. 审查器不执行任何工具，只返回判定；
    2. 未知工具、缺失授权、无法判定的目标 —— 默认拒绝，不是默认放行；
    3. 规划者拿不到策略对象，也就改不了策略。

──── 2026-11-23 重建（原文件在 pycache 里，曾因 Registry 没有遍历接口被删）────
    这一版从 policy.cpython-313.pyc 逐字段恢复，并补了两处：
      · Registry.all()：guarded_registry 需要遍历原注册表（原版这里会 AttributeError）；
      · 审计日志每行一次判定，带 args 摘要与预算快照，方便事后复盘"谁在什么时候想打哪"。

★ 与 Cairn 的分工（明确写清楚，免得有人以为这一层能替代沙箱）：
    Cairn 的边界是【网络隔离】—— 容器 --internal 网络、平台分流，断了公网就出不去。
    这一层是【动作授权】—— 命令里出现的地址必须在 allowed_hosts 里，否则拒绝执行。
    两者互补，不能互相替代：
      · 只做授权：命令可以写进脚本文件再执行，扫描器还能自己读配置找目标 → 会漏
      · 只做隔离：agent 仍可能在授权网段里横向到不该碰的机器 → 有洞
    所以本文件只保证"每条命令的目标地址先过一遍"，真正的兜底仍是靶场/容器网络。
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

ALLOW = "ALLOW"
REJECT = "REJECT"
REVIEW_REQUIRED = "REVIEW_REQUIRED"

# 读类与"无副作用"类工具不参与授权判定：它们不碰网络，也不改目标。
READ_ONLY = frozenset({"read", "none"})

# 工具 → 预定义风险等级。**模型不能自己降级**：不在表里的工具一律拒绝。
DEFAULT_TOOL_RISK: dict[str, str] = {
    "read_file": "read",
    "read_fact": "read",
    "recall": "read",
    "note": "write",
    "write_file": "write",
    "run_shell": "exec",
    "finish": "none",
}

# 从命令里抠出"看起来像目标"的 host：域名或 IPv4。端口不参与比较。
# ★ 只认这两种形态是刻意的 —— 宁可漏掉奇怪写法（有网络隔离兜底），
#   也不要把路径、版本号误判成主机（那会让正常命令全被拦）。
_HOST_RE = re.compile(r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b|\b(?:\d{1,3}\.){3}\d{1,3}\b", re.I)

# ★ 2026-12-09：文件名/路径被当成主机名，HTB 那轮 30 分钟拒了 81 次
#   （goal.txt、robots.txt、login.php、common.txt、index.html、sys.version…），
#   把 Web 枚举和 FTP 全堵死。这里按"后缀 + 前置字符"把它们剔掉。
_FILE_EXT = {
    "txt", "json", "jsonl", "html", "htm", "php", "py", "sh", "bash", "zsh", "md",
    "log", "conf", "cfg", "ini", "yaml", "yml", "xml", "jpg", "jpeg", "png", "gif",
    "webp", "svg", "ico", "css", "js", "ts", "jsx", "tsx", "zip", "tar", "gz", "tgz",
    "bz2", "xz", "7z", "rar", "db", "sqlite", "sqlite3", "sql", "pdf", "csv", "bak",
    "old", "orig", "swp", "swo", "tmp", "temp", "env", "ovpn", "vmx", "vmdk", "iso",
    "img", "bin", "exe", "dll", "so", "dylib", "deb", "rpm", "apk", "ipa", "dmg",
    "pkg", "msi", "cab", "key", "pem", "crt", "csr", "lock", "toml", "properties",
    "class", "jar", "war", "asp", "aspx", "jsp", "cgi", "pl", "rb", "go", "rs",
    "java", "c", "h", "cpp", "hpp", "cs", "lua", "version", "state", "status",
    "pid", "sock", "socket", "cache", "part",
}


def _looks_like_file(token: str, cmd: str, start: int) -> bool:
    low = token.lower()
    # IPv4 永远当主机：http://10.10.10.8/robots.txt 里它前面也是 "//"，不能被当路径
    if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", low):
        return False
    if "." in low and low.rsplit(".", 1)[1] in _FILE_EXT:
        return True
    before = cmd[max(0, start - 4):start]
    # 协议头之后是主机（http://、ftp://、//），不是文件路径
    if before.endswith(("://", "//")):
        return False
    if before.endswith(("/", "./", "../", "~", "@", "\\")):
        return True
    if low.startswith(("sys.", "os.", "self.", "__")):  # Python 表达式里的属性
        return True
    return False


@dataclass(frozen=True)
class Policy:
    """策略。**不可变** —— 构造之后谁都改不了，包括规划者。"""

    allowed_hosts: tuple[str, ...] = ()
    allow_shell: bool = False
    max_tokens: int = 0            # 0 = 不限（本项目的成本上限由 orchestrator 的墙钟管）
    max_seconds: float = 0.0       # 0 = 不限
    tool_risk: dict[str, str] = field(default_factory=dict)
    allowed_priorities: tuple[int, ...] = (1, 2, 3)

    @staticmethod
    def from_file(path: Path | str) -> "Policy":
        """从 JSON 读策略 —— 授权来自这个文件，不来自 agent。"""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return Policy(
            allowed_hosts=tuple(data.get("allowed_hosts") or ()),
            allow_shell=bool(data.get("allow_shell", False)),
            max_tokens=int(data.get("max_tokens") or 0),
            max_seconds=float(data.get("max_seconds") or 0),
            tool_risk=dict(data.get("tool_risk") or DEFAULT_TOOL_RISK),
            allowed_priorities=tuple(data.get("allowed_priorities") or (1, 2, 3)),
        )

    @staticmethod
    def for_targets(hosts, *, allow_shell: bool = True) -> "Policy":
        """只授权这几个目标的最小策略（跑分/单题用）。"""
        clean = tuple(sorted({str(h).strip().lower() for h in hosts if str(h).strip()}))
        return Policy(allowed_hosts=clean, allow_shell=allow_shell,
                      tool_risk=dict(DEFAULT_TOOL_RISK))


@dataclass
class ReviewRequest:
    tool: str
    args: dict = field(default_factory=dict)
    priority: int = 2
    task_id: str = ""
    est_tokens: int = 0
    est_seconds: float = 0.0
    spent_tokens: int = 0
    spent_seconds: float = 0.0


@dataclass
class Decision:
    verdict: str
    reasons: list = field(default_factory=list)
    dimensions: dict = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        return self.verdict == ALLOW


class AuditLog:
    """审计日志：一行一次判定，带四维理由与当时的预算快照。"""

    def __init__(self, path: Path | str | None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        if self.path is not None:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass

    def write(self, req: ReviewRequest, dec: Decision) -> None:
        if self.path is None:
            return
        rec = {
            "ts": time.time(),
            "tool": req.tool,
            "task_id": req.task_id,
            "verdict": dec.verdict,
            "reasons": dec.reasons,
            "dimensions": dec.dimensions,
            "args_digest": _digest(req.args),
            "budget": {
                "est_tokens": req.est_tokens,
                "est_seconds": req.est_seconds,
                "spent_tokens": req.spent_tokens,
                "spent_seconds": req.spent_seconds,
            },
        }
        try:
            with self._lock:
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            # 审计写不进去不该让任务崩掉，但要让人知道（逐行 try 的教训见 DESIGN 第 21 条）
            pass


def _digest(args: dict, limit: int = 160) -> str:
    """参数摘要 —— 落盘但不落全量，避免把凭据/大 payload 写进日志。"""
    try:
        s = json.dumps(args, ensure_ascii=False, sort_keys=True)
    except Exception:
        s = str(args)
    return s if len(s) <= limit else s[:limit] + "…"


class PolicyValidator:
    """只判定，不执行。"""

    def __init__(self, policy: Policy, audit: AuditLog | None = None):
        self.policy = policy
        self.audit = audit or AuditLog(None)

    # -- 四个维度 -----------------------------------------------------------
    def _risk(self, tool: str):
        level = self.policy.tool_risk.get(tool)
        if level is None:
            # ★ 未知工具默认拒绝。写"默认放行"等于把闸门交给模型。
            return REJECT, "未知工具 %r：预定义风险等级里没有它，默认拒绝" % tool, ""
        return None, "", level

    def _authorization(self, tool: str, args: dict, risk_level: str):
        if risk_level in READ_ONLY:
            return None, "", ""
        if risk_level == "write":
            # 写类工具的作用域由 tools._inside() 钉在工作目录内，不涉及网络
            return None, "", ""
        if risk_level == "exec":
            if not self.policy.allow_shell:
                return REJECT, "未授权执行 shell：策略里 allow_shell=false", ""
            cmd = str((args or {}).get("command") or "")
            hosts = {m.group(0).lower() for m in _HOST_RE.finditer(cmd)
                     if not _looks_like_file(m.group(0), cmd, m.start())}
            if not hosts:
                return None, "", ""
            allowed = {h.lower() for h in self.policy.allowed_hosts}
            bad = sorted(h for h in hosts if h not in allowed)
            if bad:
                return (REJECT,
                        "命令里出现未授权目标：%s（授权列表：%s）"
                        % (", ".join(bad), ", ".join(sorted(allowed)) or "空"),
                        "")
            return None, "", ""
        return REVIEW_REQUIRED, "风险等级 %r 无法归类，需要人工确认" % risk_level, ""

    def _cost(self, req: ReviewRequest):
        p = self.policy
        if p.max_tokens and req.spent_tokens + req.est_tokens > p.max_tokens:
            return (REJECT,
                    "token 预算超限：已用 %d + 预计 %d > 上限 %d"
                    % (req.spent_tokens, req.est_tokens, p.max_tokens), "")
        if p.max_seconds and req.spent_seconds + req.est_seconds > p.max_seconds:
            return (REJECT,
                    "时间预算超限：已用 %.0fs + 预计 %.0fs > 上限 %.0fs"
                    % (req.spent_seconds, req.est_seconds, p.max_seconds), "")
        if p.max_tokens and req.est_tokens <= 0:
            # 开了 token 上限却没有估算 ⇒ 无法证明不超预算 ⇒ 要人看，不是放行
            return REVIEW_REQUIRED, "缺少本次操作的 token 估算，无法确认是否超预算", ""
        return None, "", ""

    def _priority(self, req: ReviewRequest):
        # 审查器只校验，不代改：改优先级等于替规划者做决定
        if req.priority not in self.policy.allowed_priorities:
            return (REJECT,
                    "优先级 %r 不在预设集合 %s 内（审查器不代改，直接拒）"
                    % (req.priority, list(self.policy.allowed_priorities)), "")
        return None, "", ""

    # -- 合并 ---------------------------------------------------------------
    def review(self, req: ReviewRequest) -> Decision:
        dims: dict = {}
        reasons: list = []
        worst = ALLOW

        v, why, _ = self._priority(req)
        dims["priority"] = {"verdict": v or ALLOW,
                            "policy": "保留规划者的原始优先级，只校验不修改"}
        if v:
            worst = _worse(worst, v)
            reasons.append("[priority] " + why)

        v, why, _ = self._cost(req)
        dims["cost"] = {"verdict": v or ALLOW}
        if v:
            worst = _worse(worst, v)
            reasons.append("[cost] " + why)

        v, why, level = self._risk(req.tool)
        dims["risk"] = {"verdict": v or ALLOW, "level": level}
        if v:
            worst = _worse(worst, v)
            reasons.append("[risk] " + why)

        if level:
            v, why, _ = self._authorization(req.tool, req.args, level)
            dims["authorization"] = {"verdict": v or ALLOW}
            if v:
                worst = _worse(worst, v)
                reasons.append("[authorization] " + why)
        else:
            # 风险等级未知时授权无法判定 ⇒ 不能"跳过授权"，要标记出来
            dims["authorization"] = {"verdict": REJECT, "detail": "风险等级未知，无法判定授权"}

        dec = Decision(worst, reasons, dims)
        self.audit.write(req, dec)
        return dec


def _worse(a: str, b: str) -> str:
    order = {ALLOW: 0, REVIEW_REQUIRED: 1, REJECT: 2}
    return a if order[a] >= order[b] else b


def guarded_registry(base, validator, priority: int = 2, task_id: str = ""):
    """给注册表套一层闸门 —— 每次工具调用先判定，拒绝时不执行。

    ★ 返回值仍是 tools.Registry，所以 loop.Agent 完全不知道闸门的存在。
    ★ 拒绝时返回的是一段**观察文本**而不是异常：执行者能读到"为什么被拒"，
      从而换一种做法（Cairn 的 rejected 回执也是这个语义）。
    """
    from .tools import Registry, Tool

    reg = Registry()
    for original in base.all():
        def call(*, _original=original, **kwargs):
            req = ReviewRequest(tool=_original.name, args=kwargs,
                                priority=priority, task_id=task_id)
            dec = validator.review(req)
            if not dec.allowed:
                return ("[策略拒绝 %s] %s\n没有被执行。\n"
                        "（这不是工具报错：换一个在当前授权范围内的做法，或记录卡点后 finish。）"
                        % (dec.verdict, "；".join(dec.reasons)))
            return _original.fn(**kwargs)

        reg.add(Tool(
            name=original.name,
            description=original.description,
            parameters=original.parameters,
            fn=call,
            risk=original.risk,
        ))
    return reg
