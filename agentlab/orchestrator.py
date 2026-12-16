"""编排 —— 一个规划者 + 若干执行者。

有两种调度模式：

**round（旧）**：规划 → 并发派发 → 等全部结束 → 再规划。
    问题：t001 第 31 秒就完成了，规划者要等最慢的 t002（368 秒）才醒。
    实测 e1-01 的 9 分钟里，有 6 分钟是这么被耗掉的。

**tick（新）**：每一秒看一眼 —— 谁完成了就收进来；触发器响了就派 reason；
    有空槽就派 explore。判定用的是从 Lucy 搬来的 reason_trigger（见 trigger.py）。

tick 模式的三个关键点：
    1. reason 不阻塞：它和 explore 一样是线程池里的一个任务；
    2. 触发靠 checkpoint 而不是"图变了"（细节见 trigger.py 顶部）；
    3. 谁先完成谁先回来 —— 用 submit 而不是 map。
"""
from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .board import Board
from .goal import GoalSpec
from .llm import LLM
from .loop import Agent
from .contracts import load as load_contract
from .planner import PROMPT as PLANNER_PROMPT
from .planner import parse_plan, render_tasks
from .tasks import Task, TaskStore
from .trigger import (ReasonCheckpoint, reason_checkpoint_decision,
                      reason_trigger)

REASON_KEY = "__reason__"
SCOUT_PREFIX = "持续侦查：扩展攻击面"
SCOUT_RULES = """只做侦察，不做利用。目标是扩大攻击面并把结果写进黑板。
1) 先看黑板：哪些面已经系统看过、哪些只是手工碰过；优先补没看过的面。
2) 每批选 1~2 个面：端口/服务版本、Web 目录与备份、vhost/子域、参数、角色/API。
3) 只对已授权目标操作；命令加超时，别用长时间全量爆破。
4) 每批至少写 1 条新事实；结束前写一条 note：本批覆盖了什么、下一个没看的面是什么。
不要重复黑板里已有的结论，不要深挖单个漏洞。"""


@dataclass
class Round:
    index: int
    plan_reason: str
    dispatched: list[Task] = field(default_factory=list)
    done: bool = False


@dataclass
class Report:
    rounds: list[Round] = field(default_factory=list)
    finished: bool = False
    reason: str = ""
    reason_triggered: int = 0        # 规划者被唤醒了几次
    explore_dispatched: int = 0
    bootstrap_dispatched: int = 0    # 起跑兜底方向（planner 挂了也有人干活）
    merged_duplicates: int = 0       # 同名方向被合并的次数（不再新开一条）
    chain_cancelled: int = 0         # 同一方向的存活时长到上限、被结案的次数
    planner_error: str = ""          # 规划者最后一次失败的原因（要落 run.json）
    experience_injected: int = 0     # 有几条任务的 brief 里注入了历史经验
    scout_dispatched: int = 0        # 常驻侦察批次


class Orchestrator:
    def __init__(
        self,
        llm: LLM,
        board: Board,
        workdir: Path,
        registry_factory=None,
        workers: int = 2,
        max_rounds: int = 3,
        max_new_tasks: int = 2,
        steps_per_task: int = 8,
        seconds_per_task: int = 300,
        trace_dir: Path | None = None,
        live_dir: Path | None = None,
        tasks_path: Path | None = None,
        total_seconds: int = 0,
        mode: str = "tick",
        done_when: str = "",
        reason_cooldown: float = 60.0,
        reason_max_attempts: int = 3,
        flag_count: int = 1,                 # 这题要收几个 flag（b 系列每题 4 个）
        reason_min_interval: float = 30.0,   # reason 最小间隔（去抖）
        seed_tasks: list = None,             # 起跑前先塞的方向（续跑用）
        planner_llm=None,                    # 规划者单独的 LLM（为了分开记录提示词）
        # ── 2026-11-23：按 Cairn 的做法补的四个开关 ──────────────────
        policy=None,                         # Policy 对象；None = 不启用授权闸门
        audit_path: str = "",                # 审计日志路径（JSONL，一行一次判定）
        bootstrap_title: str = "",           # 起跑兜底方向；空 = 不启用
        bootstrap_detail: str = "",
        probe_seconds: int = 0,              # >0 时，"没产出过的方向"先给短片（Cairn 分档）
        max_chain_seconds: float = 1800.0,   # 同一方向的总存活上限（0 = 不限）
        conclude: bool = True,               # 超时后先收尾（写 note）再结束
        reserve_seconds: float = 45.0,       # 留给收尾/报告的预算，不许被任务吃光
        shell_timeout: float = 0.0,          # 传进 brief，让执行者知道单条命令的上限
        experience_dir: str = "",            # 经验库目录；空 = 用 AGENTLAB_EXPERIENCE_DIR 或默认
        scout: bool = False,                 # 常驻侦察：始终保留一条低优先级侦察任务
    ):
        self.llm = llm
        self.board = board
        self.workdir = Path(workdir)
        self.workers = workers
        self.max_rounds = max_rounds
        self.max_new_tasks = max_new_tasks
        # 0 = 不限步数：只靠时间预算兜底
        self.steps_per_task = 10**6 if (steps_per_task or 0) <= 0 else steps_per_task
        self.seconds_per_task = seconds_per_task
        self.trace_dir = trace_dir
        self.live_dir = live_dir
        self.total_seconds = total_seconds
        self.mode = mode
        self.done_when = done_when
        self.reason_cooldown = reason_cooldown
        self.reason_max_attempts = reason_max_attempts
        self.flag_count = max(1, flag_count)
        self.reason_min_interval = reason_min_interval
        self.last_reason_at = 0.0
        self.seed_tasks = list(seed_tasks or [])
        self.planner_llm = planner_llm
        self.policy = policy
        self.audit_path = audit_path
        self.bootstrap_title = (bootstrap_title or "").strip()
        self.bootstrap_detail = bootstrap_detail or ""
        self.probe_seconds = max(0, int(probe_seconds or 0))
        self.max_chain_seconds = float(max_chain_seconds or 0)
        self.conclude = bool(conclude)
        self.reserve_seconds = max(0.0, float(reserve_seconds or 0))
        self.shell_timeout = float(shell_timeout or 0)
        # ★ 空 = 不启用。目录解析放在 run_orch 里，测试/嵌入调用默认无副作用。
        self.experience_dir = experience_dir or ""
        self.experience_injected = 0
        self.scout = bool(scout)
        self._scout_seq = 0
        self._scout_dispatched = 0
        self._bootstrap_dispatched = False
        # ★ 早停信号：达成目标后让还在跑的 worker 在下一个 step 自行收尾。
        #   不靠杀线程（杀不掉），靠它自己看见信号。
        self.stop_event = threading.Event()

        self._started_at = 0.0
        self.store = TaskStore(tasks_path or (self.workdir / "tasks.jsonl"))
        self._lock = threading.Lock()
        self.goal = ""

        # 触发器状态（进程内，重启等于 initial —— 和 Lucy 一致）
        self.checkpoint: ReasonCheckpoint | None = None
        self.reason_fail_until = 0.0
        self.reason_attempts = 0
        self.planner_done = False
        self.done_without_evidence = 0
        self.give_up_reason = ""
        self.planner_error = ""
        self.planner_errors: list = []
        self.merged_duplicates = 0
        self.chain_cancelled = 0

        if registry_factory is None:
            from .tools import board_registry

            registry_factory = lambda wd, tid="": board_registry(wd, self.board, task_id=tid)  # noqa: E731
        self.registry_factory = registry_factory

    # -- 账目 ---------------------------------------------------------------
    def remaining(self) -> float:
        if not self.total_seconds or not self._started_at:
            return float("inf")
        return self.total_seconds - (time.time() - self._started_at)

    def open_intent_count(self) -> int:
        return sum(1 for t in self.store.all() if t.status in ("pending", "running"))

    def pending_tasks(self) -> list[Task]:
        # 排序：priority 升序（1 先跑）→ created 升序（同优先级最老优先，防饿死）
        return sorted([t for t in self.store.all() if t.status == "pending"],
                      key=lambda t: (getattr(t, "priority", 2), t.created))

    @staticmethod
    def _looks_like_flag_text(text: str) -> bool:
        """flag.txt 里必须是像 flag 的东西，不能是 banner/日志。"""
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

    def done_file_exists(self) -> bool:
        # ★ 不能只看文件是否存在：跑分脚本会先建一个空的 flag.txt 占位，
        #   只看 exists() 会让 agent 在第 0 秒就收工（实测踩过：耗时 0s、黑板 0 条）。
        #   必须「存在 + 非空」才算达成。
        if not self.done_when:
            return False
        p = Path(self.done_when)
        try:
            return p.exists() and self._looks_like_flag_text(
                p.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            return False

    def flags_found(self) -> set:
        # 黑板上已经拿到的 flag 值（去重）。
        # ★ 去重：同一个 flag 可能被多个方向各写一遍。
        # ★ 数个数：b 系列每题 4 个 flag，拿到一个就收工会白丢 750 分。
        import re as _re
        pat = _re.compile(r"[A-Za-z0-9_]{2,20}\{[^}\n]{2,}\}")
        out = set()
        for f in self.board.all():
            if f.kind == "flag":
                out |= set(pat.findall(f.content or ""))
        return out

    def board_has_flag(self) -> bool:
        return bool(self.flags_found())

    def _target_hits(self) -> set:
        """按 target.json 里的模式找目标物（HTB 的 32 位十六进制、user.txt 等）。

        ★ 只在 target.json 存在时启用。否则默认的 flag 模式会把普通 32 位串
          误判成"已拿到"，把历史数据（全是 flag{...}）也搅乱。
        """
        path = Path(self.workdir) / "target.json"
        if not path.exists():
            return set()
        try:
            spec = GoalSpec.load(self.workdir)
        except Exception:
            return set()
        hits = set()
        for f in self.board.all():
            if f.kind in ("flag", "loot", "goal"):
                text = f.content or ""
                for h in spec.find_all(text):
                    if self._goal_hit_ok(f, h, text):
                        hits.add(h)
        return hits

    @staticmethod
    def _goal_hit_ok(fact, hit: str, text: str) -> bool:
        """32 位十六进制太容易撞：目录名/哈希/ETag 都会命中。

        ★ r5 实测：Bludit 的 uploads 目录名 cb61215d1da7ab53109f291c76af17b2
          被当成 root.txt，404 秒就误判"已达成"。
        规则：只有 kind=flag，或命中串附近出现 root.txt/user.txt/proof.txt/flag/owned/pwned，
        且不是路径片段（前后是 / 或 \）时，才算目标物。
        """
        import re as _re
        if not _re.fullmatch(r"[0-9a-fA-F]{32}", hit or ""):
            return True
        if getattr(fact, "kind", "") == "flag":
            return True
        low = (text or "").lower()
        if not _re.search(r"(root|user|proof)\.txt|flag|owned|pwned", low):
            return False
        idx = (text or "").find(hit)
        before = text[idx - 1:idx] if idx > 0 else ""
        after = text[idx + len(hit):idx + len(hit) + 1] if idx >= 0 else ""
        if before in ("/", "\\") or after in ("/", "\\"):
            return False
        return True

    def targets_found(self) -> set:
        """所有"算目标物"的证据：flag 正则 + target.json 模式。"""
        return set(self.flags_found()) | self._target_hits()

    def goal_achieved(self) -> bool:
        # 达成 = 拿到的目标物数够了。
        # 单旗题（flag_count=1）额外认产物文件：有些题直接把 flag 写进 flag.txt 就完事。
        # 规划者申报的完成标志优先（带证据、写进黑板）
        for f in self.board.all():
            if f.kind == "goal" and f.evidence_status != "rejected":
                return True
        if len(self.targets_found()) >= self.flag_count:
            return True
        return self.flag_count == 1 and self.done_file_exists()

    # -- 方向链（按标题归一）------------------------------------------------
    # ★ 2026-11-23：planner 的"重试"是新建任务，所以没有 Cairn 的 intent id 可沿。
    #   实测 a-05 的 t007/t009 连标题都一样（"认证态枚举 /api/ 接口"），
    #   用归一化标题近似"同一条方向"，就能把 Cairn 那两条规则搬过来：
    #     · 没产出过的方向只给短片（probe_seconds）
    #     · 同一方向存活超过上限且零产出 ⇒ 结案，不再派发
    @staticmethod
    def _chain_key(title: str) -> str:
        import re as _re
        return _re.sub(r"[\s\W_]+", "", title or "").lower()

    def _chain_tasks(self, title: str) -> list:
        key = self._chain_key(title)
        if not key:
            return []
        return [t for t in self.store.all() if self._chain_key(t.title) == key]

    def _chain_earned_full(self, title: str) -> bool:
        """这条方向值不值得给"整片"。

        Cairn 的判据是"已产出 ≥2 条 fact 或含 flag"（tasks/explore.py::_earned_full_slice）。
        这里照抄那个阈值：产出过东西的方向才配拿满时间，否则先花小钱试探。
        """
        facts = 0
        flag = False
        for t in self._chain_tasks(title):
            for fid in (t.produced or []):
                f = self.board.get(fid)
                if not f:
                    continue
                facts += 1
                if f.kind == "flag":
                    flag = True
        return flag or facts >= 2

    def _chain_expired(self, title: str) -> bool:
        """同一方向存活超过上限且零产出 ⇒ 不再派发（Cairn max_intent_lifetime_seconds）。

        ★ 无状态：只读 tasks.jsonl 里的 created，重启不丢 ——
          这正是 Cairn 用"墙钟上限"替代"给超时计数加持久化"的原因。
        """
        if self.max_chain_seconds <= 0:
            return False
        if self._chain_earned_full(title):
            return False
        chain = self._chain_tasks(title)
        oldest = min((t.created or 0) for t in chain) if chain else 0
        return bool(oldest) and (time.time() - oldest) > self.max_chain_seconds

    def _slice_seconds(self, task: Task) -> float:
        """这条任务能拿多少墙钟。三件事一起管：方向分档、剩余预算、收尾余量。"""
        want = float(self.seconds_per_task)
        if self.probe_seconds > 0 and not self._chain_earned_full(task.title):
            want = float(self.probe_seconds)
        rem = self.remaining()
        if rem != float("inf"):
            want = max(30.0, min(want, rem - self.reserve_seconds))
        return want

    # -- 规划 ---------------------------------------------------------------
    def _coverage_observation(self) -> str:
        """给规划者看"地图上的空白"，不是命令它去做什么。

        为什么不做成硬规则：
            "必须跑 gobuster" 是把我们的先验塞给模型；它可能因此错过别的入口。
            这里只陈述一个可核对的事实 —— 有没有系统枚举记录、任务是否挤在一个入口；
            补不补、怎么补，由模型自己判断。
        """
        import re as _re
        facts = self.board.all()
        tasks = self.store.all()
        text = " ".join((f.content or "") for f in facts) + " " + " ".join(
            ((t.title or "") + " " + (t.detail or "")) for t in tasks)
        # 任务集中在哪些路径上（只看标题，详情里的 /root/proof.txt 是目标文件，不是入口）
        counts = {}
        for t in tasks:
            for m in _re.findall(r"/[a-z0-9_-]{2,}", (t.title or "").lower()):
                counts[m] = counts.get(m, 0) + 1
        top = max(counts.items(), key=lambda kv: kv[1]) if counts else ("", 0)
        root_done = bool(_re.search(r"根目录.{0,30}(枚举|爆破|gobuster)|gobuster.{0,40}根目录", text, _re.I))
        if top[1] >= 3 and top[0] not in ("/", "") and not root_done:
            return ("（覆盖观察，不是命令）最近 %d 条任务都围绕 %s；黑板里没有"
                    "根目录/其他入口的系统枚举记录。要不要补覆盖、怎么补，由你判断。"
                    % (top[1], top[0]))
        if len(tasks) >= 4 and not root_done:
            return ("（覆盖观察，不是命令）黑板里还没有系统枚举（目录/参数/子域）的记录；"
                    "当前入口可能只是手工碰到的。要不要补覆盖、怎么补，由你判断。")
        return ""

    def plan(self):
        try:
            board_text = self.board.render()
            obs = self._coverage_observation()
            if obs:
                board_text += "\n\n" + obs
            prompt = PLANNER_PROMPT.format(
                goal=self.goal,
                board=self.board.render(limit=0),
                tasks=render_tasks(self.store.all(), board=self.board),
                max_new=self.max_new_tasks,
                contract=load_contract("reason"),
            )
        except (KeyError, IndexError) as exc:
            # ★ 模板里的花括号漏转义会让每次规划都炸，而报错和"模型失败"长得一样。
            raise RuntimeError(
                "规划者提示词模板有未转义的花括号 %r —— 代码 bug，不是模型问题" % (exc,)
            ) from exc
        if getattr(self, "planner_llm", None) is not None:
            reply = self.planner_llm.chat([{"role": "user", "content": prompt}])
        else:
            reply = self.llm.chat([{"role": "user", "content": prompt}])
        return parse_plan(reply.message.get("content") or reply.reasoning or "")

    def _run_reason(self) -> bool:
        """规划者的一次唤醒。返回是否成功（决定 checkpoint 要不要推进）。"""
        try:
            plan = self.plan()
        except Exception as exc:
            # ★ 2026-11-23：失败必须留痕。e1-06/e2-01/e2-02 三次 10 分钟全废，
            #   run.json 里一个字都没有，事后只能靠"prompts 目录是空的"反推。
            self.planner_error = "%s: %s" % (type(exc).__name__, exc)
            self.planner_errors.append({"ts": time.time(), "error": self.planner_error})
            return False
        # ★ JSON 解析失败不是"没有新方向"。原版把它当成功 ⇒ checkpoint 推进 ⇒
        #   下一轮直接收尾，一题都还没开始打就结束了。现在按失败处理，走冷却重试。
        if (plan.reason or "").startswith("规划者返回的 JSON 解析失败"):
            self.planner_error = plan.reason
            self.planner_errors.append({"ts": time.time(), "error": plan.reason})
            return False

        if plan.done:
            # ★★ 规划者不能单独宣布"完成"。
            #   实测（2026-11-20 第三次跑 e1-01）：它跑了 5 分 47 秒、只有 2 条事实，
            #   就报 done=True 收工了 —— 一题都没解出来。
            #   所以"完成"必须有【证据】：产物文件有内容，或黑板上已有 flag 事实。
            #   没证据的 done 当"这轮提不出新方向"处理，并计数；反复如此才放弃。
            if self.goal_achieved():
                self.planner_done = True
            else:
                self.done_without_evidence += 1
                if self.done_without_evidence >= 2:
                    self.give_up_reason = "规划者连续声称完成但没有证据（黑板无 flag、产物为空）"
                    self.planner_done = True

        # ★ 规划者主动申报"目标达成"：必须给证据，证据要真实存在。
        #   通过后往黑板写一条 kind=goal 的事实 —— 它是全系统【唯一】的完成标志，
        #   前端、验证者、统计都读它，不再各自用正则猜。
        if getattr(plan, "goal_achieved", False):
            board_ids = {f.id for f in self.board.all()}
            evidence = [e for e in (plan.goal_evidence or []) if e in board_ids]
            missing = [e for e in (plan.goal_evidence or []) if e not in board_ids]
            if evidence:
                summary = (plan.goal_summary or "").strip() or "目标达成"
                self.board.add(
                    "goal",
                    "目标达成：%s（依据 %s）" % (summary, ",".join(evidence)),
                    source="planner",
                    refs=evidence,
                    produced_by="planner",
                )
                self.planner_done = True
            else:
                # 申报了但证据对不上 —— 当作"没有证据的完成"，并记下原因
                self.done_without_evidence += 1
                self.give_up_reason = ("规划者申报达成，但依据 %s 在黑板里不存在"
                                       % (",".join(missing) or "（空）"))
                if self.done_without_evidence >= 2:
                    self.planner_done = True

        with self._lock:
            # 1) 先处理 cancel / raise：让排队队列反映规划者的价值判断
            for item in getattr(plan, "cancel", []) or []:
                tid = str(item.get("id") or "")
                t = self.store.get(tid)
                if t is not None and t.status == "pending":
                    t.status = "cancelled"
                    t.result = "规划者取消：%s" % (item.get("why") or "")[:120]
                    t.ended_at = time.time()
                    self.store.update(t)
            for item in getattr(plan, "raise_", []) or []:
                tid = str(item.get("id") or "")
                t = self.store.get(tid)
                if t is not None and t.status == "pending":
                    t.priority = 1
                    t.result = (t.result or "") + " [提升：%s]" % (item.get("why") or "")[:80]
                    self.store.update(t)

            # 2) 派新任务：P1 最多 2 条（防止"每条都重要"= 没有重要的）
            p1_used = sum(1 for t in self.store.all() if t.status == "pending" and t.priority == 1)
            open_keys = {self._chain_key(t.title) for t in self.store.all()
                         if t.status in ("pending", "running")}
            for pt in plan.tasks[: self.max_new_tasks]:
                key = self._chain_key(pt.title)
                # ★ 同一条方向已经有在跑的 ⇒ 不再新开一条。
                #   实测 a-05：planner 给 t007 和 t009 起了完全相同的标题，两条并行跑了
                #   276 秒和 104 秒做同一件事。Cairn 那边是合并意图（merge 边），
                #   这里最省事的等价做法是"不派"。
                if key and key in open_keys:
                    self.merged_duplicates += 1
                    continue
                # ★ 同一方向存活超上限且零产出 ⇒ 结案（Cairn max_intent_lifetime_seconds）
                if key and self._chain_expired(pt.title):
                    self.chain_cancelled += 1
                    continue
                prio = getattr(pt, "priority", 2)
                if prio == 1:
                    if p1_used >= 2:
                        prio = 2
                    else:
                        p1_used += 1
                self.store.add(pt.title, pt.detail, pt.from_facts, priority=prio)
                if key:
                    open_keys.add(key)

            # 3) 规划者给不出方向时，用兜底方向顶上。
            #    Cairn 的 bootstrap 就是这个角色：规划者不可靠是已知事实，
            #    但"先做一次侦察"在任何题目上都成立 —— 至少不会 0 任务烧完 10 分钟。
            if (not plan.done and not plan.tasks and self.bootstrap_title
                    and not self._bootstrap_dispatched and self.open_intent_count() == 0):
                self.store.add(self.bootstrap_title,
                               self.bootstrap_detail or self.bootstrap_title,
                               [], priority=1)
                self._bootstrap_dispatched = True
        return True

    # -- 执行 ---------------------------------------------------------------
    def _run_task(self, task: Task) -> Task:
        task.status = "running"
        task.started_at = time.time()
        task.worker = task.id
        self.store.update(task)

        # ★ 2026-11-23：时间片按"方向分档 + 剩余预算 + 收尾余量"算，不再固定 600 秒。
        #   实测 htb：--task-seconds 240 时三条全端口/指纹任务全部在 240 秒被切断，
        #   黑板最后只剩 1 条有效事实；而 --task-seconds 600 + --total-minutes 10
        #   又会让一条任务吃光全局预算。这两个都是"预算没有和剩余时间联动"。
        seconds = self._slice_seconds(task)

        brief = (
            "你领到一条任务，只能做这一条：\n\n"
            "# 任务\n%s\n\n# 细节\n%s\n\n"
            "# 你的依据（黑板上的事实）\n%s\n\n"
            "# 规矩\n"
            "1. 先把确认到的结论用 note 记进黑板，再继续下一步。\n"
            "2. 只做这一条任务，不要顺手做别的事。\n"
            "3. 做完调用 finish，把结论一句话写进 answer。\n"
            "4. 做不完也要 finish，说明卡在哪 —— 不要空转到步数用完。\n"
            "5. 结束前必须在黑板留一条 note：做了什么、结果如何。失败也要留。"
        ) % (task.title, task.detail, self._fact_brief(task.from_facts))
        # ★ 经验注入：同类任务的历史结论。只作为线索，明确写"先验证再照搬"，
        #   防止把上一次的路径当成这次的事实（靶场每次实例不同）。
        if self.experience_dir:
            try:
                from .experience import inject
                exp = inject("%s\n%s\n%s" % (self.goal, task.title, task.detail),
                             top_k=2, directory=self.experience_dir, max_chars=900)
                if exp:
                    brief += "\n\n" + exp
                    self.experience_injected += 1
            except Exception:
                pass

        # ★ 把墙钟预算写进 brief —— 执行者不知道预算，就会把整片时间花在第一条长扫描上。
        if seconds:
            brief += ("\n\n# 预算\n这一条最多跑 %d 秒，到点会被强制收尾（不是强杀）。"
                      "先做最可能拿到结果的那件事；长命令自己加 timeout。" % int(seconds))
            if self.shell_timeout:
                brief += "单条 shell 命令上限 %d 秒。" % int(self.shell_timeout)

        live = None
        if self.live_dir is not None:
            from .live import Live

            live = Live(Path(self.live_dir) / ("%s.json" % task.id), worker=task.id, task=task.title)
            live.update(status="running")

        # ★ 授权闸门：策略从文件来，执行者看不到它，规划者也改不了它。
        registry = self.registry_factory(self.workdir, task.id)
        if self.policy is not None:
            from .policy import AuditLog, PolicyValidator, guarded_registry

            registry = guarded_registry(
                registry,
                PolicyValidator(self.policy, AuditLog(self.audit_path or None)),
                priority=getattr(task, "priority", 2),
                task_id=task.id,
            )

        agent = Agent(
            llm=self.llm,
            registry=registry,
            max_steps=self.steps_per_task,
            trace_dir=self.trace_dir,
            deadline_s=seconds,
            board=self.board,
            live=live,
            stop_event=self.stop_event,
            task_id=task.id,
            deadline_conclude=self.conclude,
        )
        try:
            res = agent.run(brief)
            task.result = res.answer or "(无结论)"
            task.status = "done" if res.finished else "failed"
        except Exception as exc:
            task.result = "%s: %s" % (type(exc).__name__, exc)
            task.status = "failed"

        with self._lock:
            # ★ 归属必须用事实自带的 produced_by，不能用"执行窗口内的全局差异"。
            #   实测（2026-11-20 a-05）：两个 worker 并发时，t011 产出的 8 条事实
            #   被全部算到同时段在跑的 t002 头上 —— 于是"哪类方向有产出"的统计全错，
            #   而规则表正是靠这个统计决定升降级的。标签错 → 规则错 → 调度错。
            task.produced = [f.id for f in self.board.all() if f.produced_by == task.id]
            task.ended_at = time.time()
            if not task.produced:
                fact = self.board.add(
                    "note",
                    "[%s] %s → %s" % (task.status, task.title, (task.result or "无结论")[:200]),
                    source="orchestrator",
                    produced_by=task.id,
                    evidence_status="unverified",
                )
                task.produced = [fact.id]
            self.store.update(task)

        if live is not None:
            live.update(status=task.status, result=task.result[:300])
        return task

    def _fact_brief(self, ids) -> str:
        if not ids:
            return "(无)"
        lines = []
        for fid in ids:
            f = self.board.get(fid)
            lines.append("- %s [%s] %s" % (fid, f.kind, f.content[:200]) if f else "- %s（不存在）" % fid)
        return "\n".join(lines)

    # -- 旧模式：按轮 -------------------------------------------------------
    def _run_rounds(self, report: Report) -> Report:
        for i in range(1, self.max_rounds + 1):
            if self.remaining() <= 20:
                report.reason = "总时长预算用尽"
                break
            try:
                plan = self.plan()
            except Exception as exc:
                self.planner_error = "%s: %s" % (type(exc).__name__, exc)
                self.planner_errors.append({"ts": time.time(), "error": self.planner_error})
                report.reason = "规划者失败：%s" % self.planner_error
                break
            round_ = Round(index=i, plan_reason=plan.reason, done=plan.done)
            report.rounds.append(round_)
            if plan.done:
                report.finished = True
                report.reason = plan.reason
                break
            if not plan.tasks:
                report.reason = "规划者没有派出任何新任务（%s）" % plan.reason
                break
            created = []
            for pt in plan.tasks:
                created.append(self.store.add(pt.title, pt.detail, pt.from_facts))
            round_.dispatched = created
            with ThreadPoolExecutor(max_workers=min(self.workers, len(created))) as pool:
                list(pool.map(self._run_task, created))
            report.reason = plan.reason
        return report

    # -- 新模式：按槽位 -----------------------------------------------------
    def _ensure_scout(self, first: bool = False) -> None:
        """常驻侦察：始终留一条 scout 在队里，低优先级，让利用任务先跑。

        注意：它不是"再派一个侦察任务"，而是替代一次性 bootstrap —
        每批结束自动续下一批，直到预算/目标结束。
        """
        if not self.scout:
            return
        if self.goal_achieved() or self.remaining() <= 60:
            return
        for t in self.store.all():
            if (t.title or "").startswith(SCOUT_PREFIX) and t.status in ("pending", "running"):
                return
        self._scout_seq += 1
        if first and self.bootstrap_detail:
            detail = self.bootstrap_detail + "\n\n" + SCOUT_RULES
        else:
            detail = SCOUT_RULES + "\n\n换一个与上一批不同的面：先读黑板，别重复已覆盖的结论。"
        self.store.add("%s #%d" % (SCOUT_PREFIX, self._scout_seq), detail, [], priority=3)
        self._scout_dispatched += 1

    def _run_tick(self, report: Report) -> Report:
        running: dict[str, object] = {}
        # ★ 不用 with：ThreadPoolExecutor.__exit__ 会 shutdown(wait=True)，
        #   早停时它要等所有在跑的 worker 结束才能返回 —— 实测 flag 第 5 秒就拿到了，
        #   函数却等到第 91 秒（worker 手上那条 30 秒的命令链还没跑完）。
        pool = ThreadPoolExecutor(max_workers=max(1, self.workers + 1))
        try:
            while True:
                # 1) 收工判定 —— 两条通道都算：产物文件有内容，或黑板上已有 flag 事实
                if self.goal_achieved():
                    report.finished = True
                    report.reason = ("目标产物已生成：%s" % self.done_when
                                     if self.done_file_exists() else "黑板上已记录 flag 事实")
                    self.stop_event.set()   # 让在跑的 worker 尽快收尾
                    break
                if self.planner_done and not running and not self.pending_tasks():
                    report.finished = self.goal_achieved()
                    report.reason = (self.give_up_reason or
                                     ("规划者判定目标已达成" if report.finished
                                      else "规划者判定完成，但没有任何证据"))
                    break
                if self.remaining() <= 5:
                    report.reason = "总时长预算用尽"
                    break

                # 2) 收已完成的
                reaped = False
                for key in [k for k, f in running.items() if f.done()]:
                    reaped = True
                    fut = running.pop(key)
                    if key == REASON_KEY:
                        ok = False
                        try:
                            ok = bool(fut.result())
                        except Exception:
                            ok = False
                        # ★ advance 在"失败未到上限"时是 False —— 也就是 checkpoint 不推进，
                        #   保住触发源（trigger.py 里那条"永久死锁"的教训）。失败达上限时
                        #   advance=True 且 give_up=True：此时直接收工，推不推进都无所谓。
                        _advance, give_up = reason_checkpoint_decision(
                            "success" if ok else "failed", self.reason_attempts, self.reason_max_attempts)
                        if ok:
                            self.reason_attempts = 0
                            self.checkpoint = ReasonCheckpoint(
                                fact_count=len(self.board.all()),
                                hint_count=0,
                                open_intent_count=self.open_intent_count(),
                                last_idle_replan_facts=(self.checkpoint.last_idle_replan_facts
                                                        if self.checkpoint else -1),
                            )
                        else:
                            self.reason_attempts += 1
                            self.reason_fail_until = time.time() + self.reason_cooldown
                            if give_up:
                                # ★ 2026-11-23：原来只改一句 reason，循环照转 —— 实测
                                #   planner 全失败时 25 秒内被唤醒 25 次、任务 0 条、预算烧光。
                                #   现在置 planner_done，让上面的收工判定把循环收掉。
                                report.reason = ("规划者连续 %d 次失败，放弃本轮规划：%s"
                                                 % (self.reason_attempts,
                                                    self.planner_error or "未知原因"))
                                self.give_up_reason = report.reason
                                self.planner_done = True
                    continue

                # ★ 刚收完东西要【回到循环头】重新判定收工条件。
                #   否则会出现：reason 刚说 done=True、任务也收完了，
                #   却因为先走到"全都空了"分支而直接 break，finished 永远是 False。
                if reaped:
                    continue

                # 2.5) 常驻侦察：始终留一条 scout（P3，利用任务优先）
                self._ensure_scout()

                # 3) 触发器：该不该唤醒规划者
                #    ★ 去抖：worker 一口气写 5 条事实时，别触发 5 次规划。
                #      两个条件都要满足：触发器响 + 距上次规划超过最小间隔。
                explore_running = sum(1 for k in running if k != REASON_KEY)
                now = time.time()
                can_reason = (not self.planner_done
                              and REASON_KEY not in running
                              and now >= self.reason_fail_until
                              and now - self.last_reason_at >= self.reason_min_interval)
                if can_reason:
                    trig = reason_trigger(
                        fact_count=len(self.board.all()),
                        hint_count=0,
                        open_intent_count=self.open_intent_count(),
                        running_count=len(running),
                        checkpoint=self.checkpoint,
                    )
                    if trig is not None:
                        self.last_reason_at = now
                        running[REASON_KEY] = pool.submit(self._run_reason)
                        report.reason_triggered += 1

                # 4) 填空槽
                free = self.workers - explore_running
                if free > 0:
                    pending = self.pending_tasks()
                    # ★ scout 必须占一个槽：P3 会被规划者的任务一直饿死（r4 实测 27 分钟只跑了 1 批）。
                    #   有空槽时先派 scout，再填利用任务；不改变它的 P3 优先级，只改派发顺序。
                    if self.scout:
                        scout_running = any((x.title or "").startswith(SCOUT_PREFIX)
                                            and x.status == "running" for x in self.store.all())
                        scout_pending = [x for x in pending
                                         if (x.title or "").startswith(SCOUT_PREFIX)]
                        if scout_pending and not scout_running:
                            pending = [scout_pending[0]] + [x for x in pending if x is not scout_pending[0]]
                    for task in pending[:free]:
                        with self._lock:
                            self.store.update(task)
                        running[task.id] = pool.submit(self._run_task, task)
                        report.explore_dispatched += 1

                # 5) 全都空了 + 规划者也没打算再干 → 收工
                if not running and not self.pending_tasks():
                    trig = reason_trigger(
                        fact_count=len(self.board.all()), hint_count=0,
                        open_intent_count=0, running_count=0, checkpoint=self.checkpoint)
                    if trig is None:
                        if self.planner_done:
                            report.finished = True
                            report.reason = "规划者判定目标已达成"
                        else:
                            report.reason = "没有任务在跑，触发条件也不再响"
                        break

                # 心跳：每 10 秒一行，专治"flag 已经进了黑板但没停"这类问题
                if int(time.time() - self._started_at) % 10 == 0:
                    print("[tick] 已跑 %.0fs 事实=%d 待跑=%d 在跑=%d 达成=%s"
                          % (time.time() - self._started_at, len(self.board.all()),
                             len(self.pending_tasks()), len(running), self.goal_achieved()),
                          flush=True)

                time.sleep(1)
        finally:
            self.stop_event.set()
            pool.shutdown(wait=False, cancel_futures=True)
        report.scout_dispatched = self._scout_dispatched
        return report

    # -- 入口 ---------------------------------------------------------------
    def run(self, goal: str) -> Report:
        self.goal = goal
        self._started_at = time.time()
        # ★ 起跑就先写一份 run.json（没有 ended_at）—— 否则续跑时前端读到上一轮的
        #   run.json（带 ended_at）会以为项目已经结束，而进程其实正在跑。
        try:
            _rp = Path(self.workdir) / "run.json"
            _rp.parent.mkdir(parents=True, exist_ok=True)
            _rp.write_text(json.dumps({"started_at": self._started_at, "mode": self.mode,
                                       "status": "running"}, ensure_ascii=False, indent=2),
                           encoding="utf-8")
        except Exception:
            pass
        # ★ 续跑：先把指定方向以 P1 塞进队列，让它第一个被派出去
        for title, detail in self.seed_tasks:
            if title:
                self.store.add(title, detail or title, [], priority=1)
        # ★ 起跑兜底（Cairn 的 bootstrap）：规划者第一次响应要 20~60 秒，
        #   而这段时间本来就可以先做一轮侦察。它同时兜住了"规划者一个任务都派不出"。
        report = Report()
        if self.scout:
            self._ensure_scout(first=True)
        elif self.bootstrap_title and not self.store.all():
            self.store.add(self.bootstrap_title,
                           self.bootstrap_detail or self.bootstrap_title, [], priority=1)
            self._bootstrap_dispatched = True
        try:
            if self.mode == "round":
                report = self._run_rounds(report)
            else:
                report = self._run_tick(report)
        finally:
            # 诊断信息一律透出到 report，_finalize 会把它们写进 run.json
            report.planner_error = self.planner_error
            report.merged_duplicates = self.merged_duplicates
            report.chain_cancelled = self.chain_cancelled
            report.bootstrap_dispatched = 1 if self._bootstrap_dispatched else 0
            report.experience_injected = self.experience_injected
            self._finalize(report)
        return report

    def _finalize(self, report: Report) -> None:
        """收尾：把还在跑的任务标成失败、写一份 run.json。

        ★ 为什么一定要写 run.json：前端判断"项目是否已停止"靠的是 status，
          我们原来永远写 active —— 于是跑完以后"项目总用时"还在涨（实测 8 分钟）。
          有了 ended 时间，前端就能定格在"止于最后活动"。
        """
        ended = time.time()
        try:
            for t in self.store.all():
                if t.status == "pending" and not t.started_at:
                    # 连跑都没跑上 —— 标 cancelled，不要标 failed（否则统计全污染）
                    t.status = "cancelled"
                    t.result = "排队中未起跑（预算结束）"
                    t.ended_at = t.ended_at or ended
                    self.store.update(t)
                    continue
                if t.status in ("pending", "running"):
                    t.status = "failed"
                    t.result = t.result or "进程退出时仍未收尾"
                    t.ended_at = t.ended_at or ended
                    self.store.update(t)
        except Exception:
            pass
        try:
            path = Path(self.workdir) / "run.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({
                "started_at": self._started_at,
                "ended_at": ended,
                "elapsed_s": round(ended - (self._started_at or ended), 1),
                "finished": bool(getattr(report, "finished", False)),
                "reason": getattr(report, "reason", ""),
                "mode": self.mode,
                "explore_dispatched": getattr(report, "explore_dispatched", 0),
                "reason_triggered": getattr(report, "reason_triggered", 0),
                # ★ 2026-11-23：这三项原来完全不可见 —— 规划者挂了、方向被合并/结案，
                #   事后只能靠 run.json 里的一句"预算用尽"去猜。现在都落盘。
                "planner_error": getattr(report, "planner_error", "") or self.planner_error,
                "planner_errors": self.planner_errors[-5:],
                "bootstrap_dispatched": getattr(report, "bootstrap_dispatched", 0),
                "merged_duplicates": getattr(report, "merged_duplicates", 0),
                "chain_cancelled": getattr(report, "chain_cancelled", 0),
                "targets_found": sorted(self.targets_found()),
                "facts": len(self.board.all()),
                "tasks": len(self.store.all()),
                "policy": bool(self.policy is not None),
                "experience_injected": getattr(report, "experience_injected", 0),
                "scout_dispatched": getattr(report, "scout_dispatched", 0),
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
