# Fenliu Jetty 运行对比（12f → 13b）

本文记录从 plan_recon 补丁版到有界 Intent + 结构化 Disposition + 词表资源 + hypothesis-intent 绑定版的实验变化。

## 统一条件

- 目标：Jetty；
- 预算：10 分钟（12f、12y、12z、13b）；
- 无 preflight；
- 三个对等 worker；
- 数据来源：`result.json`、`tasks.jsonl`、`board.jsonl`、`hypotheses.jsonl`、`dispositions.jsonl`、`core_events.jsonl`。
- 12f、13a 是中途停止的 run，结果文件不完整，只用于方向性参考。
- 各 run 不是严格随机对照：目标状态、网络状态、开始时间、VM 负载不同；下表用于迭代观察，不作统计显著性结论。

## 关键改动时间线

| run | 主要改动 |
|---|---|
| 12f | plan_recon + 每条事实分析任务 + 通用续接的旧版接入 |
| 12y | 引入 intent→core Task 物化、每 intent 2 个业务行动、强制 review、report_disposition、release 语义分离 |
| 12z | 加入 workspace rockyou 词表资源、environment_inventory、模型可见资源路径 |
| 13a | 加入 intent→hypothesis 绑定校验（但当时仍可用 unbound 绕过） |
| 13b | 关闭 unbound 绕过；有 proposed_hypotheses 时，proposed_intents 必须绑定 hypothesis id |

## 指标对比

| 指标 | 12f（旧补丁版） | 12y（Intent+Disposition） | 12z（+词表资源） | 13b（+绑定强制） |
|---|---:|---:|---:|---:|
| 结果 | missing（中途停止） | 600s / 超时 | 600s / 超时 | 600s / 超时 |
| 是否拿到目标 flag | — | 否 | 否 | 否 |
| intent 总数 | 6 | 17 | 15 | 17 |
| done / failed / running | 6 / 0 / 0 | 9 / 8 / 0 | 12 / 3 / 0 | 12 / 5 / 0 |
| 有 disposition 的任务 | 0 | 9 | 12 | 12 |
| failed 且无 disposition | 0 | 8 | 3 | 5 |
| 唯一 facts | 3 | 11 | 14 | 14 |
| 唯一 hypotheses（按 id） | 2 | 19 | 18 | 16 |
| 有 tasks 的 hypothesis 数 | 0 | 4 | 2 | 7 |
| hypothesis→task 链接总数 | 0 | 9 | 7 | 15 |
| 唯一 dispositions 记录 | 0 | 9 | 12 | 12 |
| disposition 类型分布 | — | propose 3, reject 2, inconclusive 4 | propose 5, reject 2, strengthen 2, inconclusive 2, confirm 1 | propose 1, strengthen 2, inconclusive 8, confirm 1 |
| 模型调用次数 | — | 99 | 149 | 103 |
| 输入 token | — | 726,843 | 1,335,396 | 796,962 |
| 输出 token | — | 84,704 | 91,108 | 104,656 |
| action 事件数 | 20 | 77 | 122 | 76 |
| 业务行动数 | 15 | 23 | 28 | 18 |
| 非法工具调用 | 1 | 0 | 0 | 0 |

说明：

- `hypotheses.jsonl` 的行数包含重复写入/状态更新；上表“唯一 hypotheses”按 hypothesis id 折叠。13b 的原始行数为 43，唯一 id 为 16，不能把 43 当作 43 条独立猜想。
- “failed 且无 disposition”只统计要求 disposition 且 release 时未提交的任务。

## 观察

1. **12f → 12y/13b**：disposition 机制把“任务完成”和“推理完成”分开了，零 disposition 的失败任务明确可见；但 12y 的 8 个 failed 任务暴露了收尾/投递问题。
2. **12y → 13b**：13b 有 12 个 done、14 条 facts、12 条 dispositions，hypothesis→task 链接从 4/9 提高到 7/15；绑定校验生效，验证意图不再漂浮在事实后面。
3. **12z 词表资源**：facts/dispositions 更高，但调用数 149、输入 token 1.34M，高于 12y/13b；当前不能判断是词表带来的收益还是任务分叉/运行波动。
4. **13b 仍有问题**：
   - 5 个 failed 任务没有 disposition；
   - hypothesis 语义重复仍存在，例如 h001/h003、h002/h004；
   - 没有拿到目标 flag；
   - 许多任务为 inconclusive，说明缺少更有效的收敛或资源利用。
5. **13a** 是中途停止的版本（5 intents，2 done，3 running），未形成最终结果，不纳入主表。

## 结论

当前阶段已经从“A 规划、B/C 执行、靠分析任务续命”推进到“三个 worker 通过对等 intent + disposition 推进，并建立 hypothesis→intent 语义边”。下一步优先处理：

1. hypothesis 语义去重/合并；
2. failed 任务的 disposition/attempt 恢复；
3. 在相同条件下做更长的对照 run（例如 20 分钟）验证词表是否真实减少 inconclusive；
4. 仍不建议立即新增专用工具。
