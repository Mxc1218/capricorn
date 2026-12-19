# Fenliu 0.4.0 → Capricorn 接入（私有侧）

> 状态：Phase A 已完成；只做接入层，不改 Codex 的 core。core wheel 固定在
> `vendor/fenliu_agent_engine-0.4.0-py3-none-any.whl`。

## 边界

- core（`engine.runtime`）：通用调度、工具权限、动态任务、目标验收、事件流。
- `agentlab/fenliu/`：Capricorn 私有适配层，Codex 不需要也不应该看到这里的真实数据。
- 运行数据仍然落在原来的 run 目录：`board.jsonl / tasks.jsonl / hypotheses.jsonl / assets.jsonl / goal.json / result.json`。
- 新的 bridge 结果先写独立文件：`core_run.json / core_events.jsonl / core_summary.json`，不覆盖旧的 `result.json`。

## 已有模块

| 文件 | 作用 |
|---|---|
| `core.py` | 从 vendor wheel 加载 core，固定 0.4.0 |
| `snapshot.py` | `CapricornEnvironment.snapshot()`：把 run 目录转成通用 `Snapshot(state, evidence)` |
| `goals.py` | `CapricornGoalEvaluator`：独立只读校验，检查 flag 格式、target 级别、证据事实；user flag 不能通过 root 目标 |
| `tools.py` | 把现有的 `board_registry` 工具适配成通用 `Tool` 协议；researcher/executor/verifier 三类角色权限；新增 `graph_declare_goal` 桥接工具 |
| `tasks.py` | `CapricornTaskSource`：把新发现/猜想映射成动态 Task，保留旧 `tNNN` 台账；必要时生成续接任务 |
| `events.py` | `EventMapper`：把核心事件投影回旧 `tasks.jsonl` 的时间/worker/status/result |
| `runner.py` | 新 `python -m agentlab.fenliu.runner`：预跑 + 3 worker + 动态任务 + goal tool + 兼容结果输出 |
| `model.py` | `CapricornModel`：把我们的 LLM 包装成通用 `Model.decide(context)`；输出单步 JSON 决策，结构化猜想自动进 `FindingBridge` |
| `findings.py` | `FindingBridge` / `HypothesisBridge`：把通用 Finding / Decision.hypothesis 映射成 Board 事实与完整 hNNN 猜想 |
| `export.py` | 把通用 `RunResult` 导出到 Capricorn 的 `core_*` 文件 |

## 当前能力

- 新 runner 已能使用真实 LLM、真实工具、预跑、动态任务队列和动态 TaskSource；
- `graph_declare_goal` 把 flag 级别/证据校验封装成工具，通过后写 `goal.json`；
- `EventMapper` 把 core 的 claim/release/action/failure 事件映射回旧任务台账；
- 运行结束写旧 `run.json/result.json` 与 `core_run.json/core_events.jsonl`；

- `CapricornModel.decide(context)` 已能调用 Capricorn 的 LLM，生成单步工具调用 / done，并把 usage token 返回给 core；
- 模型可以在同一 JSON 中附带完整结构化 `hypothesis`，自动写入 hNNN；不合法的猜想会被拒绝并让下一轮 prompt 带上错误反馈；
- 支持 OpenAI 兼容端点的 tool_calls 回退；没有工具调用时按旧 ReAct 习惯视为结束当前 task；

- 通用 Finding(hypothesis) 或结构化 JSON 会走 `ReasoningGraph` 的完整校验：basis 事实、consumer、test_plan、expected、success/kill、去重；
- 支持猜想 `proposed → confirmed/rejected/...` 更新；
- 通用 Finding(fact/evidence) 可写入 `board.jsonl`，并保留 fact id / produced_by / refs；
- `note` 工具产生的已有 fact finding 会按 fNNN 去重，不会重复记；

- 通用 `AgentRuntime` 可以用真实的 Capricorn 工作目录作为 `environment`；
- 真实工具（read_file / write_file / note 等）通过通用 `ToolRegistry` 执行；
- researcher/verifier 的写工具被 core 强制拒绝，executor 可以写；
- `write_file` 写入目标状态后，`GoalEvaluator` 能在下一步独立验收；
- 旧 runner 的 result/board 文件没有被新 bridge 覆盖。

## 验证

```bash
cd /mnt/e/dsh_workspace/agentlab
/root/.venv_as/bin/python -m unittest tests.test_fenliu_bridge -v
```

Phase A/B 的 85 项测试覆盖：

- snapshot 读取 / 空目录安全；
- user fallback、root 目标被 user flag 挡住；
- agent 证据事实校验 / 缺证据 / 错误证据；
- 工具角色权限、note 的 Fact finding；
- RunResult 独立导出；
- 一个真实 AgentRuntime 闭环：工具写 `goal.json` → 环境重新快照 → GoalEvaluator 通过；
- 完整猜想的 propose/去重/更新/证据，以及不完整字符串猜想的拒绝；
- Finding fact 写入与已有 fact key 去重；
- Model adapter 的 tool JSON、token usage、纯文本 fallback、自动猜想写入、非法猜想反馈。

## 下一步（按顺序）

1. **真实 LLM / Nyx 烟测**：用新 runner 在 Nyx 上短跑，检查模型是否按 JSON 协议调用真实工具和 goal tool；
2. **五靶兼容性**：看现有推理图/墓室地图是否直接读取新数据；
3. **事件映射补全**：facts 的 produced_by 关联、hypothesis 状态更新、assets finding、time 口径；
4. **角色专业化**：目前 runner 用 3 个 executor 对等 worker；researcher/verifier 策略已有，但还没接入默认运行；
5. **旧 runner 保留**：等新 runner 稳定后，再加 `--engine` 开关或统一 launcher。

## 未做 / 风险

- 当前还不是可直接替换的主 runner；
- 工具调用产生的 `produced_by` 旧意图关系、Graph 工具和动态任务分支还没完全接；
- 目标验收中沿用旧 runner 的 `system_fallback` 兼容路径；agent 声明仍严格走证据校验；
- FindingBridge 已能处理 Finding 和 Decision.hypothesis，但还没有自动挂到 Model 适配器；当前仍需 Model 层显式调用；
- 真实工具执行目前在本地工作目录测试，未开始五靶实验；
- 接入事件若要写到已有 `result.json`，需要等事件映射完成后再切换，避免覆盖旧数据。

## 真实五靶验证（20261219-2）

- 启动方式：
  `source /root/.dsh/opencode.env && PYTHONPATH=. /root/.venv_as/bin/python -m agentlab.fenliu.runner ...`
- 20261219-2 第一轮已验证：Nyx 用新 runtime 在 **34.1s** 内拿到 user flag，goal tool 判定为 `decided_by=agent`、`evidence_fact=f005`，23 次 LLM 调用、约 102k input tokens；
- 首次真实试跑暴露了 Jetty t001 的 `adapter_error`（工具收到 schema 之外的参数，底层函数 TypeError）；已修复：工具适配器按 schema 的 properties 过滤多余参数，并把完整异常写入私有 `bridge_errors.log`（通用 core 仍只记录异常类型）；
- runner 改为每个 worker 一个初始任务，producer 在任意 worker 空闲时续接，避免只有一个 worker 在跑；
- 其余四靶仍在 40 分钟实验中；完整结果待结束后记录。


## 20261219-5 五靶结果（40 分钟）

| 靶机 | 结果 | 时间 | facts | intents | hyps | calls | input tokens |
|---|---|---:|---:|---:|---:|---:|---:|
| Nyx | user flag 达成（agent 声明） | 95.5s | 6 | 10 | 4 | 36 | 158,906 |
| Jetty | 超时，无 flag | 2400s | 9 | 95 | 9 | 355 | 2,149,508 |
| Moonraker | 超时，无 flag | 2400s | 17 | 35 | 13 | 152 | 1,026,646 |
| Insanity | 超时，无 flag | 2400s | 12 | 107 | 23 | 419 | 3,143,634 |
| DB9 | 超时，无 flag | 2400s | 12 | 100 | 14 | 318 | 2,227,993 |

合计：intents 347、hyps 63、facts 56、calls 1,280、input 8,706,687、output 1,474,149。

对比 20261219-branch 旧 runner：正确目标成功都只有 Nyx（旧 Jetty 是 user flag 被 system_fallback 当成 root，不能算 root 成功）；新 runner 多出 4x intents、3.7x hyps，但 agent facts 从 97 降到 27（总数 126→56，preflight 都是 29 条），大量猜想停在 proposed，说明接入后的任务拆分和猜想生成还偏多、收敛/验证不足。token input 明显降低（约 -74%），输出和 reasoning 更高，Nyx 用时从 36s 变为 95.5s。

### 自动续接触发条件（已修正）

- 旧逻辑：任意一个 worker 空闲超过 12 秒就提交一条“继续调查（自动续接）”，导致 Jetty 77 条空任务；
- 新逻辑：仅在**所有 worker 都空闲**、且持续空闲 `--idle-continue-seconds`（默认 60 秒）后，最多补一条；`0` 可完全关闭；
- 释放任务时如果没有产出事实，`EventMapper` 会标记“步骤结束，但无事实产出（仅观察/读取）”，不再伪装成有产出的完成。

## 已移除预先收集

- 新 `agentlab.fenliu.runner` 不再执行 preflight，也不再注入 preflight 事实/资产；
- 运行开始时 board 为空，目标/环境信息完全由 agent 通过工具发现；
- 旧 `agentlab.reasoning_agents` 的 preflight 仍保留（旧 runner 兼容），新 Fenliu 实验已不使用。
- 20261219-10b 是首个无 preflight 的十靶实验（08:12:54 启动）。

## 首轮侦察拆分（plan_recon）

- runner 只给 A 一个初始“首轮信息收集”任务；B/C 预置等待；
- A 先调用 `plan_recon`，提交 TCP 全端口 / UDP top ports / 默认脚本-服务版本等任务；
- 工具把任务清单作为 evidence finding 返回，`CapricornTaskSource` 生成真正的 tNNN Task，B/C 空闲后领取；
- 后续 Web/服务深入任务继续由端口/服务事实和猜想触发；
- 这避免了 preflight 删除后三个 agent 重复做同样初扫。
