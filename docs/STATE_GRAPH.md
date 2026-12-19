# Typed Graph + FeatureCard 设计留档

日期：2026-12-13
状态：v0.2-dev 基础设施，已实现核心库/演示/测试；尚未接入 Planner 主循环

## 1. 背景：为什么不再用 Flat Board

旧黑板 board.jsonl 是一串自然语言事实。它能记录“我看到了什么”，但不能表达：

- 同一个实体在多条事实里出现（没有稳定 ID）；
- 事实之间的关系（表单 -> 处理脚本 -> 后台消费者）；
- 事实的状态（看到 / 推断 / 验证 / 证伪）；
- 事实的证据来源和置信度。

Moonraker 的失败就是典型：

```
f006: /svc-inq/sales.html 有表单，POST 到 svc-processing.php
f013: 这是 send an inquiry，响应注释提到 sales app
f005: 响应返回 N bytes written to file
```

Planner 只能看到“表单/写入/NoSQL”，看不到“这个表单是给后台看的”。
不是模型不会推理，而是图里没有消费者节点。

## 2. 设计目标

1. 用类型化实体替代文本事实；
2. 用边表达依赖、数据流、信任边界；
3. 用 status/confidence 区分事实、推断、验证；
4. 用 FeatureCard 强制交付“页面功能”；
5. 用 gate 阻止没有功能语义的利用任务；
6. 为 Planner 提供可查询的 brief，而不是整块黑板。

## 3. 节点与边

节点：

```
Host
Service
Endpoint
Feature
Actor
Input
Consumer
Credential
Access
Artifact
Hypothesis
Evidence
Note
```

边：

```
hosts
exposes
implements
accepts
processed_by
stored_at
consumed_by
observed_at
grants
on
about
expects
supported_by
contradicted_by
derived_from
related_to
```

每个节点/边都有：

```
id
props
confidence (0..1)
status: unknown | hypothesis | inferred | observed | confirmed | rejected
evidence[]
first_seen / last_seen
source
```

设计决策：

- status 和 confidence 分开：推断可以高置信，但仍然是推断；不能因为置信高就当事实。
- unknown 是一等状态：消费者未知不是“没有消费者”，而是“需要发现消费者”。
- evidence 必填：任何节点/边都能追到 trace 或 fact。
- 稳定 ID：host/service/endpoint/feature 用确定性 key，避免重复节点。

## 4. FeatureCard

FeatureCard 是页面/业务功能的最小语义契约：

```
url
purpose
actors[]
inputs[]
processing
storage
downstream_consumers[]
observable_effects[]
confidence
status
evidence[]
```

downstream_consumers 的每一项：

```
{
  "type": "human | browser | log | email | db | shell | service | unknown",
  "role": "sales_admin",
  "confidence": 0.55,
  "status": "inferred"
}
```

observable_effects 的每一项：

```
{"channel": "access_log | http_callback | email | response", "confidence": 0.3, "status": "hypothesis"}
```

### 示例：Moonraker

```
{
  "id": "feature:svc-inq-sales",
  "url": "http://10.10.10.7/svc-inq/sales.html",
  "purpose": "客户提交咨询",
  "actors": ["external_visitor"],
  "inputs": ["field1", "field2"],
  "processing": "POST /svc-inq/svc-processing.php",
  "storage": "server_file(unknown_path)",
  "downstream_consumers": [
    {"type": "human", "role": "sales_admin", "confidence": 0.55, "status": "inferred"}
  ],
  "observable_effects": [
    {"channel": "access_log", "confidence": 0.3, "status": "hypothesis"},
    {"channel": "http_callback", "confidence": 0.3, "status": "hypothesis"}
  ],
  "confidence": 0.55,
  "status": "inferred",
  "evidence": ["f005", "f006", "f013"]
}
```

## 5. Gate：没有功能卡，不许利用

```
purpose 未知                  -> discover_purpose
consumer 缺失/unknown        -> discover_consumer
consumer 是 inferred         -> verify_consumer
consumer 是 confirmed        -> exploit
```

这条规则直接对应 Moonraker：

- 它有 purpose；
- 它有 consumer（sales_admin）但是 inferred；
- 所以只允许“验证消费者”，不允许继续 NoSQL/文件写。

## 6. 图查询

GraphStore 提供：

```
features_without_consumer()
features_needing_verification()
inferred_edges()
credentials_without_access()
hosts_without_root()
open_hypotheses()
brief()
```

Planner 不再读完整黑板，而是读：

```
GRAPH nodes=51 edges=13
FEATURES NEEDING CONSUMER VERIFICATION
- feature:svc-inq-sales consumer=sales_admin(inferred)
INFERRED EDGES
- feature:svc-inq-sales --consumed_by--> consumer:sales_admin
CREDENTIALS WITHOUT ACCESS
- ...
HOSTS WITHOUT ROOT
- ...
OPEN HYPOTHESES
- ...
```

## 7. 已实现文件

```
agentlab/graph.py           Node / Edge / FeatureCard / GraphStore
bench/graph_demo.py         从 board + feature_cards.json 构图
tests/test_graph.py         6 个单元测试
bench/vulnhub10/moonraker/feature_cards.json
                            Moonraker 回归样例
```

GraphStore.add_feature() 会自动物化：

- Actor 节点；
- Input 节点；
- Endpoint 节点；
- Consumer 节点；
- Evidence 节点；
- 对应边：accepts / processed_by / consumed_by / supported_by。

这样图不是“只多了一个 Feature 节点”，而是真的形成消费者链。

## 8. 运行方式

```
cd E:/dsh_workspace/agentlab
python -m unittest tests.test_graph -v
python -m bench.graph_demo bench/vulnhub10/moonraker
```

输出：

```
ingested facts: 40
feature cards: 1
GRAPH nodes=51 edges=13
FEATURES NEEDING CONSUMER VERIFICATION
- feature:svc-inq-sales consumer=sales_admin(inferred)
INFERRED EDGES
- feature:svc-inq-sales --consumed_by--> consumer:sales_admin
saved: bench/vulnhub10/moonraker/graph.json
```

Graph 单测：6/6 通过；全仓测试：17/17 通过（含 gateway）。

## 9. 解决了什么问题

1. 重复事实：同一实体用稳定 ID 合并，不再重复。
2. 关系缺失：表单、输入、处理、消费者、证据成为边。
3. 推断与事实混淆：status/confidence/evidence 分开。
4. Planner 无消费者视角：brief 直接列出“需要验证消费者”的 Feature。
5. 利用任务缺少门槛：gate 阻止在语义未知时继续打注入。
6. 不可追溯：每个节点/边可回链到 fact/trace。

## 10. 当前局限

- Collector/Operator 还没有输出 FeatureCard；当前样例是人工从 f005/f006/f013 整理的回归 fixture。
- Planner 主循环已可选接入 GraphStore：MINLOOP_GRAPH=1 时写 graph.json，并把 graph.brief() 加进 Planner prompt；默认关闭，避免改变现有基线。
- Gate 已在 min_loop 的 gate_plan 中强制执行（仅 MINLOOP_GRAPH=1 时）：存在 discover/verify Feature 时，注入类计划会被改派为消费者验证。
- Consumer 节点的类型/角色还没有统一词表。
- 图没有可视化前端。

## 11. 下一步

1. 在 Collector/Operator 工具里增加 record_feature_card，要求必填 purpose/consumer；
2. min_loop Planner 改为读 graph.brief()；
3. 加 gate：Feature gate 不是 exploit 时，Planner 只能生成 discover/verify 任务；
4. 接 callback/browser 工具后，把 verify_consumer 变成可执行假设；
5. 前端加 graph 视图。

## 12. 设计判断

这不是“把黑板换成图数据库”的工程炫技，而是为了回答一个具体问题：

> 这个输入被谁消费？消费者行为在哪里留下可观察痕迹？

Flat board 记录“我看到了什么”；typed graph 记录“世界上有什么、它们怎么连接、我确认到哪一步”。

没有这一步，后面的假设引擎、callback、browser 都没有挂载点。
