
# 摩羯 · Capricorn

一个从零写的 agent 内核，和一个能回答「这次改动有没有用」的评测台。

做这东西的原点很朴素：市面上讲 agent 的文章都在讲架构，很少有人讲**它花了多少钱、卡在哪一步、改了一行到底有没有变好**。这个仓库只解决这件事。

## 目录

```
agentlab/
  llm.py         模型客户端（OpenAI 兼容，标准库，重试 + usage 采集）
  tools.py       工具注册表（schema + 实现 + 风险等级；路径钉在工作目录内）
  policy.py      授权闸门（四维独立判定 + 审计日志；默认拒绝）
  loop.py        ReAct 内核（含墙钟预算、超时收尾）
  trace.py       结构化 trace（JSONL，一行一个事件）
  board.py       黑板（只追加的事实清单）
  tasks.py       任务（可折叠的 JSONL 台账）
  planner.py     规划者（JSON 契约 + 宽容解析）
  trigger.py     触发器（事实增长 / 归零 / 静止重规划）
  orchestrator.py 调度（tick / round；方向分档、兜底方向、去重）
  goal.py        目标定义（flag / user.txt / 自定义模式）
  verify.py      代码验证者（确定性检查，标签喂规则表）
  review.py      优先级规则引擎（policy/rules.yaml）
  retro.py       操作级复盘（耗时、产出、规则建议）
  writeup.py     每轮生成 WRITEUP.md
  live.py        运行中状态广播（调试台用）
  promptlog.py   提示词快照（调提示词时唯一能信的东西）
  prompts.py     看快照的命令行
  experience.py  经验库（成功 run 提卡、同类任务检索注入）

eval/            评测台（题目 / 答案 / runner / 报告；答案不进 git）
bench/           跑分（run_one / batch；每题目录一份 board/traces/live）
viz/             调试台（只读；legacy 是 Cairn 前端的 AGPL 适配版）
policy/          优先级规则表（rules.yaml）
tests/           51 项行为用例（假模型，不花 token）
```

## 命令

跑一道题（单 agent）：

```bash
export DEEPSEEK_API_KEY=...
python -m agentlab "统计当前目录下有多少个 .py 文件"
```

跑编排（规划者 + N 执行者）：

```bash
python -m agentlab.run_orch --goal-file goal.txt --minutes 10 \
  --workers 2 --mode tick \
  --done-when flag.txt --total-minutes 10 \
  --policy-file policy.json          # 授权文件；不给就找 <workdir>/policy.json
```

跑评测台：

```bash
python -m eval.run --runner stub      # 自检：验证台子本身
python -m eval.run --runner agentlab --limit 2
python -m viz.server --port 8770      # 主前端：/ 旧版 Cairn 攻击树；/console 是实验调试台

# 经验库
python -m agentlab.experience list
python -m agentlab.experience search "download.php 路径穿越"
python -m agentlab.experience extract --run bench/runs/a-05
```

跑分（需要 BENCHMARK_TOKEN 与靶场）：

```bash
python -m bench.run_one --list
python -m bench.run_one --code e1-01 --minutes 10 --engine wsl
```

## 设计上的几个决定

**trace 从第一天就有。** 每次运行落一份 JSONL，每一步带 token 用量。没有这个，后面所有优化都是猜。

**工具带 `risk` 字段，授权层读它。** 动作的风险等级必须是动作自己带的属性，不能事后从日志里猜。
`policy.py` 四个维度独立判定（优先级 / 成本 / 风险 / 授权），任何一维拦下就是拦下。

**评测只看落地物。** 判分读工作目录里的 `flag.txt` 和黑板上的 `kind=flag` 事实，不解析 stdout。

**完成必须有证据。** 规划者说"完成"不算，黑板上有 flag 或产物文件有内容才算。

更长的"为什么"在 `DESIGN.md`（第 22~32 条是 2026-11-23 按 Cairn 的方式补的），
"想过但没做"在 `docs/PENDING.md`，"现在到哪了"在 `STATE.md`。

## 已知不足

- 没有上下文压缩（长任务 token 线性涨；但实测缓存命中 97%，先省调用次数更划算）
- 没有流式输出
- 授权只检查 `run_shell` 命令行里的地址；写进脚本的地址绕得过（真正的兜底是网络隔离）
- Windows 下的 shell 输出编码靠猜（先 utf-8 再 gbk）
- 方向分档（probe_seconds）默认关，还没做 A/B
- 题目只有几道，指标没有统计意义

## 安全

- 只在**有明确授权**的环境里使用。
- 密钥只进环境变量，不进仓库；`eval/answers/`、`bench/runs/`、`flag.txt`、
  nmap 结果等运行产物都在 `.gitignore` 里。
- 历史提交里曾经包含真实靶机地址与 flag —— 见 `STATE.md` 的"还欠两件人工操作"。
- 报告安全问题的渠道见 `SECURITY.md`（分支 `docs/security-md`）。

## 评测台

固定套件 + 重复 + 统一指标，见 eval/OBJECTIVE.md。

    python -m bench.evalbench run --suite eval/suites/lab_v1.json --tag baseline --repeats 1
    python -m bench.evalbench metrics --workdir bench/runs_htb/10_10_10_8-root-r6
    python -m bench.evalbench compare --suite lab_v1 --a baseline --b candidate

suite 里每题可配 target / minutes / workers / task_seconds / scout / experience / flag_path。
