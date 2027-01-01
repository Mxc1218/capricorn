# 单 Agent 内核 v0.1 规格

## 目标

先证明：一个 Agent 在单目标上可以稳定、可解释、可复盘地运行 20 分钟。

第一版不以拿 flag 为验收目标，验收目标是**运行稳定**。

## 明确不做

- 多 Agent
- Hypothesis / 猜想分支
- Attempt 独立对象
- 资产图上传
- 上下文词典 / Skill 系统
- 训练数据导出
- 旧的兼容数据

## 只有四类东西

```
Run     一次运行
Task    一个具体目标（当前只运行一个 Task）
Fact    模型总结的可复核结果
Evidence 工具原始输出日志
```

### Run

记录：

```json
{
  "target": "10.10.10.14",
  "goal": "root flag",
  "status": "running|finished|timeout|error",
  "started_at": 0,
  "deadline": 0,
  "task": null,
  "facts": []
}
```

### Task

一次只存在一个 Task。

```json
{
  "id": "t001",
  "objective": "识别目标开放端口与 Web 入口",
  "method": "nmap + curl",
  "status": "running|done|failed",
  "actions": 0,
  "fact_ids": [],
  "created": 0,
  "closed": 0
}
```

没有独立 Attempt。一个 Task 就是一次执行；需要重试时由 report 生成新的 Task。

### Fact

```json
{
  "id": "f001",
  "task_id": "t001",
  "kind": "service",
  "summary": "80/tcp Apache 2.4.38 / WordPress 5.6",
  "content": "完整但精炼的结论",
  "evidence": "evidence/e001.log",
  "ts": 0
}
```

规则：

- Fact 是模型写的结论，不是原始输出；
- 原始输出只进 evidence；
- 每条 Fact 必须能指向 evidence，或明确写无证据的原因；
- 负结果也要写 Fact；
- 禁止把 JSON / DSML / 整段脚本写进 Fact。

## Agent 循环

```
1. 读取当前 Task
2. 把目标、Task、Fact 摘要交给模型
3. 模型返回一个动作
4. 执行动作
5. 如果动作数达到 4，或模型 report，进入收尾
6. report 关闭当前 Task，并可选创建下一个 Task
7. 没有下一个 Task，或 20 分钟到，结束
```

## 模型协议

每轮只返回一个 JSON 动作，不依赖复杂的原生 tool_calls。

```json
{"tool":"shell","command":"nmap -Pn -p 80 10.10.10.14"}
```

```json
{"tool":"note","kind":"service","summary":"80/tcp WordPress",
 "content":"...","evidence":"evidence/e001.log"}
```

```json
{"tool":"read_fact","id":"f001"}
```

```json
{"tool":"report","outcome":"done",
 "reason":"...",
 "next_task":{"objective":"...","method":"..."}}
```

## 动作与预算

- 只有 `shell` 计为业务动作；
- `note` / `read_fact` / `report` 不计业务动作；
- 一个 Task 最多 4 个业务动作；
- 一轮 run 最多 20 个 Task；
- 整个 run 最多 20 分钟。

## 收尾规则

- 执行过 `shell` 的 Task，report 前必须至少有 1 条本条 Task 产出的 Fact；
- 没有新发现也要写负结果 Fact；
- report 必须包含：
  - `outcome`: done / failed；
  - `reason`；
  - 可选 `next_task`；
- 如果 report 校验失败，把错误返回模型，让它继续修正，不结束整个 run；
- 连续 2 次协议错误，当前 Task 标记 failed，写入 result，run 结束。

## 运行目录

```text
run/
  state.json          # 唯一状态来源
  events.jsonl        # 调试轨迹，非状态来源
  evidence/
    e001.log
  result.json
  experiment_report.md
```

## 沙箱

- 每个 run 独立目录；
- shell 只能操作当前 run 目录；
- 不能读取其他 run 的目录；
- 原始输出写到当前 run 的 evidence。

## 稳定性的验收标准

连续 3 次单 Agent、20 分钟、同一目标运行，要求：

- 没有未捕获异常导致进程直接退出；
- timeout 能正常落盘并结束；
- 每个 done 的 Task 至少有 1 条 Fact；
- 没有 DSML / 工具 JSON 被写成 Fact；
- 没有非法参数导致整轮 run 直接失败；
- 状态文件与事件轨迹一致；
- 每次运行都有 result.json 和 experiment_report.md。

## 第一版交付物

- `agentlab/solo/` 包；
- 一个可运行命令；
- 上述状态和报告文件；
- 至少 1 个真实目标 20 分钟 smoke run。

## 后续再加

- 资产图
- 更复杂的 Task 调度
- 多 Agent
- Hypothesis
- 人类图上传与训练
