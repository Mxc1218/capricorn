
# 当前状态（交接用）

> 换会话、换人、或者三个月后回来看，先读这一页。
> **规矩：边做边改，不要等到收工才写。**
> 最后更新：2026-11-23

## 目标

一句话：**造一把能回答「这次改动有没有用」的尺子**，顺带把 agent 的 token 花在哪、卡在哪看清楚。

## 现在在哪

```
仓库    https://github.com/Mxc1218/capricorn
分支    feat/priority-rules（领先 main 5 个提交，未合并）
规模    agentlab 25 个模块 + eval + viz + bench；用例 51 项
```

## 这轮（2026-11-23）做了什么

起因是复盘 11-20/11-21 的三批跑分，发现"没解出来"里有很大一部分是**代码问题**，不是模型问题。

| 块 | 内容 | 证据 |
|---|---|---|
| 授权层 | 从 pycache 恢复 `policy.py`，补 `Registry.all()`，接进 orchestrator / run_orch / run_one | 冒烟：越权地址被拒、未知工具被拒、审计落盘 |
| 规划者失败 | 失败留痕 + 连续失败收工 + 解析失败按失败处理 | 假模型抛 401：3 次后收工（旧版 25 秒 25 次） |
| 提示词自检 | 花括号漏转义在 import 时炸 | 修前 `KeyError '"achieved"'` / 修后正常 |
| bootstrap | 起跑兜底侦察方向 | 规划者全程失败时仍有 1 条任务在跑 |
| 超时收尾 | 到点后只允许 note/finish，抢救结论 | 冒烟：超时任务以"已收尾"结束，不再 0 事实 |
| 并发 | trace 唯一命名、命令脚本 mkstemp、WSL 侧 timeout | 旧数据每组都有 `run_start=2` 的 trace |
| 度量口径 | retro 逐操作归属、stale 跟 shell 超时、成本进 writeup | a-05 旧口径 97% 有产出 → 不合理 |
| 仓库卫生 | 密钥出脚本、敏感文件脱敏/摘除、legacy 加 NOTICE+AGPL | `git status` 里 D 掉 13 个敏感文件 |

## 2026-12-08 进展（10 题跑分 + 经验库）

| 块 | 内容 | 证据 |
|---|---|---|
| 跑分 | TSecBench 10 题（e1-01..06、e2-01..03、a-05）**10/10** | bench/runs/_batch-20261208/summary.md |
| 修复 | e1-03 的 flag 写成 loot 没提交；e2-02 误提交 nflag{...}；flag.txt 空记录 | bench/runs/_batch-20261208/NOTES.md |
| 经验库 v2 | 案例/规则分开；10 张卡只有 1 条候选规则，全部 unverified、默认不注入 | agentlab/experience.py、bench/experience_validate.py |
| 常驻侦察 | scout 任务链：每批扩面、写事实、自动续批；6 分钟 3 批/22 事实，首次自己发现 /news | run_orch --scout、htb_run（默认开） |
| 作业契约 | 搬入 Lucy 的 reason/explore 纪律；看到身份立刻 note；规划者据此提 Otis 的 SSH 枚举 | agentlab/contracts/、loop.SYSTEM |
| 已知 bug | policy 把 flag.txt/board.jsonl 当主机名（a-05 拒 24 次、e1-01 16 次） | 待修 |

下一步：修 policy 误判 → 跑 b 系列看天花板 → a-05 做经验库 on/off 三组对照。

## 还欠两件**人工**操作（我做不了/不该替你决定）

1. **轮换密钥**：`DEEPSEEK_API_KEY` 和两个 `BENCHMARK_TOKEN` 曾经明文写在
   `bench/batch.py` / `bench/batch_e.py` 里。现在脚本改成只读环境变量，
   但**已经泄露的值必须轮换**，改代码不等于改历史。
2. **重写 git 历史**：`flag.txt` 从 488a772 就在提交里，真实靶机 IP / nmap 结果 /
   抓到的 cookie 在更早的提交里。我只做了 `git rm --cached` + ignore，
   仓库的历史仍然带着它们。要公开就必须 `git filter-repo` 或重建仓库。

## 已验证的事实

| 事实 | 证据 |
|---|---|
| 内核能跑真任务 | 5 步跑完一次文件统计；缓存命中 83% |
| 判分链路可用 | stub runner 2/2 |
| 路径隔离生效 | `../escape.txt` 被拦 |
| 可交互任务比纯推理任务省 8 倍输出 | DVWA 10k completion vs babyprng 87k |
| 打穿 DVWA 但拿不到"位置未知的 flag" | `eval/results/run-20261119-215240` |
| 授权闸门确实会拒 | `curl 未授权 IP` → `[策略拒绝 REJECT]` |
| 规划者失败会收工 | 假模型 401：3 次后 `run.json.planner_error` 有值 |
| 超时能收尾 | 冒烟里 `(sleep 3s, deadline 2s)` 的任务以"已收尾"结束 |

## 未验证的假设

- 「pi 适合当内核」—— 没实测
- 「上下文压缩省 30 倍」—— 理论值；实测 a-05 缓存命中 97%、最大上下文 51k，
  说明该压的是"调用次数"，不是单次上下文
- 「编排比单 agent 强」—— 代码有了，**还没在同一道题上对比过**
- 「probe 分档划算」—— 默认关着，需要一轮 A/B
- 「授权白名单够用」—— 命令写进脚本再执行就绕过了，真正的兜底是网络隔离

## 跑分现状（2026-11-23，修之前的数据）

| 题 | 耗时 | 结果 | 备注 |
|---|---|---|---|
| e1-01 | 186s | ✅ | 黑板 flag 通道 |
| e1-02 | 20s | ✅ | |
| e1-03 | 327s | ✅ | |
| e1-04 | 240s | ✅ | |
| e1-05 | 596s | ❌ | 3 任务 / 8 事实 |
| e1-06 | 596s | ❌ | **0 任务 0 事实**（提示词花括号 bug） |
| a-05 | — | ❌ | 30 任务 / 481 次 shell / 9M token |
| htb | 596s | ❌ | 4 任务全部 240s 超时 |

## 下一步

1. 用修好的版本重跑 e 系列（旧数据里 e1-06/e2-01/e2-02 是 0 任务，不能当基线）
2. `--probe-seconds 120` 跑一轮 A/B，看"短片多方向"是否比"长片少方向"强
3. 恢复 pytest 环境，把 51 项用例跑起来（当前解释器里没装 pytest）
4. 用 a-05 的数据做"少发命令"实验：481 次 shell 里有多少是 CAT/SED/GREP 当文件系统用
5. 上下文压缩第一版（先有 2 的前后对比再动手）

## 踩过的坑

- **文件工具路径基准**：相对路径按进程 cwd 解析，和 run_shell 的 cd 不一致 → 已修
- **没有墙钟预算**：agent 跑 factorint 卡死 20 分钟 → 已加 deadline_s
- **reasoning 被丢弃**：DeepSeek 的思考在 `message.reasoning_content` → 已修
- **题面是容器格式**：`/data/`、`/logs/agent/flag.txt` 本地都不存在 → 用题前必须先本地化
- **TaskStore 默认路径**：原来落当前目录 → 改落 workdir
- **演示/真实数据路径不一致**：结果 json 要放在 `results/<run>/<task>.json`
- **提示词里的花括号**：加 goal 示例没转义 → 每次规划 KeyError，表现成"模型不干活" → 已加 import 时自检
- **goal 不在 KINDS 里**：规划者写完成标志必抛 ValueError，被当成"规划者失败" → 已补
- **trace 同秒撞名**：两个 worker 写进一个文件 → 文件名带 task_id
- **.agent_cmd.sh 竞态**：两个执行者抢同一个脚本 → mkstemp
- **read_file 静默截断**：模型拿半截源码下结论 → 截断留标记
- **stale 阈值 < shell 超时**：跑一条 gobuster 就"失联" → 阈值跟超时联动
- **policy 从未跑起来**：guarded_registry 遍历 Registry 时 AttributeError → 补 all()
- **宽 except 会吃掉 NameError**：`collect_flags` 里 `json.loads` 抛 NameError 被吞（DESIGN 第 21 条）

## 别碰的地方

- `eval/answers/` —— 任何情况下都不许放进题目工作目录
- 任何含 Key 的文件 —— 密钥只进环境变量和本地文件，不进对话、不进仓库
- `viz/legacy/` —— AGPL 拷贝件；要改先看 `viz/legacy/NOTICE.md`
