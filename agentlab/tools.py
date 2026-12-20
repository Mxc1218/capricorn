"""工具层 —— 工具是一等公民。

每个工具三样东西:
    schema  给模型看（JSON Schema）
    call    真正执行
    risk    风险等级（read / write / exec / none）—— 审批模型就是从这长出来的

★ 为什么现在就要 risk 字段:
    等你有"人在环路"需求时，审批的判断依据必须是动作本身带的属性，
    而不是事后看日志猜。现在多写一个字段，将来少一次重构。
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

MAX_OBS_CHARS = 4000


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    fn: Callable[..., str]
    risk: str = "read"

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def call(self, args: dict[str, Any]) -> str:
        out = self.fn(**args)
        out = "" if out is None else str(out)
        if len(out) > MAX_OBS_CHARS:
            out = out[:MAX_OBS_CHARS] + f"\n…（已截断，原始 {len(out)} 字符）"
        return out


class Registry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def add(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    # 模型偶尔把 run_shell 叫成 shell/bash；别名比让它失败重试便宜
    _ALIASES = {"shell": "run_shell", "bash": "run_shell", "terminal": "run_shell"}

    def get(self, name: str) -> Tool:
        name = self._ALIASES.get(name, name)
        if name not in self._tools:
            raise KeyError(f"未知工具: {name}（可用: {', '.join(self._tools)}）")
        return self._tools[name]

    def all(self) -> list[Tool]:
        """遍历注册表 —— 策略层（policy.guarded_registry）要靠它套闸门。

        ★ 2026-11-23：原来只有 get()，于是 guarded_registry 在遍历时 AttributeError，
          整个策略层连一次都没跑起来过（文件也因此被删了）。补上这个接口。
        """
        return list(self._tools.values())

    def names(self) -> list[str]:
        return list(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        return [t.schema() for t in self._tools.values()]

    def describe(self) -> str:
        return "\n".join(f"- {t.name}({', '.join((t.parameters.get('properties') or {}))}) [{t.risk}] {t.description}"
                          for t in self._tools.values())


class Finish(Exception):
    """调用 finish 工具时抛出，用来干净地结束一轮。"""

    def __init__(self, answer: str):
        super().__init__(answer)
        self.answer = answer


# -- 内置工具 ---------------------------------------------------------------

def _decode(raw: bytes) -> str:
    """Windows 控制台默认 GBK —— 先按 utf-8 解，解不动再按 gbk。

    ★ 教训：第一版用 text=True + encoding="utf-8"，cmd.exe 的中文错误信息
      变成一片乱码，模型读不懂，连烧三步在猜"到底哪错了"。
    """
    for enc in ("utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _run_shell(command: str, timeout: int = 60) -> str:
    """跑一条 shell 命令，**保证**在 timeout 附近返回。

    ★ 实战教训（2026-11-19，第一次打真 HTB）：subprocess.run(timeout=60) 在 Windows 上
      杀的是 cmd.exe，但 cmd 拉起的子进程（这里是 nmap）还攥着管道，
      communicate() 于是永远等下去 —— 超时形同虚设，整个执行者卡死。
      ⇒ 自己 Popen + 用 taskkill /T 连子孙一起收。
    """
    import os as _os

    proc = subprocess.Popen(command, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = proc.communicate(timeout=timeout)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        try:
            if _os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                               capture_output=True, timeout=10)
            else:
                proc.kill()
        except Exception:
            pass
        try:
            out, err = proc.communicate(timeout=5)
        except Exception:
            out, err = b"", b""
        text = _decode(out or b"") + ("\n[stderr]\n" + _decode(err) if err else "")
        return "[超时 %ds，已强杀]\n%s" % (timeout, text.strip()[:4000] or "(无输出)")

    text = _decode(out or b"") + ("\n[stderr]\n" + _decode(err) if err else "")
    return f"[exit={code}]\n{text.strip() or '(无输出)'}"


def _read_file(path: str, max_bytes: int = 20000) -> str:
    """读文本文件，最多 max_bytes —— **截断必须留标记**。

    ★ 2026-11-23：原版直接 read_bytes()[:max_bytes] 静默截断，模型会把半截 PHP
      当成完整源码审计，然后得出"这里没有校验"的结论。
      截断是工具做的，就得让模型知道。
    """
    data = Path(path).read_bytes()
    text = data[:max_bytes].decode("utf-8", "replace")
    if len(data) > max_bytes:
        text += (
            "\n…（已截断：原文 %d 字节，只读了前 %d 字节；"
            "要看全部请分段读，或用 run_shell 里的 head/sed）" % (len(data), max_bytes)
        )
    return text


def _write_file(path: str, content: str) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"已写入 {p}（{len(content)} 字符）"


def _to_wsl_path(p: Path) -> str:
    """Windows 路径 → WSL 里的 /mnt/<盘>/... 路径。"""
    s = str(Path(p).resolve())
    if len(s) >= 2 and s[1] == ":":
        drive = s[0].lower()
        rest = s[2:].replace("\\", "/")
        return "/mnt/%s%s" % (drive, rest)
    return s.replace("\\", "/")


def _run_shell_wsl(workdir: Path, command: str, timeout: int = 60) -> str:
    """把命令放进 WSL(Ubuntu) 里跑 —— 这是不用 Docker 的"容器"。

    ★ 为什么非这样不可：在 Windows cmd 里拼复杂命令（curl payload、for /f 循环、
      百分号展开），实测 42% 的调用返回非零，而且大多不是能力问题，是转义问题。
      命令写成脚本文件再交给 bash 跑，引号一个都不用转义。

    命令先落到工作目录里一个**唯一命名的**临时脚本，再 bash 执行 —— 不做任何字符串拼接。
    （唯一命名是 2026-11-23 修的：两个执行者共用一个文件名会静默串命令。）
    """
    # ★ 2026-11-23：文件名必须唯一。原来固定叫 .agent_cmd.sh，而编排默认 2 个执行者
    #   共享同一个工作目录 —— A 写脚本、B 写脚本、A 再调用 bash，中间那 100ms
    #   就是一次静默串命令（a-05 一轮有 481 次机会）。mkstemp 之后各写各的。
    import os as _os
    import tempfile

    fd, script = tempfile.mkstemp(prefix=".agent_cmd_", suffix=".sh", dir=str(workdir))
    try:
        # ★ 必须写字节：Windows 上 write_text 会把 \n 变成 \r\n，
        #   bash 读到的是 "cd /mnt/e/xxx\r"，直接报 No such file or directory。
        body = "cd %s\n%s\n" % (_to_wsl_path(workdir), command)
        with _os.fdopen(fd, "wb") as fh:
            fh.write(body.encode("utf-8"))
        # ★ 超时要在 Linux 侧也兜一层：taskkill 杀掉的是 wsl.exe（Windows 侧），
        #   里面的 bash/nmap 可能还活着继续跑，占着靶场连接直到自己结束。
        #   timeout 到点先 SIGTERM、5 秒后 SIGKILL（-k 5）；外层 taskkill 只当备份。
        bash_cmd = 'bash "%s"' % _to_wsl_path(script)
        if _os.environ.get("FENLIU_SANDBOX") == "1":
            try:
                import shutil as _shutil
                if _shutil.which("bwrap"):
                    run_dir = Path(workdir).resolve()
                    tmp_dir = run_dir / "tmp"
                    tmp_dir.mkdir(parents=True, exist_ok=True)
                    repo = Path(__file__).resolve().parents[1]
                    resources = repo / "resources"
                    parts = ["bwrap", "--dev-bind", "/", "/", "--tmpfs", "/mnt/e"]
                    cur = Path("/")
                    for comp in run_dir.parts[1:]:
                        cur = cur / comp
                        parts += ["--dir", str(cur)]
                    parts += ["--bind", str(run_dir), str(run_dir)]
                    parts += ["--dir", "/mnt/e/dsh_workspace/agentlab/resources"]
                    parts += ["--ro-bind", str(resources),
                              "/mnt/e/dsh_workspace/agentlab/resources"]
                    parts += ["--bind", str(tmp_dir), "/tmp"]
                    parts += ["--chdir", str(run_dir), "bash", _to_wsl_path(script)]
                    bash_cmd = " ".join("'" + x.replace("'", "'\\''") + "'" for x in parts)
            except Exception:
                pass
        cmd = ('wsl -d Ubuntu -e timeout -k 5 %ds %s' % (max(1, int(timeout)), bash_cmd))
        return _run_shell(cmd, timeout=timeout + 10)
    except Exception as exc:
        return "[写入脚本失败] %s" % exc
    finally:
        try:
            _os.unlink(script)
        except OSError:
            pass


def _inside(workdir: Path, path: str) -> Path:
    """把文件工具的路径钉在任务工作目录里，并且不许越界。

    ★ 实战教训（2026-11-13，评测台第一次真跑）：read_file / write_file 原来直接
      用 `Path(path)`，相对路径按【进程 cwd】解析，不是按任务工作目录 ——
      agent 把 data.py / info.py 写到了仓库根，而 run_shell 却是 `cd <workdir> && ...`。
      两个工具基准不一致，等于隔离形同虚设。
      ⇒ 所有文件类工具统一走这里：相对路径拼 workdir，绝对路径也必须落在 workdir 内。
    """
    p = Path(path)
    root = Path(workdir).resolve()
    target = (p if p.is_absolute() else root / p).resolve()
    if root != target and root not in target.parents:
        raise PermissionError(f"路径越界: {path}（只允许在 {root} 内操作）")
    return target


def board_registry(workdir: Path, board, task_id: str = "") -> Registry:
    """带黑板的工具集 —— 在默认四个工具之外多三个。

    ★ 为什么 note / recall / read_fact 要分开，而不是把黑板全塞进 prompt：
      事实一多，全量渲染就把上下文吃光。所以 prompt 里只放【一行摘要】，
      要看全文必须显式 read_fact —— 这是"知道有这条"与"看清这条"的分离，
      也是省 token 的关键。
    """
    reg = default_registry(workdir)

    def note(kind: str, content: str, refs: str = "", status: str = "unverified",
             evidence_path: str = "", summary: str = "") -> str:
        """refs 是"依据哪几条已有事实"；status 是证据等级。

        ★ 为什么要让 agent 自己标等级：它最清楚"这是猜的、这是验过的"。
          但默认是 unverified —— 不给默认值，agent 就会把猜测当结论标成 accepted。
        """
        ref_list = [x.strip() for x in str(refs or "").split(",") if x.strip()]
        text = str(content or "").strip()
        # Guard: a note is the model's natural-language result summary, not a
        # serialized tool call.  Reject accidental {"call": ...} payloads.
        import re as _re
        if len(text) > 1800:
            return "ERROR: note content 太长（>1800 字符）；只写关键发现和结论，原始输出放 evidence_path/日志。"
        if "DSML" in text or (text.startswith("<") and "invoke" in text) or \
                _re.match(r'^\s*\{\s*"(call|tool|tool_call)"\s*:', text) or \
                ('"arguments"' in text and '"name"' in text and \
                 _re.search(r'"name"\s*:\s*"(run_shell|read_file|write_file|note|report_disposition)"', text)):
            return "ERROR: note content 必须是自然语言总结，不能放工具调用 JSON；请重新调用 note。"
        # task_id 可以是字符串，也可以是回调：独立 agent 自己认领/切换意图时，
        # 每条事实要挂到它当时正在做的那条意图上（否则推理树连不出 produce 边）。
        by = task_id() if callable(task_id) else task_id
        fact = board.add(kind, content, source="agent", refs=ref_list, produced_by=by,
                         evidence_path=str(evidence_path or ""),
                         evidence_status=status or "unverified",
                         overview=str(summary or ""))
        return "已记入黑板 %s [%s] %s" % (fact.id, fact.kind, fact.summary)

    def recall(query: str, limit: int = 8) -> str:
        hits = board.search(query, limit=limit)
        if not hits:
            return "(没有匹配的事实)"
        return "\\n".join("%s [%s] %s" % (f.id, f.kind, f.summary) for f in hits)

    def read_fact(fid: str) -> str:
        f = board.get(fid)
        return f.content if f else "(没有这条事实: %s)" % fid

    reg.add(Tool(
        name="note",
        description="把一条【已确认】的结论记进黑板，供本轮之后和下一次运行使用。"
                    "kind 只能是 host/service/vuln/cred/loot/flag/note。记结论，不记计划。",
        parameters={"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["host", "service", "vuln", "cred", "loot", "flag", "note"]},
            "content": {"type": "string", "description": "一句话说清：发生了什么、在哪、依据是什么"},
            "refs": {"type": "string", "description": "可选：这条结论依据哪几条已有事实（逗号分隔的事实 id，如 f002,f004）"},
            "status": {"type": "string", "enum": ["unverified", "candidate", "accepted", "rejected", "negated"],
                       "description": "证据等级：没验证过的用 unverified；只是怀疑用 candidate；亲自验证通过的用 accepted"},
        }, "required": ["kind", "content"]},
        fn=note,
        risk="write",
    ))
    reg.add(Tool(
        name="recall",
        description="在黑板上按关键词查已有事实（只返回一行摘要）。开工前先查一次，别重复别人做过的事。",
        parameters={"type": "object", "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer"},
        }, "required": ["query"]},
        fn=recall,
        risk="read",
    ))
    reg.add(Tool(
        name="read_fact",
        description="读取某条黑板的完整内容（摘要不够看时用）。",
        parameters={"type": "object", "properties": {"fid": {"type": "string"}}, "required": ["fid"]},
        fn=read_fact,
        risk="read",
    ))
    def record_feature_card(url: str, purpose: str, actors, inputs, processing: str,
                            downstream_consumers, observable_effects=None, storage: str = "",
                            confidence: float = 0.5, status: str = "inferred", evidence: str = "") -> str:
        """Persist a FeatureCard and return the gate decision."""
        from agentlab.graph import FeatureCard

        def as_list(value):
            if isinstance(value, str):
                text = value.strip()
                if not text:
                    return []
                try:
                    parsed = json.loads(text)
                    if isinstance(parsed, list):
                        return parsed
                except Exception:
                    pass
                return [x.strip() for x in text.split(",") if x.strip()]
            return list(value or [])

        def as_dicts(value):
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except Exception:
                    return []
            return [x for x in (value or []) if isinstance(x, dict)]

        card = FeatureCard.from_dict({
            "url": url,
            "purpose": purpose,
            "actors": as_list(actors),
            "inputs": as_list(inputs),
            "processing": processing,
            "storage": storage,
            "downstream_consumers": as_dicts(downstream_consumers),
            "observable_effects": as_dicts(observable_effects),
            "confidence": confidence,
            "status": status,
            "evidence": as_list(evidence),
        })
        errors = card.validate()
        if errors:
            return "功能卡被拒绝: " + "; ".join(errors)
        path = Path(workdir) / "feature_cards.json"
        existing = []
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                existing = raw if isinstance(raw, list) else raw.get("features", [])
            except Exception:
                existing = []
        key = card.id or card.url
        existing = [x for x in existing if (x.get("id") or x.get("url")) != key]
        existing.append({**card.__dict__, "id": card.id or key})
        path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
        return json.dumps({"ok": True, "feature": card.id or key, "gate": card.gate(), "path": str(path)}, ensure_ascii=False)

    reg.add(Tool(
        name="record_feature_card",
        description="交付一个页面/表单的功能卡。遇到表单、登录、上传、查询、后台入口时必须调用。"
                    "必须填写 purpose、actors、inputs、processing、downstream_consumers；"
                    "不知道消费者时用 type=unknown，但不要省略字段。",
        parameters={"type": "object", "properties": {
            "url": {"type": "string", "description": "页面/入口 URL"},
            "purpose": {"type": "string", "description": "这个页面/功能是做什么的，用业务语言描述"},
            "actors": {"type": "array", "items": {"type": "string"}, "description": "谁提交/谁使用"},
            "inputs": {"type": "array", "items": {"type": "string"}, "description": "字段/参数名"},
            "processing": {"type": "string", "description": "提交到哪里，如 POST /path"},
            "downstream_consumers": {"type": "array", "items": {"type": "object", "properties": {
                "type": {"type": "string"}, "role": {"type": "string"},
                "confidence": {"type": "number"}, "status": {"type": "string"}},
                "required": ["type"]}, "description": "下游消费者；未知用 type=unknown"},
            "observable_effects": {"type": "array", "items": {"type": "object", "properties": {
                "channel": {"type": "string"}, "confidence": {"type": "number"},
                "status": {"type": "string"}}, "required": ["channel"]}},
            "storage": {"type": "string"},
            "confidence": {"type": "number"},
            "status": {"type": "string", "enum": ["unknown", "hypothesis", "inferred", "observed", "confirmed", "rejected"]},
            "evidence": {"type": "string", "description": "逗号分隔的 fact id，如 f005,f013"},
        }, "required": ["url", "purpose", "actors", "inputs", "processing", "downstream_consumers"]},
        fn=record_feature_card,
        risk="write",
    ))
    def _recon_bundle():
        from agentlab.recon import ReconBundle
        path = Path(workdir) / "recon_bundle.json"
        if path.exists():
            return ReconBundle.load(path)
        return ReconBundle(path, run_id=Path(workdir).name,
                           target=os.environ.get("MINLOOP_TARGET", ""),
                           goal=os.environ.get("MINLOOP_GOAL", ""))

    def record_recon_node(node_type: str, label: str, attributes, local_id: str = "",
                          status: str = "observed", confidence: float = 0.5, evidence: str = "") -> str:
        """Persist one structured asset node into recon_bundle.json."""
        bundle = _recon_bundle()
        if isinstance(attributes, str):
            try:
                attributes = json.loads(attributes)
            except Exception:
                attributes = {"text": attributes}
        node = bundle.add_node(node_type, local_id, label, attributes or {}, status, confidence, evidence)
        try:
            from agentlab.recon import save_assets
            save_assets(bundle.path)
        except Exception:
            pass
        return json.dumps({"ok": True, "id": node["id"], "type": node["type"], "path": str(bundle.path)}, ensure_ascii=False)

    def record_recon_edge(source: str, target: str, relation: str,
                          status: str = "inferred", confidence: float = 0.5, evidence: str = "") -> str:
        """Persist a typed relationship between two recon nodes."""
        bundle = _recon_bundle()
        edge = bundle.add_edge(source, target, relation, status, confidence, evidence)
        try:
            from agentlab.recon import save_assets
            save_assets(bundle.path)
        except Exception:
            pass
        return json.dumps({"ok": True, "source": source, "target": target, "type": relation}, ensure_ascii=False)

    def record_recon_question(question: str, source_nodes: str = "") -> str:
        """Record an unresolved question for the next phase."""
        bundle = _recon_bundle()
        bundle.add_question(question, source_nodes)
        try:
            from agentlab.recon import ExplorationGraph, seed_exploration
            ep = Path(workdir) / "exploration.json"
            if not ep.exists():
                seed_exploration(bundle.path, ep)
            g = ExplorationGraph.load(ep, target=os.environ.get("MINLOOP_TARGET", ""), goal=os.environ.get("MINLOOP_GOAL", ""))
            g.ensure_goal(); g.add_question(question, source_nodes)
        except Exception:
            pass
        return "recorded open question"

    def record_recon_negative(direction: str, reason: str, evidence: str = "") -> str:
        """Record a tested negative direction, so it is not repeated."""
        bundle = _recon_bundle()
        bundle.add_negative(direction, reason, evidence)
        try:
            from agentlab.recon import ExplorationGraph, seed_exploration
            ep = Path(workdir) / "exploration.json"
            if not ep.exists():
                seed_exploration(bundle.path, ep)
            g = ExplorationGraph.load(ep, target=os.environ.get("MINLOOP_TARGET", ""), goal=os.environ.get("MINLOOP_GOAL", ""))
            g.ensure_goal(); g.add_negative(direction, reason, evidence)
        except Exception:
            pass
        return "recorded negative result"

    def record_exploration_observation(summary: str, evidence: str = "", verdict: str = "inconclusive") -> str:
        """Write an incremental observation while the Operator is still working."""
        from agentlab.recon import ExplorationGraph, seed_exploration
        ep = Path(workdir) / "exploration.json"
        if not ep.exists() and (Path(workdir) / "recon_bundle.json").exists():
            seed_exploration(Path(workdir) / "recon_bundle.json", ep)
        g = ExplorationGraph.load(ep, target=os.environ.get("MINLOOP_TARGET", ""), goal=os.environ.get("MINLOOP_GOAL", ""))
        g.ensure_goal()
        g.add_observation(summary, evidence, verdict)
        return "recorded exploration observation"

    def finalize_recon() -> str:
        """Validate recon_bundle.json and materialize assets.json."""
        from agentlab.recon import save_assets
        bundle = _recon_bundle()
        bundle.save()
        assets = save_assets(bundle.path)
        return json.dumps({"ok": True, "path": str(Path(workdir) / "assets.json"), "stats": assets.get("stats")}, ensure_ascii=False)

    def _node_props():
        return {"type": "object", "properties": {
            "node_type": {"type": "string", "enum": ["Host", "Service", "Endpoint", "Identity", "Secret", "Artifact", "Evidence"]},
            "label": {"type": "string"},
            "attributes": {"type": "object"},
            "local_id": {"type": "string"},
            "status": {"type": "string", "enum": ["observed", "inferred", "hypothesis", "confirmed", "rejected", "unknown"]},
            "confidence": {"type": "number"},
            "evidence": {"type": "string"},
        }, "required": ["node_type", "label", "attributes"]}

    reg.add(Tool(
        name="record_recon_node",
        description="把侦察发现写成结构化资产节点。node_type 只能是 Host/Service/Endpoint/Identity/Secret/Artifact/Evidence。"
                    "不要把关键信息只写成 note；产品/版本放 Service.attributes，用户名放 Identity，表单入口放 Endpoint。",
        parameters=_node_props(), fn=record_recon_node, risk="write",
    ))
    reg.add(Tool(
        name="record_recon_edge",
        description="写节点之间的关系。relation 只能是 exposes/serves/has_input/mentioned_in/found_in/supports/related_to。",
        parameters={"type": "object", "properties": {
            "source": {"type": "string"}, "target": {"type": "string"},
            "relation": {"type": "string", "enum": ["exposes", "serves", "has_input", "mentioned_in", "found_in", "supports", "related_to"]},
            "status": {"type": "string", "enum": ["observed", "inferred", "hypothesis", "confirmed", "rejected", "unknown"]},
            "confidence": {"type": "number"}, "evidence": {"type": "string"},
        }, "required": ["source", "target", "relation"]}, fn=record_recon_edge, risk="write",
    ))
    reg.add(Tool(
        name="record_recon_question",
        description="记录一个尚未验证的关键问题，供 Planner 下一轮处理。",
        parameters={"type": "object", "properties": {"question": {"type": "string"}, "source_nodes": {"type": "string"}}, "required": ["question"]},
        fn=record_recon_question, risk="write",
    ))
    reg.add(Tool(
        name="record_recon_negative",
        description="记录一个已尝试但不成立的侦察方向，避免 Planner/Operator 重复。",
        parameters={"type": "object", "properties": {
            "direction": {"type": "string"}, "reason": {"type": "string"}, "evidence": {"type": "string"},
        }, "required": ["direction", "reason"]}, fn=record_recon_negative, risk="write",
    ))
    reg.add(Tool(
        name="record_exploration_observation",
        description="执行过程中记录一条观察（可带 effective/ineffective/inconclusive），即使本轮超时也能保留。",
        parameters={"type": "object", "properties": {
            "summary": {"type": "string"}, "evidence": {"type": "string"}, "verdict": {"type": "string"},
        }, "required": ["summary"]}, fn=record_exploration_observation, risk="write",
    ))
    reg.add(Tool(
        name="finalize_recon",
        description="收尾：校验 recon_bundle.json，生成 assets.json 供 Planner/前端使用。Collector 结束前必须调用一次。",
        parameters={"type": "object", "properties": {}}, fn=finalize_recon, risk="write",
    ))

    gateway_url = os.environ.get("GATEWAY_URL", "").strip()
    if gateway_url:
        try:
            from agentlab.gateway_client import GatewayClient, gateway_registry
            external = gateway_registry(GatewayClient(gateway_url))
            for tool in external.all():
                reg.add(tool)
        except Exception:
            pass
    return reg


def _parse_http_enum(raw: str) -> list[dict]:
    """把 nmap http-enum 的输出行解析成 [{path, fingerprint}]。"""
    import re as _re
    hits = []
    for line in str(raw or "").splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        body = s[1:].lstrip("_ ").strip()
        m = _re.match(r"(/[^:\s]+):\s*(.+)$", body)
        if m:
            hits.append({"path": m.group(1), "fingerprint": m.group(2).strip()})
    return hits


def _sandbox_prefix(workdir: Path) -> list[str]:
    run_dir = Path(workdir).resolve()
    tmp_dir = run_dir / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    resources = Path(__file__).resolve().parents[1] / "resources"
    parts = ["bwrap", "--dev-bind", "/", "/", "--tmpfs", "/mnt/e"]
    cur = Path("/mnt")
    try:
        rel = run_dir.relative_to(Path("/mnt/e"))
        cur = Path("/mnt/e")
        for comp in rel.parts:
            cur = cur / comp
            parts += ["--dir", str(cur)]
    except ValueError:
        pass
    parts += ["--bind", str(run_dir), str(run_dir)]
    parts += ["--dir", "/mnt/e/dsh_workspace/agentlab/resources"]
    parts += ["--ro-bind", str(resources), "/mnt/e/dsh_workspace/agentlab/resources"]
    parts += ["--bind", str(tmp_dir), "/tmp"]
    parts += ["--chdir", str(run_dir)]
    return parts


def default_registry(workdir: Path) -> Registry:
    reg = Registry()
    workdir = Path(workdir).resolve()

    def shell(command: str) -> str:
        # 扫全端口这类命令 60 秒不够；用环境变量按需放宽（默认仍是 60）
        import os as _os
        limit = int(_os.environ.get("AGENTLAB_SHELL_TIMEOUT", "60"))
        if _os.environ.get("FENLIU_SANDBOX") == "1" and _os.path.exists("/usr/bin/bwrap"):
            try:
                parts = _sandbox_prefix(workdir) + [
                    "bash", "-c", "cd %s; %s" % (str(workdir), command)]
                return _run_shell(" ".join(shlex.quote(x) for x in parts), timeout=limit)
            except Exception:
                pass
        if _os.environ.get("AGENTLAB_SHELL", "cmd").lower() == "wsl":
            return _run_shell_wsl(workdir, command, timeout=limit)
        return _run_shell(f'cd "{workdir}" && {command}', timeout=limit)

    def read_inside(path: str) -> str:
        return _read_file(str(_inside(workdir, path)))

    def write_inside(path: str, content: str) -> str:
        return _write_file(str(_inside(workdir, path)), content)

    reg.add(Tool(
        name="run_shell",
        description="在任务工作目录里执行一条 shell 命令，返回 stdout/stderr 与退出码。",
        parameters={"type": "object", "properties": {"command": {"type": "string", "description": "要执行的命令"}},
                    "required": ["command"]},
        fn=shell,
        risk="exec",
    ))
    reg.add(Tool(
        name="read_file",
        description="读取一个文本文件的全部内容（最多 20000 字节）。",
        parameters={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        fn=read_inside,
        risk="read",
    ))
    reg.add(Tool(
        name="write_file",
        description="写入一个文本文件（覆盖），父目录会自动创建。",
        parameters={"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                    "required": ["path", "content"]},
        fn=write_inside,
        risk="write",
    ))
    def web_enum(url: str, timeout: int = 120) -> str:
        """对 HTTP 服务跑 nmap http-enum：走 nmap 自带指纹库（含 attacks 历史漏洞路径）。"""
        import json as _json
        from urllib.parse import urlparse
        raw_url = str(url or "").strip()
        if not raw_url:
            return _json.dumps({"ok": False, "error": "需要 url，例如 http://10.10.10.5/"}, ensure_ascii=False)
        if "://" not in raw_url:
            raw_url = "http://" + raw_url
        u = urlparse(raw_url)
        host = u.hostname or ""
        port = u.port or (443 if u.scheme == "https" else 80)
        if not host:
            return _json.dumps({"ok": False, "error": "url 里没有主机名: " + str(url)}, ensure_ascii=False)
        base = u.path if u.path and u.path != "/" else "/"
        if not base.endswith("/"):
            base += "/"
        mode = os.environ.get("AGENTLAB_SHELL", "").lower()
        cmd = "nmap -Pn -p %d --script http-enum" % int(port)
        if base != "/":
            cmd += " --script-args http-enum.basepath=%s" % base
        cmd += " " + host
        if mode not in ("cmd", "powershell") and os.name != "nt":
            cmd = "timeout %ds " % max(5, int(timeout)) + cmd
        raw = shell(cmd)
        hits = _parse_http_enum(raw)
        return _json.dumps({
            "ok": True, "tool": "nmap --script http-enum", "url": raw_url, "hits": hits,
            "raw": str(raw)[-4000:],
            "note": "hits 里的 fingerprint 是 nmap 指纹库给出的历史漏洞/设备标签，只是候选；"
                    "必须 GET 命中的 path 读正文核对真实证据（例如是否泄露凭据/私钥/源码），"
                    "不要把标签本身当结论。",
        }, ensure_ascii=False)

    reg.add(Tool(
        name="web_enum",
        description="Web 指纹 / 历史攻击面枚举：对 HTTP 服务执行 nmap --script http-enum，"
                    "它使用 nmap 自带指纹库（http-fingerprints.lua，含 attacks 分类的历史漏洞路径，"
                    "例如哈希命名的隐藏页），返回 {hits:[{path, fingerprint}], raw}。"
                    "发现 Web 服务后应先用它扫一轮再选深入方向；fingerprint 只是候选标签，"
                    "要 GET 命中路径读正文验证真实证据。",
        parameters={"type": "object", "properties": {
            "url": {"type": "string", "description": "HTTP 服务地址，例如 http://10.10.10.5/"},
            "timeout": {"type": "integer", "description": "超时秒数，默认 120"}},
            "required": ["url"]},
        fn=web_enum,
        risk="read",
    ))
    reg.add(Tool(
        name="finish",
        description="任务已完成时调用，把最终答案交回去。",
        parameters={"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]},
        fn=lambda answer: (_ for _ in ()).throw(Finish(answer)),
        risk="none",
    ))
    return reg

def clean_board_registry(workdir: Path, messages, caller: str = "__caller__") -> Registry:
    """工具集：通用 shell + 共享通信黑板，不注入任何旧事实图。

    run_shell 的结果只回到调用它的 Agent；只有显式 blackboard_write 才会进入
    两个/多个 Agent 共用的消息黑板。"""
    reg = default_registry(workdir)

    def board_read() -> str:
        if not getattr(messages, "entries", None):
            return "(通信黑板为空)"
        return "\n".join("[%s] %s: %s" % (e["id"], e.get("produced_by", "?"), e.get("content", ""))
                         for e in messages.entries)

    def board_write(message: str) -> str:
        e = messages.append(caller, str(message))
        return "已写入通信黑板 %s（对方下次读取时可见）" % e["id"]

    reg.add(Tool(
        name="blackboard_read",
        description="读取共享通信黑板：只包含 Agent 自己写出的消息，不含命令或工具输出。",
        parameters={"type": "object", "properties": {}},
        fn=board_read,
        risk="read",
    ))
    reg.add(Tool(
        name="blackboard_write",
        description="向共享通信黑板写一条你决定告诉对方的消息。命令和工具输出不会自动进入黑板。",
        parameters={"type": "object", "properties": {"message": {"type": "string", "description": "要给对方的消息"}},
                    "required": ["message"]},
        fn=board_write,
        risk="write",
    ))
    return reg

def clean_asset_registry(workdir: Path, messages, caller: str, graph, evidence) -> Registry:
    """Free communication + mandatory structured asset claims."""
    reg = clean_board_registry(workdir, messages, caller)

    def asset_read() -> str:
        return json.dumps(graph.snapshot(), ensure_ascii=False)

    def asset_commit(entities=None, properties=None, relations=None,
                     observation_refs=None, no_change=False, reason="") -> str:
        args = {"entities": entities or [], "properties": properties or [],
                "relations": relations or [], "observation_refs": observation_refs or [],
                "no_change": bool(no_change), "reason": reason}
        return json.dumps(graph.commit(caller, args, evidence), ensure_ascii=False)

    reg.add(Tool(
        name="asset_read",
        description="读取当前资产图快照（实体、属性、关系、证据引用与派生树）。",
        parameters={"type": "object", "properties": {}},
        fn=asset_read,
        risk="read",
    ))
    reg.add(Tool(
        name="asset_commit",
        description="强制提交资产图增量。发现实体/属性/关系时必须调用，并引用至少一个 observation_ref。"
                    "本轮无新资产时设 no_change=true 并说明 reason。"
                    "核心关系谓词与方向：service/web_application runs_on host；service listens_on host；"
                    "service serves web_application/web_endpoint；host exposes service/web_endpoint；"
                    "service authenticates_with credential；container contains item；hosted_on/mounted_on/part_of 指向父对象。"
                    "别名、未知谓词和反方向会被程序归一（未知谓词存为 ext.<动词>），响应里的 normalizations 说明改了什么。",
        parameters={"type": "object", "properties": {
            "entities": {"type": "array", "items": {"type": "object", "properties": {
                "ref": {"type": "string", "description": "本轮临时引用，如 e1"},
                "id": {"type": "string", "description": "已有资产 ID，可省略"},
                "name": {"type": "string"}, "type": {"type": "string"},
                "identifiers": {"type": "array", "items": {"type": "string"}},
                "description": {"type": "string"}}}},
            "properties": {"type": "array", "items": {"type": "object", "properties": {
                "subject": {"type": "string", "description": "本轮 ref 或已有资产 ID"},
                "predicate": {"type": "string"}, "value": {"type": "string"}}}},
            "relations": {"type": "array", "items": {"type": "object",
                "required": ["source", "predicate", "target"],
                "properties": {
                "source": {"type": "string"}, "predicate": {"type": "string"},
                "target": {"type": "string"}, "description": {"type": "string"}}}},
            "observation_refs": {"type": "array", "items": {"type": "string"}},
            "no_change": {"type": "boolean"}, "reason": {"type": "string"}}},
        fn=asset_commit,
        risk="write",
    ))
    return reg

