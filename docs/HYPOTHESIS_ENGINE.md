# Hypothesis Engine 设计留档

日期：2026-12-13
状态：核心库 + 演示 + 测试完成；尚未接 Planner 主循环

## 1. 问题

原 Planner 输出：

```
{"hypothesis":"这里可能有注入","task":"试 payload","verification":"看响应是否不同"}
```

问题：

- verification 不可测量；
- 没有失败条件；
- 没有消费者/副作用；
- 同一假设可以无限变体；
- Operator 自己宣布成立。

Moonraker 的 23 轮就是“有 verification，但不可证伪”。

## 2. Hypothesis 对象

```
id
target
class
claim
preconditions[]
action
consumer
expected_observation
success_criteria
kill_criteria[]
cost
confidence
status
evidence[]
```

必填：

- claim：一句可证伪的陈述；
- action：具体做什么；
- consumer：影响谁；
- expected_observation：成立时应该看到什么；
- success_criteria / kill_criteria。

## 3. ExpectedObservation

```
channel: http_callback | access_log | browser | response | email | state_change
match: GET /token123
window_s: 120
confidence: 0.8
```

三类观察：

- in-band：状态码、长度、关键字、时间差；
- out-of-band：HTTP callback、DNS、邮件；
- state-change：新文件、新会话、新权限。

没有 expected_observation 的假设直接判 invalid。

## 4. 生命周期

```
生成 -> 排序 -> 执行 -> 观察 -> 判定 -> 记忆
```

- Operator 只执行和保存证据；
- Check 对照 expected_observation 判定；
- confirmed 写图；
- rejected 写 negative memory；
- inconclusive 降权。

## 5. 排序

```
score =
  confidence
  * (1 + 0.5 * consumer_is_new)
  * novelty
  / (1 + operator_calls + wall_minutes + token_cost)
```

novelty：同一 target+class 已失败则 = 0.25。

效果：Moonraker 的 consumer_verification 排序高于 nosql_injection。

演示输出：

```
0.2100  h:svc-inq:consumer  consumer=sales_admin  class=consumer_verification
0.0429  h:svc-inq:nosql     consumer=database      class=nosql_injection
```

## 6. 反锚定 / kill

- 同一 target+class 连续失败 2 次 -> 降权；
- 同一 endpoint 连续 3 个任务无新事实 -> 强制换 consumer 类；
- 超过 kill 条件 -> rejected，写 negative memory；
- 不允许换个措辞重新提交同一假设。

## 7. 代码

```
agentlab/hypothesis.py
  ExpectedObservation
  Hypothesis.validate()
  Hypothesis.score()
  HypothesisStore.rank()
  HypothesisStore.mark()

bench/hypothesis_demo.py
tests/test_hypothesis.py
bench/vulnhub10/moonraker/hypotheses.json
```

测试：5/5 通过。

运行：

```
python -m bench.hypothesis_demo bench/vulnhub10/moonraker
```

## 8. 与 Typed Graph 的关系

Hypothesis 可以转成 Node：

```
hypothesis --about--> feature
hypothesis --expects--> observation
hypothesis --supported_by--> evidence
```

后续 Planner 查询 open hypotheses，而不是读聊天记录。

## 9. 当前局限

- 还没有接 min_loop Planner 的输出 schema；
- Check 还是只看 flag，不会对照 expected_observation；
- 没有 callback/browser 工具，out-of-band 假设暂时不可执行；
- negative memory 还没有持久化。

## 10. 下一步

1. Planner 输出加 expected_observation / kill；
2. Check 对照 expected_observation；
3. 接 callback/browser 后执行 out-of-band 假设；
4. 持久化 negative memory；
5. 加 hypothesis_precision / steps_to_root 指标。
