# Fenliu 简化后的任务模型

## 一套身份

现在只保留一套任务身份：

    Intent = tasks.jsonl 中的 tNNN
    Attempt = tNNN:1 / tNNN:2
    core Task id = Attempt id

不再使用第二个 IntentStore / canonical_key / I001 体系。

## 一条执行链

    工具执行
      -> evidence/eNNN.log 原始日志
      -> 模型 note 总结
      -> fact
      -> hypothesis / intent
      -> Attempt
      -> review / disposition
      -> 同 Intent 的下一次 Attempt 或 resolve

## 只保留的控制

    MAX_ACTIONS = 4                每个 Attempt 最多 4 个业务行动
    intent_max_attempts = 3        每个 Intent 最多 3 次 Attempt
    intent_max_total_actions = 12  每个 Intent 累计最多 12 个业务行动
    一个 Intent 同时一个 active Attempt

report_disposition 支持 next_action = continue / retry / change_method / resolve / stop
和 next_attempt = { kind, method, max_actions, checkpoint_ref }。

达到行动上限但目标未完成时，创建同一个 Intent 的下一个 Attempt，不创建新的 Intent。

## 去重规则

- 同一个 objective 的 pending/running Intent 复用；
- 不同 method 追加到已有 Intent 的 method 字段；
- 不再有 max_depth、max_active_intents、max_new_intents_per_review、backlog。

## 删除的旧设计

- IntentStore / canonical_key / ensure_intent；
- attempt_runtime.py；
- max_intent_depth；
- max_active_intents；
- max_new_intents_per_review；
- intent_backlog.jsonl；
- Intent 的 parent_intent/depth 字段。

## 证据与事实

- 工具原始输出写 evidence/eNNN.log；
- fact 只由模型 note 写；
- fact.evidence_path 记录原始日志路径；
- 证据不进入推理图；
- evidence 不自动变 fact。

## 前端

- core task 是 Attempt；
- 前端通过 tNNN:N 归一化显示旧 Intent；
- fact 属于产出任务，或属于它作为 evidence 支撑的 hypothesis；
- 多依据用主父 + 交叉边。