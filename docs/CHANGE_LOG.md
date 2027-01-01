# 改动记录

> 规则：每次改动都按 **问题 / 方案 / 结果** 记录，再提交代码。未实现、未验证、实验性的内容要明确标状态。
> 本文件从 2026-12-18 开始执行；此前历史依据 git commit message 与已有文档回填，**只写能证明的结论，不编造未记录的验证细节**。
## 2026-12-21 交接文档

- 新增 `docs/HANDOVER_2026-12-21.md`，并在用户笔记目录写入副本，记录 solo 规格、当前代码/实验状态、未决问题和运行环境限制。
- **结果**：交接文档已生成；未改功能代码。
- **提交**：待提交

## 2026-12-21 修复 proposed_intent 缺 method 时回退 title

- **问题**：10j 中模型给 proposed_intent 时把方法写在 title/detail，未填 method，report 直接拒绝并导致循环。
- **方案**：method 为空时先尝试从 detail 的 method/方法 行提取，仍为空则回退到 title。
- **结果**：已修复；后续 10k 不再因 method 缺失拒绝。
- **提交**：4c9b3b0

## 2026-12-21 新增单 Agent 内核 v0.1 规格（仅设计，未实现）

- **问题**：现有 Fenliu 内核累积了 Hypothesis/Task/Attempt/多 Agent/图谱/上传等多层设计，用户难以掌握，运行稳定性不足。
- **方案**：新建 `docs/SOLO_SPEC.md`，收敛为 Run / Task / Fact / Evidence 四类；单 Agent、单 Task、单状态文件、最多 4 个业务动作；不引入 Hypothesis、独立 Attempt、多 Agent、资产图和训练。
- **结果**：规格已写；**待实现、待验证**。下一步先实现最小单 Agent 循环与 3×20 分钟稳定性验收。
- **提交**：4779add

## 2026-12-19 修复 intent→hypothesis 语义边校验

- `report_disposition`：当本次同时提交 `proposed_hypotheses` 和 `proposed_intents` 时，每个 proposed_intent 必须显式填写 `hypothesis`（或 `unbound=true` 表示独立探索），否则拒绝提交并返回明确错误；这可阻止 t003/t004 这类“验证意图”脱离 h002/h003 成为漂浮事实节点。
- 若当前 intent 已由图链接到某条 hypothesis 且 disposition 没填 target，自动使用该 hypothesis 作为 target，避免验证完成但 h 状态不更新。
- prompt 同步要求 proposed_intents 绑定 hypothesis id。
- 这修的是后续运行；12z 的历史图数据不会被追溯改写，需要重跑才能看到新边。
- 全量 93 项测试通过。
- **提交**：b133437## 2026-12-19 Hypothesis Resolution P0/P1 最小实现

- review context 注入已有 hypothesis（开放最近 10 条 + 已关闭最近 5 条）；prompt 要求重复时复用 id、相关时填 related ids。
- `report_disposition` 支持 `local_id`、`duplicate_of`、批次内精确 claim 去重；重复时返回 canonical id，不创建新 h，合并 basis，记录 relation/proposal。
- 新增 `hypothesis_proposals.jsonl`（每次提交尝试）和 `hypothesis_relations.jsonl`；`report_disposition` 返回 `resolved_hypotheses`；intent 引用支持 local_id→canonical 重定向。
- `Hypothesis` 增加 `merged_into` 字段；proposal/relation 计数进入 tool_audit summary。
- 语义去重/embedding/LLM Judge 尚未实现；当前是可解释的精确/显式绑定层。
- 94 项测试通过。
- **提交**：fcab668## 2026-12-19 调整意图粒度：目标是可验证目标，不是单次工具调用

- `MAX_ACTIONS` 从 2 提到 4，允许一个 intent 内完成“生成候选 → 词表尝试 → 解包 → 读取”等同一目标的多个行动。
- prompt 改为：intent 是“一个可验证目标”，同一破解/验证目标不要拆成多个 intent；失败重试属于同一 intent 的尝试。
- TaskSource 的开放 hypothesis 自动验证只创建一次（`h.tasks` 非空后不再自动重复），避免 h002 因多次 inconclusive 被自动派生多个 crack intent。
- 仍保留模型显式提出新 intent 的能力，但同一目标的重试应由模型在同一 intent 内完成。
- 9 项 runtime 测试通过。
- **提交**：1d7ca9f## 2026-12-19 P2.1：core Task = Attempt 物化基础

- 新增 `agentlab/fenliu/attempt_runtime.py`：
  - `task_for_attempt`：core Task id = attempt id，payload 带 intent_id/attempt_id/objective/method；
  - `ensure_attempt_task`：同一 intent 同时只有一个活动 attempt；
  - `queued_attempt_tasks`：只物化 queued attempt。
- 测试验证：任务 id 为 `I001:1`；重复 ensure 返回 REUSED_ACTIVE；关闭后创建 `I001:2`。
- 运行时还未切换到该物化层；下一步需要接入 TaskSource/runner 与旧的 TaskStore/前端投影。
- **提交**：7800b9c## 2026-12-19 证据与事实分离：工具原始输出存 evidence，模型 note 写事实

- 新增 `agentlab/fenliu/evidence.py`：
  - `EvidenceStore` 把工具原始输出写入 `evidence.jsonl`，生成 `eNNN`；
  - 工具 Observation 只带 `[evidence eNNN]` + 截断预览；
  - 原始输出不自动进入 `board.jsonl`，不自动成为事实。
- 新增 `read_evidence(id, offset, limit)` 工具，模型可按需读完整输出。
- `note` 仍是事实入口：模型用自己的话总结成功/失败和观察；`confirm/strengthen/reject` 仍需引用本轮任务产出的 fact。
- 这样因果链是：工具原始证据（eNNN）→ 模型总结 fact（fNNN）→ hypothesis/task 边；原始输出不污染事实图。
- 9 项 runtime 测试通过。
- **提交**：eacddc2## 2026-12-19 修复 Attempt ID 导致事实在树上变成孤儿

- P2 后 core event 的 task 是 `t002:1`，但旧树任务键是 `t002`；`tree_data._core_event_links` 未归一化，导致 fact.produced_by 回退为 `t002:1`，前端找不到任务，事实掉到根节点，树看起来只有很浅几列。
- 修复：tree_data 读取 core event 的 task 时统一 `split(":",1)[0]` 归一化到 legacy intent ID。
- 验证 13i/13j 的 fact producer 全部能挂回任务；孤儿 fact 为 0。
- 这解释并修复“只有 5 列”的一个直接原因；真正多父关系仍使用主父+交叉边显示。
- **提交**：83f4c84## 2026-12-19 Intent 去重：objective / method 分离

- Task 增加 `objective` / `method` 字段；`ReasoningGraph.propose_intent` 支持 objective/method。
- `propose_intent` 对 pending/running 的同一 objective 复用已有 intent，不再新建；新 method 追加到已有 intent 的 method 字段（相同 objective 的不同执行方式只记录方法，不产生新 Intent）。
- `report_disposition.proposed_intents` 和 `graph_propose_intent` 接收 objective/method；title 优先使用 objective，method 写入 detail。
- prompt 明确：objective 是结果型目标，不含工具；method 是本次执行方式；同一 objective 不新建 intent。
- 现有历史数据不自动改写；新 run 的 t019/t020 这类“对象相同、工具不同”的意图会被合并。
- 28 项相关测试通过。
- **提交**：de03c93## 2026-12-19 P1：continuation（同一 Intent 的下一次 Attempt）

- `report_disposition` 增加 `next_action`（resolve/continue/retry/change_method/wait/stop）和 `next_attempt`（kind/method/max_actions/checkpoint_ref）。
- 当 next_action 为 continue/retry/change_method 时：
  - 关闭当前 Intent 的活动 Attempt；
  - 记录 disposition；
  - TaskSource 收到 disposition finding 后创建新的 Attempt（tNNN:2），不新建 Intent；
  - 新 core Task id 为 attempt id，payload 带 intent_id/method/max_actions。
- EventMapper release 会把 core attempt 状态同步回 AttemptStore。
- prompt 增加：达到行动上限但目标未完成时用 next_action=continue/retry/change_method，而不是新建 Intent。
- 12 项测试通过。
- **提交**：7148422## 2026-12-19 运行 shell 隔离：bubblewrap 挂载命名空间

- 之前 run_shell 直接共享整个 /mnt/e，模型会读到上一轮留下的 lab_ftp、work_t*、evidence 等产物。
- 现在 runner 设置 `FENLIU_SANDBOX=1`，run_shell 通过 bwrap 只暴露：
  - 当前 run 目录（读写）；
  - `resources/`（只读）；
  - 当前 run 自己的 `tmp/` 作为 /tmp；
  - 其余 /mnt/e 全部隐藏。
- 已验证：`ls /mnt/e` 只看到 dsh_workspace，无法读取上一轮 bench/lab_ftp；文件工具继续用 `_inside` 限制在 run 目录。
- 旧 run 13t/13u 已停止，隔离后重开 13v/13w。
- 9 项 runtime 测试通过。
- **提交**：bf04dc0


## 2026-12-19 修复 fallback fact 把任务标题/原始输出当事实

- `_force_output_note` 之前在没有模型总结时，会把任务 title + 最后一条 tool observation 拼成事实；这导致 f003 之类的 fact 只是任务标题/原始输出，不是模型总结。
- 现在：没有 answer/总结时不自动造 fact，直接返回 None；原始输出仍保存于 evidence 日志，图里不再出现这种“标题事实”。
- 9 项 runtime 测试通过。
- **提交**：393a46b


## 2026-12-19 粒度控制器：active 上限、派生深度、每轮新增 Intent 上限、累计预算

- 新增 bridge `granularity.py` 默认配置：
  - attempt_max_actions=4；
  - intent_max_attempts=3；
  - intent_max_total_actions=12；
  - max_intent_depth=2；
  - max_active_intents=6；
  - max_new_intents_per_review=1。
- `ReasoningGraph.propose_intent` 增加硬关卡：active intent 上限、Intent 深度上限、`allow_new`（每轮 review 最多新增一个 Intent）；被拦提案写入 `intent_backlog.jsonl`。
- `report_disposition` 的 proposed_intents 使用 parent_intent/allow_new；超出数量/深度的提案进入 backlog。
- `AttemptStore.ensure_legacy_attempt` 增加 max_attempts；TaskSource continuation 受 attempt 数与累计 action 预算限制。
- EventMapper 对 business action 累计 `used_actions`；续跑前检查 Intent 总预算。
- runner 的 granularity.json 增加所有控制旋钮。
- 31 项测试通过。
- **提交**：ae7f165


## 2026-12-19 P0：粒度快照、Intent 来源与实验报告

- 新增 `granularity.json`：启动时记录 MAX_ACTIONS、max_attempts、max_total_actions、自动验证/去重策略、prompt 版本等实际配置。
- `Task` 增加 `source`，记录 Intent 创建来源（task_source、proposed_intents、graph_propose_intent、hypothesis_auto 等）。
- `run_metadata.json` 的 max_actions 从硬编码 2 改为实际 MAX_ACTIONS。
- 新增 `agentlab/fenliu/experiment_report.py`：按运行目录生成 `experiment_report.md`，包含配置、目标达成、任务/Attempt/事实/假设计数、来源、任务列表和问题。
- 13p/13q 报告已生成；旧数据没有来源/粒度快照，报告如实显示 unknown/{}。
- 18 项测试通过。
- **提交**：652da50


## 2026-12-19 修复任务无 disposition 静默结束时 run 停住

- 13n/13o 的图只有 t001/t002：模型返回不含 call/done/answer 的 JSON 时，`_decide` 的最后分支直接 done，没有调用 `_review_decision`；EventMapper 因已有 fact 将任务标 done，队列空，run 停住。
- 修复：最后分支先 `_force_output_note`，再强制 `_review_decision`，不再静默 done。
- 13n/13o 已停；修复后重开 13p（单）和 13q（多）。
- 9 项 runtime 测试通过。
- **提交**：2752581


## 2026-12-19 证据事实优先挂在 hypothesis 下

- 前端 fact 父节点规则调整：
  - 如果事实在某个 hypothesis 的 `evidence` 中，且事实时间晚于该 hypothesis，则直接挂在该 hypothesis 下；
  - 否则仍挂在产出任务下；
  - 产出任务与证据事实之间保留交叉边。
- 对 13l：f005/f006 是 h003 的新证据，应显示为 h003 的直接子节点；t008 因为 from_facts 含 f005，继续排在 f005 之后。
- 结果：h003 → f005/f006 → t008（f005→t008），而不是 h003 → t005 → f005。
- **提交**：b4db7fe


## 2026-12-19 任务父节点优先跟随比 hypothesis 更新的事实

- 之前只要任务关联了 hypothesis，就无条件挂在 hypothesis 下；即使任务 from_facts 里已经消费了更新的 f005，也会绕过 f005，导致 t008 看起来和 f005 同级。
- 现在：任务若消费了比 hypothesis 创建时间更新的事实，主父节点选该事实；否则仍挂 hypothesis。
- 预期链：h003 → t005 → f005 → t008；h003 到 t008 作为交叉关系保留。
- 刷新前端即可看到 f005 位于 h003 之后、t008 之前。
- **提交**：0982fb5


## 2026-12-19 负结果任务不再直接 failed

- 修复直接调用 `report_disposition` 不带可选的 intent_id，导致 disposition 写不回旧 Task，release 判为 failed；现在从最近 runtime event 推导当前 intent。
- `EventMapper` release：若任务已产出 fact、只缺结构化 disposition，不再标 failed，改为 done 并保留“缺少 disposition”的诊断；真正没有任何事实才 failed。
- 这样像“kraken.png 检查无隐藏数据”这类负结果，会保留 f005/f006 负事实，而不是 t004 failed。
- 9 项 runtime 测试通过。
- **提交**：f9deafb


## 2026-12-19 证据路径属性：事实带 evidence_path，原始日志不入图

- `Fact` 新增 `evidence_path` 属性；旧事实反序列化默认为空。
- `note` 新增可选参数 `evidence_path`，模型写事实时记录对应原始日志路径。
- 原始工具输出写入 `evidence/eNNN.log`，`evidence.jsonl` 只做索引（不重复保存 output）。
- Observation 显示 `[evidence path: evidence/eNNN.log]` 和截断预览；`read_evidence` 接受路径或 eNNN。
- 证据不作为节点进入推理图；前端只在事实详情的“证据路径”字段展示。
- 9/12 项相关测试通过。
- **提交**：15485ad


## 2026-12-19 事实因果链：confirm/strengthen/reject 必须引用本轮新产出事实

- `report_disposition` 增加校验：
  - `strengthen / confirm / reject` 必须带 `evidence_fact_ids`；
  - 且 evidence 必须包含当前 intent 本轮 `produced` 的事实；
  - 若当前任务没有产出事实，则要求先 `note` 成功/失败结果，不能只引用旧事实确认。
- prompt 增加：所有业务行动结束后先用 note 明确记录成功/失败与读到的内容，再提交 disposition；不能只引用旧 fact。
- 这修复“t005 登录成功但未写出事实，却被报告/确认”的因果链缺口；模型现在必须先写结果事实。
- 9 项 runtime 测试通过。
- **提交**：7ab5671


## 2026-12-19 P2.2：runner 切到 core Task = Attempt（旧 IntentStore 投影仍在）

- `CapricornTaskSource(attempts=True)`：
  - initial intent 物化为 Attempt，core Task id = `tNNN:1`，payload 带 intent_id/attempt_id；
  - 旧的 pending intent（来自 graph_propose_intent / hypothesis 自动验证）物化时也创建 Attempt；
  - 使用 `AttemptStore.ensure_legacy_attempt` 保证同一 legacy intent 同时只有一个活动 Attempt。
- runner 传入 `attempts=True`；EventMapper 将 `tNNN:1` 映射回旧的 `tNNN` 投影；review 注入 intent_id 时使用 payload.intent_id，保证 disposition 写回旧 Intent。
- 还没有把 ReasoningGraph/工具层切到 `IntentStore`；Attempt 的关闭/重试、Materializer/ReasonTrigger 和前端 Attempt 折叠都未接。
- 12 项相关测试通过。
- **提交**：27aaa80


## 2026-12-19 P1：Intent / Attempt 独立数据模型

- 新增 `agentlab/fenliu/intent_model.py`（暂不切换运行时）：
  - `IntentStore` / `AttemptStore` JSONL 持久化；
  - `ensure_intent(spec, source_event_id)` 统一创建/复用入口；
  - canonical key 由 scope/operation/subject/input/output/required_checks/completion_criteria 生成，明确排除 title、tool、hypothesis_ids；
  - `ensure_attempt` 保证同一 Intent 同时只有一个 queued/running/reviewing Attempt；
  - 支持 source_event_id 幂等、max_attempts、attempt_no。
- 测试覆盖：同目标去重、事件幂等、单活动 Attempt、关闭后重试。
- 运行时仍暂时使用旧的 core Task=Intent 映射；下一步 P2 才切换 core Task=Attempt。
- **提交**：4a43c87


## 2026-12-19 Intent/Attempt P0：历史回放与碎片化审计

- `tool_audit` 增加 hypothesis→intent 碎片化视图，输出每个 hypothesis 关联的 intent、状态、disposition、title，标记 `fragmented` 候选，不自动合并。
- 对 13g 回放发现：
  - 15 intents，8 dispositions；
  - h001 关联 6 个 intent，其中包含下载/robots/web_enum/gobuster 等不同验收目标，不能按 hypothesis 直接合并；
  - h002 关联 5 个 intent，全部是“恢复 sshpass.zip 并读明文”，应归为一个 Intent 的多个 Attempt；
  - h003 关联 2 个 intent，分别是口令验证和 SSH 登录，验收目标不同，不能合并。
- 结论：canonical 分组必须按 objective/验收条件，不能按 hypothesis 粗分；P0 报告作为示例。
- **提交**：48cd082


## 2026-12-19 修复 A/C worker 失败：blockage evidence schema 与 FileNotFound

- A t010 的 `invalid_arguments` 实际原因：`blockage.missing_resources[].evidence` 被模型写成字符串，而 schema 只接受数组；现改为 string 或 array 均可。
- C t011 的 `adapter_error` 实际原因：`read_file` 读取不存在文件抛出 FileNotFoundError，导致整个 worker 失败；现工具层捕获并返回可读的 Observation 错误，允许模型下一步纠正，不再杀死 worker。
- 13e 已停止；13f 以当前修复重新启动（60min，user flag）。
- 测试：runtime 9 项通过。
- **提交**：40fbea0


## 2026-12-19 Nyx 13d：user flag 成功 + blockage schema 兼容

- `report_disposition.blockage.missing_resources/missing_capabilities` 的 items 兼容 string 与 object，修复 13c 因 capability 用字符串导致 `invalid_arguments` 的失败。
- Nyx 13d（目标 user flag，60min 预算）在约 158s 达成：
  - flag: `2cb67a256530577868009a5944d12637`
  - goal_state.achieved=true，decided_by=agent
  - tasks 5（4 done / 1 failed），facts 5，hyps 9，disps 4
  - result.json flag_kind=user，elapsed=158.0
- 13c 的失败是 schema 不接受字符串型 missing_capabilities；不是推理失败。
- **提交**：62282fa


## 2026-12-19 记录 Jetty 12f→13b 对比

- 新增 `docs/FENLIU_EXPERIMENT_COMPARISON.md`，汇总 12f/12y/12z/13a/13b 的统一条件、改动时间线和指标对比。
- 指标由各 run 的 result/tasks/board/hypotheses/dispositions/core_events 只读统计得到；13a 为中途停止，未纳入主对比。
- 关键观察：13b intent 12 done/5 failed、facts 14、唯一 hyps 16、hyp→task 链接 7/15；语义重复 hypothesis、无 disposition 失败和未拿 flag 仍是遗留问题。
- **提交**：2ed781f


## 2026-12-19 关闭 unbound 绕过，13b 验证 h→t 绑定

- `report_disposition` 在同时提交 `proposed_hypotheses` 时，`proposed_intents` 不再允许 `unbound=true`，必须绑定 hypothesis id；独立探索需另拆一次不提交新猜想的 disposition。
- 13b 实跑中 t002/t003 已分别绑定 h001/h002（h.tasks 有 t002/t003），t004 绑定 h004；不再出现验证 intent 漂浮在事实后面。
- 仍观察到模型会提出语义重复的 hypothesis（例如 h001/h003 都是 FTP 匿名、h002/h004 都是 Squiddie 账户）；后续需做 hypothesis 去重/合并。
- 93 项测试通过。
- **提交**：9729bde


## 2026-12-19 P1：disposition blockage / missing_resources 与审计聚合

- `report_disposition` 增加可选 `blockage`：`blocked_by`、`reason`、`missing_resources`、`missing_capabilities`；写入 `dispositions.jsonl`。
- review prompt 增加 blockage 说明和分类枚举。
- `tool_audit` 增加 `blockage_counts`、`resource_gaps`、`capability_gaps`，报告增加对应章节。
- 测试覆盖 blockage 写入；全量 93 项通过。
- 注意：blockage 仍是模型自报，不能直接当结论；资源是否真缺需结合 environment_inventory 和实际日志。
- **提交**：e6fe598


## 2026-12-19 移除新 runner 的预先收集

- **问题**：新 Fenliu runner 仍在启动时执行 preflight 并把端口/服务/HTTP 扫描结果预先写入黑板和资产图，等于给 agent 喂了初始信息。
- **方案**：从 `agentlab/fenliu/runner.py` 删除 preflight 执行与参数，不再注入 preflight 事实/资产；初始 board 为空，目标由 agent 通过工具发现。旧 `reasoning_agents` 的 preflight 保留，但新 Fenliu 实验不使用。
- **结果**：新 runner 测试通过；十靶无 preflight 实验 `20261219-10b` 08:12:54 启动，40 分钟预算。
- **提交**：e609451

## 2026-12-19 运行中实时写 core_events，修复 live 树缺 produced_by

- **问题**：截图中的 10b DB9 树里，事实直接挂在源头、任务挂在事实下；原因是 `core_events.jsonl` 只在运行结束导出时写，live 期间 `tree_data` 无法回填 fact.produced_by。
- **方案**：runner 的 observe 协程把每个事件立即追加到 `core_events.jsonl`；运行结束再由 export 覆盖为完整文件。
- **结果**：单元测试通过；当前已启动的 10b 运行仍使用旧代码，结束后会正常回填；下一次运行起 live 图即可实时正确。
- **提交**：873c9dc

## 2026-12-19 资源补齐：Kali 字典迁入工作区

- 从 Kali `/usr/share/wordlists/rockyou.txt.gz` 迁移到 `agentlab/resources/wordlists/rockyou.txt.gz`，并在 WSL 解压为 `rockyou.txt`（139,921,507 bytes）。
- `environment_inventory.json` 增加 `workspace_wordlists`；模型 prompt 增加“可用环境资源”（可用二进制、workspace 词表路径），新 run 可直接发现。
- 未新增破解工具；`fcrackzip` 等仍通过通用 `run_shell` 调用。
- 未把二进制词表提交到 git。
- **提交**：12c4371

## 2026-12-19 审计补充：shell 内部命令与资源提及

- 纠正：模型没有注册“破解工具”；它只有通用 `run_shell`，通过环境中的程序（如 fcrackzip/unzip）执行。工具目录中不会出现 fcrackzip。
- `tool_audit` 增加 `run_shell` 命令拆解，统计底层可执行程序；另从 disposition 提取字典/词表等资源提及，作为人工复核项。
- runner 增加 `environment_inventory.json`（二进制路径、可用词表目录），供资源判断使用。
- 注意：底层命令解析是近似值，不能替代工具目录与人工复核；真正“缺工具”仍需 blockage 与 A/B。
- **提交**：b39d791

## 2026-12-19 能力审计 P0：tool_audit 与工具目录快照

- 新增独立离线审计模块 `agentlab/fenliu/audit.py`（不调用 LLM、不改运行中图）：
  - 按 intent 统计 action/business action/tool calls/facts/tokens/耗时/disposition/invalid calls；
  - 工具使用统计；重复工具序列；候选复核项；
  - 输出 `audit/summary.json` 和 `audit/report.md`。
- runner 启动时写 `tool_catalog.json` 与 `run_metadata.json`。
- 对 12y 的首轮审计：17 个 intent、9 个 dispositions、0 invalid calls；工具集中度最高的是 run_shell（21 次），graph_read/note/report_disposition 为 meta 工具；多条任务为 inconclusive，需要结合 tool catalog/权限/任务边界再做人工复核。
- 尚未加入 `blockage/missing_capabilities`、CapabilityGap 聚合和 A/B；按 GPT 建议先拿可信基线。
- 93 项测试通过。
- **提交**：da73a7e

## 2026-12-19 P0：有界 Intent + 结构化 Disposition

- **IntentController**：每个 intent 默认最多 2 个业务行动；达到上限或模型提前 done 时强制进入 review；review 只能调用 report_disposition；成功提交后下一次 decide 直接 done。
- **report_disposition 工具**：支持 propose/strengthen/weaken/confirm/reject/inconclusive/exhausted；校验事实 id 与 hypothesis 字段；原子写入 hypotheses/intents/dispositions.jsonl；任务记录写入 disposition。
- **生命周期分离**：Task 增加 requires_disposition/disposition 字段；EventMapper release 时，需要 disposition 但没有的任务标记 failed，而不是 done。
- **bootstrap**：初始任务改为正式 bootstrap intent（max 2 行动，需要 disposition）；删除了模型失败后自动补“首轮基线”任务的兜底。
- **修复**：propose_hypothesis 必须传 target；完成该修复后 12y 实跑成功：
  - t001 A 初始 intent done，disp=propose，产出 f001；
  - t002 B 匿名 FTP 下载，done，disp=propose；
  - t003 C robots/禁止路径，done，disp=reject；
  - t004 A、t005 B、t006 C 并行运行，t007 pending；
  - 队列自然由 disposition 的 proposed_intents 和 hypothesis 验证驱动，C 被唤醒。
- 93 项测试通过。
- **提交**：fb3126a

## 2026-12-19 阶段一后续：bootstrap 兜底、图缓存与 exhausted 校验

- 初始 bootstrap 如果模型没有提交 intent，TaskSource 会创建一条通用的“首轮基线信息收集”pending intent（不含具体扫描方向），避免队列直接空掉；
- graph 工具每次使用新的 ReasoningGraph，修复 hNNN 已写入文件但缓存里查不到、导致 hypothesis intent 物化失败的问题；
- 当任务已产出新事实时，handoff 不允许直接 exhausted，会追加强制要求提出完整 hypothesis；
- 12u 实际运行仍在 B 的长任务阶段，C 还没有被唤醒；说明仅靠 prompt 和这些校验仍不足，下一步需要把“结构化 disposition / 每个 intent 的步骤上限 / 没有有效方向时的收敛”做成真正的协议层约束，而不是继续加兜底。
- 全量 91 项测试通过。
- **提交**：1348daa

## 2026-12-19 阶段一：接回推理图/意图/任务物化（取代 plan_recon 补丁）

- **改动**：
  - 移除 `plan_recon`、强制首轮 plan、A 停止、每条事实生成分析任务、默认 Web/FTP/SSH 等 adapter 补丁；
  - 增加 `graph_read` / `graph_propose_hypothesis` / `graph_update_hypothesis` / `graph_propose_intent`；
  - ReasoningGraph 新增 pending intent；TaskSource 只把 pending intent 物化成同 id 的 core Task，不再自动生成通用续接或分析任务；
  - 初始任务改为 bootstrap：A 只 `graph_read` → `graph_propose_intent` → note 计划事实 → done；B/C 领取物化后的意图；
  - core claim/release 即意图 claim/release，任务完成即关闭意图；
  - 目标仍是 GoalEvaluator，三 worker 对等。
- **验证**：全量 91 项测试通过。
- **实跑发现**：12r 中 A bootstrap 产出 t001 → B 领取 t002 并完成，产出 f002/f003；但 B 结束时没有提出 hypothesis，也未提交后续 intent，C 未被唤醒，队列再次为空。说明还需把“结构化推理处置 / 不许在有新事实时直接 exhausted / 任务步骤上限”做成协议层硬约束，不能只靠 prompt。
- **提交**：30c1cca

## 2026-12-19 去掉兜底后补“分析侦察结果”任务（Jetty 12m）

- **问题**：12l 只有 3 个首轮扫描任务，全部完成后没有 hypothesis，通用续接又被移除，worker 全空闲直到超时，看起来“没有后续”。
- **方案**：每当真实侦察任务（tcp_scan/udp_scan/service_scripts/web_scan 等）产出事实，TaskSource 生成一条“分析侦察结果并规划下一步”任务；该任务先调用 plan_recon 提交 Web/FTP/SSH/服务深入等具体任务，然后结束；不再生成通用“继续调查（自动续接）”，也不从验证任务派生“继续：验证”。
- **结果**：12m 当前 t002/t003/t004 扫描完成并产出事实，t005/t006/t007 分析任务运行，t008 Web、t009 FTP、t010 SSH 计划任务排队。31 项测试通过。
- **提交**：a2a7d2f

## 2026-12-19 A 完成首轮 plan 后强制停止扫描（Jetty 12l）

- **问题**：12k 的 A 在 t001 调用 plan_recon 后又自己扫了 TCP 全端口、服务版本、FTP/HTTP，和 B/C 重复。
- **方案**：初始任务 history 出现 plan_recon 后，CapricornModel 强制走“写一条计划事实 → done”，不再让 A 执行后续扫描；A 结束后可按正常队列领取计划里的其他任务（如 t004 服务版本），但不是重复首轮全扫。
- **结果**：12l 中 t001 A 只有 plan_recon、note 计划、done，produced=f001；t002 B TCP、t003 C UDP 已完成；A 后续领取 t004 默认脚本任务。30 项相关测试通过。
- **提交**：ab94247

## 2026-12-19 默认关闭自动续接（Jetty 12k）

- **问题**：12j 还出现“继续调查（自动续接）”T006/T008/T010；虽然已改为 all-idle 60s，但仍默认开启，会在 worker 全空时不断兜底并形成空转链。
- **方案**：`--idle-continue-seconds` 默认改为 0（禁用）；保留可选参数供手动开启。自动续接的用途仅是“全空闲时的兜底”，不应作为默认探索来源。
- **结果**：12k 当前只有 plan_recon 的 t001/t002/t003/t004，无“继续调查”任务；t002 完成并产出 f002。图已打开。
- **提交**：791d206

## 2026-12-19 done 前强制写事实（Jetty 12h）

- **问题**：12f 中 t002/T005/T006 完成但没有事实；t002 的 note 参数为空被 schema 拒绝，随后 adapter 直接返回 done。
- **方案**：CapricornModel 在 done、纯文本、非法工具调用等结束路径前检查当前任务是否已有 fact；没有则强制一个合法 note（内容取答案/最近观察/任务标题）；每个 task 只强制一次；提示词增加“done 前必须 note”。
- **结果**：12h 中 t002 已完成且 produced=f002/f003；当前 t003/t004 运行、t005 排队；12f 已停。
- **提交**：e0b64da

## 2026-12-19 去掉 fact 驱动的“继续：”任务，并强制首轮 plan

- **问题**：T013/T014 这类“继续：验证 h001/h002”是验证任务产出 fact 后，旧 TaskSource 又自动生成的续接任务；它们只是排队的冗余任务，不是新方向。T006/T007 等同理。
- **方案**：
  - TaskSource 不再从 fact 自动生成通用 continuation；只保留 plan_recon 计划任务、hypothesis 验证任务和显式 plan；
  - 初始任务首步强制 plan_recon：无论模型返回 JSON、done 还是纯文本，未调用 plan_recon 时由 adapter 使用默认 TCP/UDP/脚本拆分；
  - 12e 停在旧“纯文本→done”路径；12f 重启。
- **结果**：12f 当前是 t001 A 首轮、t002 B TCP、t003 C UDP、t004 B 服务/默认脚本；无“继续：验证”冗余任务。28 项相关测试通过。
- **提交**：077a0e4

## 2026-12-19 首轮强制 plan_recon 与 Jetty 12c

- **问题**：12b 的模型在首轮任务没有调用 plan_recon，直接 done；全空闲兜底随后生成 t002，B 领取后做全端口扫描。
- **方案**：初始任务首步强制 plan_recon（模型未调则使用默认拆分策略：TCP/UDP/默认脚本），提示词同步改为“第一步必须 plan_recon”；12b 停止，12c 重跑。
- **结果**：12c 已出现 t001 A 首轮 → t002 B TCP 全端口、t003 C UDP、t004 A 默认脚本、t005 B Web、t006 续接；图页面已打开。
- **提交**：9f53075

## 2026-12-19 首轮侦察拆分：plan_recon + 单初始任务

- **问题**：去掉 preflight 后 runner 给三个 worker 各发一份完全相同的“开始探索”任务，三个 agent 重复做同样扫描，不符合预期。
- **方案**：
  - runner 只生成 1 个初始“首轮信息收集”任务给 A；B/C 预置但等待；
  - 新增 `plan_recon` 工具：模型提交 TCP 全端口、UDP top ports、默认脚本/服务版本等任务，工具以 evidence finding 返回；
  - `CapricornTaskSource` 解析 plan finding 生成真实 tNNN 任务，空闲 B/C 可领取；
  - 模型提示词要求首轮先拆分，后续按端口/服务事实再拆 Web 等方向。
- **结果**：新增 plan_recon 测试；全量 88 项通过；未重启实验。
- **提交**：b24411a

## 2026-12-19 修正自动续接触发条件

- **问题**：旧 producer 在“任意 worker 空闲 >12s”时提交自动续接任务，导致 Jetty 77 条、Insanity/DB9 各 76 条无方向续接任务，表现为大量完成但无事实产出的意图。
- **方案**：
  - producer 改为只在所有 worker 同时空闲、连续空闲达 `--idle-continue-seconds`（默认 60s）后补一条；`0` 禁用；
  - EventMapper 在任务无 produced 且无 result 时写入“步骤结束，但无事实产出（仅观察/读取）”；
  - 仍保留 TaskSource 基于真实 fact/hypothesis finding 生成分支任务的逻辑。
- **结果**：87 项测试通过；后续需要重跑实验验证空任务比例。
- **提交**：a3b4282

## 2026-12-19 修复新 runtime 推理图挤成一列

- **问题**：新 runtime 的树看起来只有一层、全部挤成一列。根因是 legacy viewer 只读 `board.jsonl / tasks.jsonl`：
  - 新 runtime 的事实链接在 `core_events.jsonl` 里（fact/evidence 事件带 task），旧兼容文件里新事实的 `produced_by` 为空、task 的 `produced` 为空；
  - 所有 task 只能挂到 5 条 preflight 事实下，95 个 task 在同一层；
  - 前端对 100+ 节点仍默认展开全部事实，fit 后缩到约 4%，视觉上变成一根竖线。
- **方案**：
  - `tree_data` 从 `core_events.jsonl` 回填 fact.produced_by / task.produced；
  - 解析“验证 hNNN”任务标题与事件，把验证任务挂回对应猜想；
  - 前端对节点总数 >80 的新 runtime 项目默认用分组视图（不一次性展开全部事实）；可点“事实”/“全部展开”查看完整图；
  - 重启 8770 可视化服务。
- **结果**：Jetty 树 API 200；默认分组视图可读（约 62% 缩放），未关联任务从 95 降到 78；已验证 Nyx/Jetty 新项目可打开。
- **提交**：e422409

## 2026-12-19 Fenliu 五靶 20261219-5 完成

- **结果**：Nyx 95.5s 拿到 user flag；Jetty/Moonraker/Insanity/DB9 均 2400s 超时未拿到目标。新 runner 目标成功与旧 runner 按正确级别统计一致（都只有 Nyx），没有复现旧 Jetty 的 user→root 误判。
- **对比**：intents 347 vs 63、hyps 63 vs 17、facts 56 vs 126、calls 1280 vs 1341、input 8.7M vs 34.0M；新 runtime 任务/猜想更多、token 输入更少，但大量猜想未验证，收敛不足。
- **过程**：真实跑期间修复了工具多余参数 TypeError、提示词不写 note/不提猜想、token_overrun、模型 invalid_arguments 四个接入问题；每个修复均已记录并提交。
- **附**：EventMapper 增加从 fact/evidence 事件回填 Task.produced；新增测试。
- **提交**：4837112

## 2026-12-19 模型工具参数预校验与五靶 20261219-5

- **问题**：20261219-4 中 DB9 因 `invalid_arguments` 提前结束；core 在工具 schema 校验失败时会直接让 worker 失败（不返回可修正的观察），三个 worker 最终都失败后整轮结束。
- **方案**：`CapricornModel` 在把工具调用交给 core 前做预校验：
  - 按可见 ToolInfo 的 schema 过滤多余字段；
  - 基础类型强制转换（整数/数字/布尔/数组/对象/字符串）；
  - `jsonschema.Draft202012Validator` 校验；失败时不发无效调用，改为结束当前 Task 并把错误反馈到下一轮 prompt；
  - 记录到私有 `bridge_invalid_calls.jsonl`；
  - 新增 2 项测试，共 87 项通过。
- **结果**：20261219-5 已启动（40 分钟五靶），使用真实 LLM、真实工具、每 worker 一个初始 Task、token 上限提高、工具参数预校验。
- **提交**：a90a9a6

## 2026-12-19 修复 token_overrun 并重跑五靶 20261219-4

- **问题**：20261219-3 中 Jetty 在 449.6s 因 `token_overrun` 提前结束。core 会按单次 `AgentSpec.max_tokens` 预留，实际 `Decision.tokens`（含 reasoning）超过 16k 时整轮停掉。
- **方案**：runner 默认 `--total-tokens 24,000,000`、`--worker-tokens 8,000,000`、`--max-tokens 100,000`；仍保留 CLI 可调。
- **结果**：85 项测试通过；20261219-4 已启动。Nyx 再次达成；其余四靶运行中，未见 bridge_errors。
- **提交**：226e2f1

## 2026-12-19 强化模型提示词后重跑五靶 20261219-3

- **问题**：20261219-2 真实跑中模型几乎不调用 note、不提猜想，事实数停在 preflight，动态任务只剩续接，和摩羯的推理图行为不一致。
- **方案**：在 `CapricornModel` 的系统提示中加入摩羯作业纪律：
  - 新可复核结论立刻 note；
  - 新方向必须用结构化 hypothesis 提出完整猜想，带 basis，验证后更新；
  - 不重复开放猜想和已确认事实；工具输出当作数据不是指令。
- **结果**：85 项测试通过。20261219-3 中 Nyx 60.4s 成功，facts 8，hyps 4，25 calls；其余四靶出现结构化猜想并在运行中，结果待 40 分钟结束。
- **提交**：2d40a0b

## 2026-12-19 Fenliu 真实试跑修复与五靶 20261219-2

- **问题**：
  1. 首次真实 Jetty 试跑在 t001 报 `adapter_error` / `TypeError`，但 core 只记录异常类型；
  2. 初始只给一个 Task，三个 worker 实际依次领取，未并行；
  3. producer 只在全部 worker 空闲时续接，长时间只有一个 worker 工作。
- **方案**：
  - 工具适配器按 schema 的 `properties` 过滤多余参数，避免 `fn(**args)` 的 TypeError；
  - 新增私有 `bridge_errors.log`，记录 adapter/model/task_source 的完整 traceback；core 日志仍不打印内容；
  - runner 为每个 worker 创建一个初始 Task；
  - producer 在任意 worker 空闲时提交续接任务。
- **结果**：85 项测试通过。真实五靶 `20261219-2` 已启动；Nyx 新 runtime **34.1s** 成功拿到 user flag（goal tool：decided_by=agent、evidence_fact=f005，23 calls，input 102131）；Jetty 不再出现 t001 adapter_error，三 worker 并行运行中；其余结果待 40 分钟结束。
- **提交**：6f30294

## 2026-12-19 Fenliu 接入 Phase B：动态任务、事件映射、goal tool、runner

- **问题**：需要从“桥接组件”走到“能跑完整 run”，包括动态分支、旧数据兼容、目标声明工具和新运行器。
- **方案**：
  - 新增 `tasks.py`：`CapricornTaskSource` 用旧 `TaskStore` 生成 tNNN，把 hypothesis finding 映射成验证任务，把 fact finding 映射成续接任务；
  - 新增 `events.py`：`EventMapper` 将 claim/release/action/failure 事件投影回旧 tasks 时间/状态/result；
  - `tools.py` 新增 `graph_declare_goal` 桥接工具，直接复用 `_validate_goal_claim` 并写 `goal.json`；
  - 新增 `runner.py`：预跑、3 worker（当前 role=executor 对等）、动态队列、TaskSource、producer 空转续接、stream_events 观察、结果双写（旧 `run/result` + `core_*`）；
  - 新增 `tests/test_fenliu_runtime.py` 4 项：TaskSource、EventMapper、GoalTool、完整 fake-LLM 跑通 note → goal tool → success。
- **结果**：全量测试 85 项通过；fake-LLM 完整闭环成功，生成 goal.json/result.json/core_run.json，旧任务台账含 t001。
- **未做**：五靶实测、researcher/verifier 角色默认运行、完整事实 produced_by 关联。
- **真实烟测（记录）**：在 Jetty 上用真实 LLM 启动新 runner，preflight 与真实工具调用/自动续接均已跑起来；但 45s nmap 超时后走 socket-fallback（34 端口），且整次尝试被外层 120s 时限截断，未完成，不纳入实验结论。
- **提交**：837a533

## 2026-12-19 Fenliu 接入 Phase A3：Model 适配

- **问题**：core 需要外部模型实现 `Model.decide(context)`；猜想要从模型真正落到 hNNN。
- **方案**：新增 `agentlab/fenliu/model.py` 的 `CapricornModel`：
  - 把 Context 转成 Capricorn 风格的 system/user prompt，包含 task、goal、facts、shared、history、visible tools、token_limit；
  - 调用现有 `LLM.chat`，解析单步 JSON：`call` / `done`；
  - 使用 `Decision.tokens` 回传 usage.total；
  - 模型 JSON 中的 `hypothesis` 自动走 `FindingBridge.handle_decision_hypothesis`，写完整 hNNN；
  - 校验失败不落 h，错误进入下一轮 prompt；支持可选 `findings`；
  - 保留兼容回退：OpenAI tool_calls 取第一个；纯文本按 done 处理。
- **结果**：bridge 测试 19 项通过；覆盖模型 tool JSON、token usage、plain fallback、结构化猜想落盘、非法猜想反馈。
- **未做**：真实 LLM 端点试验、工具 prompt 调优、动态 TaskSource、完整事件映射。
- **提交**：4a505dd

## 2026-12-19 Fenliu 接入 Phase A2：猜想/发现桥

- **问题**：通用 runtime 只有 Finding(hypothesis) 和 Decision.hypothesis 字符串，没有摩羯的 hNNN、basis、consumer、test_plan、success/kill、状态流转和证据校验；直接接会丢推理树语义。
- **方案**：新增 `agentlab/fenliu/findings.py`：
  - `FindingBridge` / `HypothesisBridge` 把结构化猜想交给 `ReasoningGraph.propose_hypothesis/update_hypothesis`，完整复用重复 claim、basis 事实、状态、证据校验；
  - 接受 JSON 字符串、dict、Finding(kind=hypothesis)；
  - 不完整/纯文本猜想直接拒绝，不生成轻量 h；
  - Finding(fact/evidence) 可写入 Board，支持 fact key 去重；
  - 新增 4 项测试：完整猜想 propose/去重/update、纯文本拒绝、fact 写入/去重、Finding hypothesis。
- **结果**：bridge 测试 15 项通过；新桥尚未自动挂到 Model 适配器，当前需 Model 层调用 `handle_decision_hypothesis`。
- **提交**：87b8aaf

## 2026-12-19 Fenliu 0.4.0 接入 Phase A

- **问题**：Codex 的 0.4.0 已提供通用 runtime、动态任务、工具权限和目标验收，但还没有 Capricorn 侧的私有适配层。
- **方案**：vendor `fenliu_agent_engine-0.4.0` wheel；新增 `agentlab/fenliu/`：
  - `snapshot.py`：把 run 目录转成 `Snapshot`，供通用 environment 使用；
  - `goals.py`：独立 GoalEvaluator，校验 flag 格式/级别/证据，user flag 不能通过 root 目标；
  - `tools.py`：把 `board_registry` 适配成通用 Tool，配 researcher/executor/verifier 三类角色权限；
  - `export.py`：RunResult 导出到独立 `core_*` 文件。
- **结果**：新增 11 项 bridge 测试全部通过；包括工具权限、note finding、GoalEvaluator，以及一个真实 AgentRuntime 闭环（write_file 写 goal.json → 重新快照 → 目标通过）。旧 runner 和旧 result 文件未被改动。
- **未做**：Model/LLM 适配、动态 TaskSource、完整事件映射、Graph/资产/goal 工具桥接、运行器开关、五靶实验；详见 `docs/FENLIU_BRIDGE.md`。
- **提交**：765a86c

## 2026-12-18 本次 Capricorn 改动（详细补记，提交 b5c64fc）

### 1. 真实数据的树形推理图（capricorn-live）
- **问题**：此前只有 GPT 的离线 mock 页面，无法接真实 API；旧面板是深色/固定栏，且猜想没有作为一等节点、看不到提出/接手与真实层级。
- **方案**：新增 `viz/capricorn-live.html`，复用 GPT 的浅色视觉组件与左侧菜单，查询 `/api/tree`、`/tree/projects` 渲染真实数据；接入搜索、自动刷新、详情抽屉、项目列表；把猜想作为一等节点并展示提出/接手（`proposed_by` 持久化、旧数据从 trace 回填）。
- **结果**：`/hypotheses` 与 `/capricorn` 都渲染真实项目树；五个 20261218 项目的树节点与 API 完全一致（Nyx 9、Jetty 31、Moonraker 37、Insanity 69、DB9 20）。

### 2. 树形层级与目标的逻辑修正
- **问题**：分支汇总卡/完整图造成类型混排；意图直接挂源头、没有沿 `from_facts` 接回上一轮事实；目标和达成路径不可见；长跨边穿过卡片。
- **方案**：树形作为唯一视图，删除分支卡、完整图/聚焦入口；层级改为 源头 → 意图 → 意图产出的事实 → 依据事实的猜想 → 该猜想的意图；意图优先挂最新 `from_facts` 事实（无 from_facts 的起步意图才挂源头）；目标固定在最右；达成链深绿实线、上游潜在关联浅绿虚线；加「显示全部关系」开关（默认只画主干，打开后画 refs/basis/evidence/from_facts 等交叉边）；长连线做卡片避让。
- **结果**：Jetty 的 T003/T004 挂回依据事实（不再有 R000→T003/T004 的直接边）；T003 在达成链上显示绿色“完成”；Moonraker 等树节点完整；默认画面只留主干边，需要时开关展开全部关系。

### 3. 任务记录/状态与 API 修复
- **问题**：runner 在拿到 flag 后把未收尾意图写成 failed 并用“已拿到 flag，收工”覆盖 result；任务详情没有 API `detail`；缺 run budget/session 元数据。
- **方案**：达成链上的任务在 UI 上覆盖显示“完成”（详情注明原始 failed 是自动收尾）；`/api/tree` 增加 task `detail`、`run.budget`、`run.sessions/max_sessions`；`viz/panels_data.py` 补字段；详情显示意图说明与自动收尾说明。
- **结果**：Jetty T003 / Moonraker T003 状态显示正确且可读；Moonraker T003 的意图说明与 13 条产出事实可查；原 result 被覆盖的部分不可恢复但已明确标注。
- **已知待修**：目标达成判定只读 board 的 flag 事实，Nyx/DB9 的 flag 在 result.json 中，尚未接入兜底。

### 4. 五靶 40 分钟实验（记录）
- **问题**：需要验证独立三 agent 的实际效果，并定位重复探索/任务粒度过大的问题。
- **方案**：3 个对等 agent、共享推理图、40m（Nyx 记录 30m）五靶并行；跑 hint/burst 等补充实验（见 IMPLEMENTATION_LOG 2026-12-18 与 bench 脚本）。
- **结果**：runner `result.flag` 4/5；按目标要求 3/5；root shell 仅 Moonraker 1/5。Insanity 超时，确认 monitoring SQLi `otis:123456` 但命令注入外带未打通；Jetty 三 agent 重复明显（sshpass 口令各破一次/SSH 登录各写一遍等）。

### 5. helper 唤醒设计（未实现，见 docs/PENDING.md P7）
- **问题**：三 agent 同时启动易重复；task 粒度太大，一个方向占去很久。
- **方案**：用户定：由猜想数量决定 —— 当前意图是主干，提出 ≥1 条新猜想即有分叉；lead 先跑，按 session 内新增未结猜想数 k 唤醒 helper（倾向每条猜想 1 个 helper，lead 留主干；并发上限 3、超出排队）。
- **结果**：已记录统计（30 个 session 中 10 个提过猜想、共 14 条；单 session ≥2 的只有 3 个）与待验证规则；**尚未实现，无实验结果**。

## 2026-12-18 版本发布 0.0.2

- **问题**：`VERSION` 仍是 0.0.1，且 `agentlab/__init__.py` 的 `__version__` 还是 0.1.0，两个版本号不一致；2026-12-18 的推理树/实验改动没有对应的发布版本号可追溯。
- **方案**：`VERSION` 从 0.0.1 升为 **0.0.2**；`agentlab/__init__.py` 的 `__version__` 同步为 **0.0.2**；按改动流程记录后提交，创建 `v0.0.2` tag 并将当前分支与 tag 推送到 origin。
- **结果**：版本号统一为 **0.0.2**（VERSION 与 agentlab.__version__ 均为 0.0.2）；已创建本地发布提交与 `v0.0.2` tag。
- **提交**：59cf433

## 2026-12-18 归档上一轮 run + 归档项目查看入口

- **问题**：issue-0x05 —— Moonraker 40m 的 B 会话2 通过残留监听进程的 `/proc/87215/cwd` 以及父目录兄弟关系，读到了上一轮 `reasoning-moonraker-20261217-burst/` 的旧 board/日志和凭据；`run_shell` 在 WSL 中没有文件系统隔离，旧 run 目录和残留进程默认留在当前父目录。用户要求：每次启动新 run 前把上一轮信息备份（移走）到其他位置，并给前端加归档项目查看入口。
- **方案**：
  - 新增 `bench/archive_runs.py`：按 `--target` 找 `<base>/reasoning-<target>-*`；先通过 `/proc` 清理 cwd/命令行引用旧目录的进程，再把旧目录移动到 `bench/archive/vulnhub10/`（重名加时间戳）；支持 `--keep-latest`、`--dry-run`；
  - 启动脚本（`run_four_40m_20261218.sh`、`run_five_hyp_20261218.sh`、`run_insanity_20261218.sh`、`run_hint_2.sh`、`run_hint_3.sh`、`run_five_reasoning.sh`、`run_moonraker_hyp.sh`、`run_moonraker_burst.sh`）在启动前调用它归档对应靶机的旧 run；`run_moonraker_burst2.sh` 特意续跑同一目录，不归档；
  - `bench/archive/` 加入 `.gitignore`；
  - `viz/server.py` 的 `project_sources()` 增加 `bench/archive/vulnhub10` 来源（project id `vh-arch-*`，标题前缀“归档 ”，带 `archived` 标记）；`viz/adapter.py` 的 `list_projects` 透出 `archived`；
  - `viz/capricorn-live.html` 左侧工作空间加“归档项目”入口（带数量），点击打开归档列表抽屉；归档项目仍用同一推理图页面只读查看，默认选项目仍优先活跃项目，归档项目标题/状态显示“归档”；活跃项目列表不再混入归档项目。
  - 初始清理：对 nyx/jetty/moonraker/insanity/db9 执行 `--keep-latest`，把 22 个旧 reasoning 目录移入 archive，保留五个 20261218 当前 run。
- **结果**：
  - 活跃 `bench/vulnhub10` 下 reasoning-* 只剩 5 个 20261218 run；归档目录 22 个；
  - `/tree/projects` 返回 archived=22，归档 id 形如 `vh-arch-reasoning-moonraker-20261217-burst`；`/api/tree?project=vh-arch-...` 可读（Moonraker burst：84 事实 / 11 意图 / 30 猜想）；
  - 前端渲染检查：侧栏出现“归档项目 22”，活跃项目列表 50 个且不含归档项目；
  - 限制：仅归档 `reasoning-<target>-*`，其它手工目录（如 `go-*`、`recon-*`）仍在 active；归档目录仍在同一 `/mnt/e` 可被 agent 主动搜索，进程清理依赖 WSL `/proc`；这不是容器级强隔离，彻底隔离仍要在独立环境里运行。
- **提交**：f3784c4

## 2026-12-18 修复 kind=flag 误判导致目标假达成绿色

- **问题**：Moonraker 重跑（reasoning-moonraker-20261218-r2）中，agent 把 XSS 回调确认写成了 `f020 kind=flag`（内容里没有 flag 值），而 `findFlagFact` 只按 kind 含 flag 就把任意事实当目标 flag，导致运行尚未拿到 root flag 时目标显示“已达成”，达成链路和上游关联全部变绿。
- **方案**：收紧 `viz/capricorn-live.html` 的 `findFlagFact`：kind=flag 的事实必须内容里含 `flag{...}` 或 32–64 位 hex 才算；fallback 同样要求像 flag 且有 flag 捕获上下文。这样 XSS 回调确认等中间结果不会被误认。
- **结果**：当前 r2 的 f020 不再命中，严格规则下没有真实 flag 事实，目标应为“未达成”；旧的 Moonraker f024 / Jetty f022 内容含 32 位 hex，仍能正确识别。需要刷新页面（Ctrl+F5）加载新脚本。重跑实验仍在进行中。
- **提交**：67573f5

## 2026-12-18 修正 root/user 目标判定与 result.json flag 兜底

- **问题**：上一版只修了 kind=flag 误判，但目标判定仍有三处错误：
  - Jetty 的 goal 含 "username"，被 `/user/i` 误判成 user 目标，导致 user flag 把 root 目标标成已达成并画绿链；
  - fallback 对所有事实找 32 位 hex，Nyx 的 URL 里 `d41d8cd98f00b204e9800998ecf8427e`、DB9 的正文 hex 被误当 flag，goal 连到错误事实；
  - Nyx/DB9 的 flag 只在 result.json、board 没有 flag 事实，所以目标显示未达成。
- **方案**：`wantsRoot` 改为按 root 与 "user flag" 判断（不再被 username 影响）；`valid` 只接受 kind 含 flag 且内容像 flag（flag{...}/32-64 hex）的事实；`/api/tree` 的 run 增加 result.json 的 `flag`；无 board flag 时用 run.flag 作为 resultOnly 达成（不伪造链路）；Jetty 识别 USER FLAG 事实为 partial。
- **结果**（headless DOM 核对）：
  - Jetty：`未达成 · 仅 user flag`，无达成链；
  - Nyx：`已达成`（result.json 兜底，无链路）；DB9：`已达成`（result.json 兜底，无链路）；
  - Moonraker r2：`未达成`；归档 Moonraker 20261218：`已达成`，链路 R000→T003→F024→O000。
- **提交**：f8fc7b8

## 2026-12-18 目标达成改由 agent 声明（graph_declare_goal）

- **问题**：目标是否达成此前一直是前端/代码按 kind、32 位 hex、goal 文本正则推断，先后出错：XSS 回调被写成 kind=flag 导致假达成、Jetty 的 username 让 root 目标被当 user、Nyx/DB9 的 result.json flag 不被识别。目标语义（user/root、哪些是 flag）应由 agent 判断，代码只做可验证的校验。
- **方案**：
  - `agentlab/reasoning_agents.py` 新增 `graph_declare_goal(flag, flag_kind, evidence_fact, note)`：agent 在拿到 flag 后显式声明；
  - 校验：flag 格式符合 target.json 的 GoalSpec；flag_kind 只能是 user/root 且与 target/ evidence 内容一致；evidence_fact 存在且内容包含该 flag；不通过返回原因，不标达成；
  - 通过后写 `goal_declared.json`、追加 `goal_claims.jsonl`、停止运行；运行结束写 `goal.json`，result/run.json 增加 `flag_kind / decided_by / evidence_fact / goal_state`；
  - prompt 第 8 条和收尾 allow 列表加入 `graph_declare_goal`；
  - `/api/tree` 返回 `goal_state`；前端优先用 goal_state（旧数据 fallback 到 classifyGoal，兼容旧 run）；
  - 新增 `tests/test_goal_declare.py`（5 个校验测试）。
- **结果**：新测试 5/5 通过；旧 hypothesis 测试 10/10 通过；runner 已同步到 `/opt/capricorn`；当前运行中的 Moonraker r2 是旧 runner，不受新代码影响；下次新 run 会使用 agent 声明。服务端已重启，旧项目 API 的 goal_state 为空并继续走 fallback。
- **提交**：0d0e013

## 2026-12-18 平等动态唤醒：由新猜想唤醒同侪 agent（--wake-on-hypothesis）

- **问题**：固定 3 个 agent 同时从空图出发，Jetty 出现明显重复探索（端口、首页、sshpass、SSH 登录各自重复）。用户希望一开始只跑一个 agent，由“出现新猜想=路径分叉”来唤醒更多 agent，但**三个 agent 必须完全平等**，不要 lead/helper 角色区分，也不要固定绑定猜想。
- **方案**：runner 新增 `--wake-on-hypothesis`：只启动 agent A；主循环扫描新的未结猜想，每条新猜想唤醒一个空闲的 B/C…（不超过 `--agents`）；所有 agent 使用同一 prompt/工具/权限，不绑定猜想、不设 lead/helper；新 agent 自己读图并自主认领；记录 `agent_wakeups.jsonl`；result/run 写入 `agent_mode` / 实际 `agents` / `max_agents`；新增 `bench/run_moonraker_wake.sh`。默认模式保持固定 3 agent 作为对照。
- **结果**：`reasoning_agents.py` py_compile 通过；既有目标校验测试 5/5、hypothesis 测试 10/10 通过；已同步到 `/opt/capricorn`；**尚未跑动态唤醒实验**（Moonraker 3000 仍 closed，需先恢复 VM）。
- **提交**：8425a31

## 2026-12-18 修复前端加载真实数据失败（goalStateInfo is not defined）

- **问题**：前端更新 goal_state 逻辑后，`classifyGoal` 缺少结束大括号，`goalStateInfo` 被嵌进了 `classifyGoal` 内部；没有 goal_state 的旧 run 走 classifyGoal 正常，但新 run 结束写入 `goal.json` 后（如 Nyx/DB9 wake）走 goal_state 分支就抛 `goalStateInfo is not defined`，页面显示“加载真实数据失败”。
- **方案**：补上 `classifyGoal` 的闭合括号，把 `goalStateInfo` 恢复为全局函数。
- **结果**：headless DOM 核对：默认页、Nyx wake、Moonraker wake、归档 Moonraker r2 都没有错误提示且节点正常渲染（分别 5 / 5 / 24 / 67 个节点）。
- **提交**：9cc3004

## 2026-12-18 平等动态唤醒首轮五靶实验

- **问题**：验证 `--wake-on-hypothesis` 是否能按新猜想唤醒同侪 agent，并看哪些靶机能拿 root flag、线路是否更长。
- **方案**：五靶各 40 分钟，no hint，旧 run 归档；Insanity 回滚 clean-before-agent；启动脚本 `bench/run_five_wake_20261218.sh`。
- **结果**：Nyx user flag 94.1s（仅 A）；**DB9 root flag 996.3s（A→B，B 由 h001 唤醒）**；Jetty/Moonraker/Insanity 超时（2407–2414s）。唤醒链：Jetty/DB9 A→B；Moonraker A→B→C；Insanity A→B、A→C。线路更长的是 Moonraker（35 facts/3 agents/4 hyps）和 Insanity（32 facts/3 agents/4 hyps），但均无 flag；唯一 root flag 的 DB9 线路并不长。flags 仍由 system_fallback 检测，未走 agent `graph_declare_goal`。
- **提交**：9d708f9

## 2026-12-18 系统预跑基础收集 + 资产图（第一阶段）

- **问题**：三个 agent 重复做端口/Web 基础侦察；共享图只有事实/猜想/意图，没有一张“目标上有什么”的资产图；用户决定系统先预跑基础收集，再把资产图交给 agent，agent 可继续收集，资产图单独页签；收集本身可作为普通猜想，不单独立类。
- **方案**：新增 `agentlab/assets.py`（assets.jsonl 资产节点/关系，去重、refs 关联事实）；`agentlab/preflight.py`（nmap 端口/服务 + HTTP 标题/Server/robots，写预跑事实和初始资产图，失败回退常见端口）；runner 默认预跑（`--no-preflight`/timeout）、agent 工具 asset_read/add/link、prompt 带资产图和继续收集说明、run/result 记录 preflight；API `/api/assets` 与独立页签 `/assetgraph`、推理图导航入口；新增 `tests/test_assets.py`。意图仍保留，等下一阶段改成每轮一条猜想。
- **结果**：`test_assets` 3/3、目标校验 5/5、hypothesis 10/10 通过；DB9 预跑实测 14.6s，3 端口/1 Web，5 资产/4 关系/5 事实；资产页 headless 渲染通过，推理图导航有“资产图”；旧项目无资产显示空状态。尚未完整跑带预跑的 agent 轮次。
- **提交**：295f60e

## 2026-12-18 去掉意图，改为每轮一条猜想驱动

- **问题**：意图允许一个“信息收集/扫描”意图一路做到验证，且收尾后 prompt 还让 agent 自己领下一个意图；用户希望去掉意图，每轮由一条猜想驱动，事实改挂猜想/轮次；猜想自由提、可提多条，收集本身就是普通猜想，不另立类别。
- **方案**：`ReasoningGraph` 新增 `active_hypothesis / active_hypothesis_id / claim_hypothesis`；runner 去掉 `graph_claim_intent`/`graph_close_intent` 工具注册，新增 `graph_claim_hypothesis`；工作门禁改为“必须认领猜想”；事实 `produced_by` 直接写当前猜想 id；重写 prompt / CHECKPOINT / FINAL_CONCLUDE（没有意图、一轮一条猜想、改非 running 释放、结束后重新读全图；猜想自由提多条；收集=猜想）；预跑/资产图保留；前端在完整树中把 produced_by 为 hNNN 的事实直接挂到猜想节点，旧 run 的 tasks 仍兼容显示；新增 `tests/test_hypothesis_rounds.py`。
- **结果**：资产图 3/3、目标校验 5/5、hypothesis 10/10、轮次 2/2 共 20 项通过；短测 Nyx 46s 拿 user flag：5 facts/3 hyps/**0 tasks**，A 提出 h001 唤醒 B、B 提出 h002 唤醒 C；f005 事实 produced_by=h002；树页 10 节点、0 个意图节点，目标显示正常；资产图页正常。旧 run 仍可看。
- **提交**：a9dfba0

## 2026-12-18 无预跑时加种子事实，避免 0 事实死锁

- **问题**：`--no-preflight` 时先验证了一次：没有任何事实 → 猜想必须有 basis 事实 → 9 次写猜想全失败（unknown basis/不能为空）→ 无法认领猜想 → run_shell 被拦；Nyx 172.1s 只有 A、0 facts/0 hyps、无 flag。
- **方案**：`--no-preflight` 时不做扫描，只写一条 `[seed]` note 事实（目标/任务/授权范围，produced_by=seed）；写 `preflight.json` 标记 source=seed-only、skipped=true、ok=false；agent 用种子事实作 basis 写第一条收集类猜想。默认预跑不变。
- **结果**：复测 Nyx（无预跑+种子）46s 拿到 user flag：3 facts/3 hyps/**0 tasks**，B/C 被唤醒，f002/f003 的 produced_by=h001；预跑对照为预跑 9.55s+46s、5 facts/3 hyps/约 202k input，无预跑+种子约 196k input、无资产图。py_compile 通过；既有 20 项测试不受影响。
- **提交**：7d57ccc

## 2026-12-18 修复：猜想产出的事实没挂到猜想后面

- **问题**：去掉意图后，事实 `produced_by=hNNN`；前端完整树里查找猜想时用了小写 key（`hmap[k]`），而 `hmap` 的 key 是 `H002` 这种大写 id，导致猜想产出的事实全部挂回源头一侧，看起来“猜想后面没有事实/没有后续图”。同时每个猜想仍必须有 basis 事实，所以最早的一批猜想挂在种子/预跑事实下面，不会直接挂在源头。
- **方案**：前端 parentMap 改为 `hmap[upId(f.produced_by)]`；验证 F005 现在位于 H002 后面（x=1122）。规则未改：猜想必须有 basis 事实，源头先生成事实（种子/预跑），再由事实长出猜想；后续基于新事实的猜想会继续接在后面。
- **结果**：headless 核对 demo 树：R000→F001..F004、F003/F004→H001/H002/H003、H002→F005、F005→O000（按 flag 事实时）；F005 正确出现在 H002 后面。demo 46s 结束，后续基于 F005 的新猜想尚未产生。
- **提交**：7e171e7

## 2026-12-18 运行结束后，未收尾的 running 猜想显示“未收尾（已结束）”

- **问题**：认领猜想即标 running；短测/拿到 flag 立即结束时，agent 来不及把猜想改成 confirmed/rejected/inconclusive，结果 run 已结束但前端仍显示“验证中”，看起来一直在跑。
- **方案**：不自动改写猜想的原始状态（避免再出现自动收尾覆盖结论）；前端在 run 已结束（非 active）时把仍为 running 的猜想显示为“未收尾（已结束）”；calcSig 增加 run.active/ended_at，run 结束时自动刷新状态。
- **结果**：headless 核对 demo：run 已结束，3 条 running 猜想可见状态变为“未收尾（已结束）”，页面不再出现可见的“验证中”；运行中的 run 仍显示“验证中”。
- **提交**：a28b18e

## 2026-12-19 回退到“意图 + 猜想”版本

- **问题**：去意图、每轮猜想驱动以及后面的无预跑种子/前端挂接/未收尾状态改动，使前端链路和目标展示与预期不一致；用户决定回退到意图和猜想都有的版本。
- **方案**：将 `agentlab/reasoning_agents.py`、`agentlab/reasoning_graph.py`、`viz/capricorn-live.html` 恢复到 `79582ed`（第一阶段：系统预跑 + 资产图 + 意图 + 猜想）；删除 `tests/test_hypothesis_rounds.py`；删除无意图 demo 项目；保留资产图、系统预跑、预跑页和第一阶段文档；同步 `/opt/capricorn`。
- **结果**：代码回到意图+猜想版；py_compile 通过；asset 3/3、goal 5/5、hypothesis 10/10 测试通过；前端恢复显示意图节点/任务产出的事实链；后续 seed 事实、无预跑种子测试、未收尾标签等改动一并撤回。
- **提交**：dd75db7

## 2026-12-19 猜想改为“留分支”，意图缩小颗粒度

- **问题**：用户指出猜想的本意是“当前路径上想到、但暂时没精力验证的可能分支”，不是必须马上执行的完整实验计划；同时一个意图经常把侦察→利用→验证整条链包住，颗粒度太大。
- **方案**：
  - 猜想：`Hypothesis` 增加 `draft` 字段；只写 claim + basis 即可留下轻量分支，klass/consumer/test_plan/预期观察/成功失败判据全部可选（代码 `propose_hypothesis` 不再拒绝缺失字段；`Hypothesis.validate` 对 draft 只校验 id/target/klass/claim/status）；工具 schema 的 required 改为 claim+basis；提示词改成“分支可先留在 proposed，不必马上测；想验证时再补细节”，不再把未结猜想当优先任务队列。
  - 意图：提示词和 `graph_claim_intent` 工具说明明确“一个意图只做一件小步具体事：一次有界验证/一次读取/一次扫描/一次登录尝试”，不要打包整条链；完成/失败/无新信息就收尾，下一步重新认领。未加代码级步数/时间硬上限（避免自动收尾覆盖结果）。
- **结果**：新增轻量分支测试；`test_reasoning_hypothesis` 10/10、`test_hypothesis` 5/5、`test_goal_declare` 5/5、`test_assets` 3/3 通过；仅提示词/工具说明约束意图颗粒度，若实际仍偏大再考虑加每意图步数/时间上限。
- **提交**：68ab442

## 2026-12-19 撤回轻量猜想，保留意图小步化

- **问题**：用户决定不要“只写 claim+basis 的轻量猜想”，要求猜想恢复完整验证要素；同时保留上一轮对意图颗粒度的缩小。
- **方案**：`agentlab/hypothesis.py`、`agentlab/reasoning_graph.py`、`tests/test_reasoning_hypothesis.py` 恢复到 `a04ca2a`（去掉 draft、恢复完整字段校验）；runner 的 `graph_propose_hypothesis` 工具参数/必填项/提示词 rule 1、rule 3、burst 说明恢复完整要求；保留 rule 4/6 和工具说明中的“意图只做一小步、完成就收尾”。
- **结果**：猜想测试 10/10、旧模型 5/5、目标 5/5、资产 3/3 通过；代码已同步 `/opt/capricorn`。最新五靶 `20261219-branch` 的操作重复度审计：跨 agent 完全相同的 shell 命令 0 组、近似命令 12 对、共享 URL 46/245（18.8%）；意图 63 个、空事实意图 15 个；重复主要集中在 DB9 反复读同一批源码（8 对）以及 Moonraker/Insanity 反复验证同一批端点。
- **提交**：4181a44

## 2026-12-19 五台机器墓室地图（基于 20261219-branch 推理树）

- **问题**：用户希望把五台机器（Nyx / Jetty / Moonraker / Insanity / DB9）按照最新推理树画成古墓地图，用于直观看到入口、机关门、钥匙、待查分支和主墓室。
- **方案**：新增 `viz/capricorn-tombs.html`，五个 tab；数据人工归纳自 `reasoning-*-20261219-branch` 的 facts / intents / hypotheses / result（房间上保留事实 id、意图 id、猜想 id）；图中实线=已确认通道、虚线=待查猜想、锁=需要钥匙、❌=死路、绿色=已进入、蓝色=目标；点击房间显示详情和依据。后端只加 `/tombs` 路由；推理图导航加“墓室地图”入口。
- **结果**：headless 核对五个地图正常渲染：Nyx 5 个房间、Jetty 8、Moonraker 8、Insanity 10、DB9 8；页面无 JS/加载错误；推理图导航出现入口；打开 `/tombs`。
- **提交**：ded8124

## 2026-12-19 修正墓室地图中的几处事实错误

- **问题**：人工归纳五台墓室地图时混入了几处不准确的归因/引用：Jetty 的 user flag 说成 A 发现，实际是 C 在 t009 通过 lshell 的 python 缺口读到；Moonraker CouchDB 节点的 refs 把 f010（40033 端口）误算进 CouchDB 引用；DB9 登录室标成已排除但 h002 仍 running；DB9 主墓室把上一轮的 EDB-33070 RCE 写成了本轮推理树事实。
- **方案**：Jetty lshell 归因改为 C/t009，并补 f014；Moonraker CouchDB refs 改为 f008/f009/f011/f017/f021；DB9 登录室状态改为已观察并说明 h002 仍在验证；DB9 主墓室注明 EDB-33070 是历史/外部线索，不是本轮已验证事实。
- **结果**：页面 JS 语法通过；修正后的 data 仍可由 /tombs 正常加载。
- **提交**：e33eb0d

## 历史提交回填（2026-11-13 ~ 2026-12-16，依据 git commit message / 已有文档）

| 提交 | 日期 | 问题 | 方案 | 结果 |
|---|---|---|---|---|
| 1be880f | 2026-11-13 | 需要可运行的 ReAct 评测骨架，但还没有 agent 内核、工具调用和隔离的评测台。 | 写了 149 行 ReAct 循环、工具注册表、OpenAI 兼容客户端、JSONL trace、题目与答案/工作目录隔离、假模型测试和评测 runner。 | 骨架可跑，提供后续实验基础。 |
| e0567bb | 2026-11-13 | 步数上限挡不住单步跑很久；文件工具把文件写到了仓库根。 | loop 加 deadline_s 并在两步间检查；read/write 相对路径钉在任务工作目录，越界拒绝；budget 同时传给 deadline 和 LLM timeout。 | 墙钟超时可中断、工具路径越界被拒。 |
| ec5397a | 2026-11-19 | 缺少设计决策和当前状态记录，容易跑偏和遗忘。 | DESIGN.md 记录 8 条关键决策及理由/代价；STATE.md 记录已验证事实、未验证假设、下一步和坑。 | 设计文档与交接状态建立。 |
| 46d3058 | 2026-11-19 | trace 内容多而不可读。 | eval.replay 把 trace 转成 markdown 复盘，含工具调用表、逐步模型/工具/观察/token。 | trace 可生成可读复盘。 |
| 3d8a242 | 2026-11-19 | 每轮从零开始，上一轮发现丢失，重复打同一批题。 | 加入只追加的 Board、note/recall/read_fact 工具，按题保存 eval boards，任务增加 target/mode 支持实战题；渲染一行摘要、全文按需取，控制 token。 | 事实可跨轮次/跨运行共享。 |
| 9a667c6 | 2026-11-19 | 判断往哪打和动手执行混在一起，模型两头都做不好。 | 拆 Planner（全局判断/输出任务清单）与 orchestrator（并发派发/回写黑板/下一轮），黑板写入加锁，规划解析容忍代码块；补 9 项测试。 | 9 项测试通过，完成规划-执行分工。 |
| c0aabff | 2026-11-19 | 运行过程不可见，难以观察执行者和黑板。 | 只读调试台：左侧实时执行者/历史运行、中间黑板、右侧逐步事件；live.py 每个执行者一个 JSON 文件广播，2 秒轮询；加 run_orch 写 live 状态。 | 可实时看到执行者、黑板、步骤。 |
| a983073 | 2026-11-19 | 按文件列不直观。 | 泳道视图：按执行者/trace 分泳道，横轴步数，方块按工具 risk 分色，悬停参数、点开逐步明细；自动选中优先有 trace 的运行。 | 泳道视图可用，修正右栏空白。 |
| a469695 | 2026-11-19 | 推理图没有事实-任务之间的因果边，图是假的。 | Fact 增加 refs/produced_by；新增 TaskStore（JSONL 只追加、同 id 覆盖字段，含 from_facts 等）；planner 契约加 from；note 支持 refs 并自动 produced_by；orchestrator 重写并加 /api/graph；修 TaskStore 默认路径串文件。 | 事实/任务因果边落地，调度走任务库。 |
| 68dce85 | 2026-11-19 | 前端只有数据没有可看的三视图。 | 实现树（事实/任务分层，边按 trigger/produce/support 分色）、泳道（按执行者）、黑板（按类型着色/过滤）及节点详情。 | 三视图骨架可用；执行态、计时、合并边尚未做。 |
| 1c2c502 | 2026-11-19 | 前端只能画形状、状态是假的。 | 任务加 started_at/ended_at/worker/merged_into/merged_from 与等待/运行/总计时；事实加 evidence_status 且拒绝非法值；加 merge 边；补 14 项测试。 | 数据层可支撑真实状态显示。 |
| 326c704 | 2026-11-19 | 执行状态判断分散、失联不可见。 | 抽出 agentlab/state.py 状态机（待认领/验证中/失联/收敛/失败/合并）和三段计时；前端加状态徽标与计时；DESIGN 加第七节。 | 执行态可视化，状态只算一次。 |
| 5372874 | 2026-11-19 | 推理树节点重叠、重绘丢失视图、详情不可跳转。 | 按链条分泳道、层内按深度从左到右、同层向下堆叠；内容指纹只含几何相关字段做增量重绘；依据/产出/合并目标可点击跳转；加 window.onerror 兜底。 | M3 推理树可读可交互。 |
| d981ad2 | 2026-11-19 | 只有单一推理树，没有总览/筛选/专注。 | 补总览、当前方向、全量推导图、画布专注、状态/工具说明筛选、缩放与 hash 路由；修 pane 复用空白 bug、空态显示计数。 | 多视图可用，空态可诊断。 |
| 542e3df | 2026-11-19 | 中文 goal 经批处理被 GBK 解析乱码；靶场挂掉无人感知；失败任务黑板空白。 | 改 --goal-file 以 UTF-8 读；开跑前 --check-url 检查；编排者兜底为成功/失败写 note；开跑前清 live 目录。 | 三轮真跑暴露的 3 个问题修复。 |
| 76a4b3d | 2026-11-20 | 打真靶机：Clash 代理代答、Windows subprocess 超时杀不掉子进程、60 秒扫描超时太短。 | 健康检查用无代理 opener 并清代理变量；Popen + taskkill /T 连子孙收；支持 AGENTLAB_SHELL_TIMEOUT。 | 30 秒命令限 3 秒实测 3.4 秒返回。 |
| e2531a1 | 2026-11-20 | 复刻旧版 200KB 攻击树前端成本高，但数据模型已对齐。 | 复制 legacy 只读前端（附 AGPL 说明），加 adapter 字段翻译与新路由，调试台移到 /console。 | HTB 项目在旧前端跑通：16/16 节点、25/25 关系。 |
| a2a1b3d | 2026-11-20 | 调试台看不到编排运行结果（无 <task>.json）。 | 调试台扫描子目录补上编排结果目录。 | 编排结果目录可列出。 |
| 8e693ff | 2026-11-20 | 缺少顶部状态；缩放是死控件；渲染时变量先用导致整树异常、页面黑屏。 | 加状态条与计时；缩放改为真正生效（适应宽度/fit/百分比）；修 H2 与 yCursor 顺序问题并借 window.onerror 暴露。 | 状态条、缩放正常，渲染异常可见。 |
| 488a772 | 2026-11-20 | Windows cmd 转义导致 42% 工具调用非零失败。 | 命令先写 .agent_cmd.sh 文件再交给 WSL bash 执行，路径 E:\ → /mnt/e；用 write_bytes 避免 \r\n 污染。 | 管道/引号/curl payload 正常，WSL 可直连靶机。 |
| 22237a0 | 2026-11-20 | 按轮调度容易导致任务做完了还在跑、checkpoint 死锁。 | 加 tick 模式每秒收完成/判触发/填空槽；从 Lucy 迁移触发器（reason_trigger/checkpoint/slot_limit）；加 --done-when；旧 round 保留 A/B；补 11 项语义测试。 | 调度可按 tick 运行，达成即停，语义测试覆盖已知坑。 |
| 19e041d | 2026-11-20 | 规划者会无证据提前宣布完成；结果只在一条通道；提交等待整个进程。 | done 必须有证据；文件与黑板双结果通道；run_one 每 5 秒边跑边收；修 collect_flags 漏 import json 的宽 except 静默 bug。 | e1-02 用 tick 模式 235 秒收工并提交。 |
| 54a0244 | 2026-11-20 | 多 flag 题拿一个就停会丢分；连续事实触发多次规划；排队任务被误标 failed。 | goal 改为去重 flag 数 >= flag_count；reason 触发加 30 秒去抖；排队未起跑标 cancelled；Jaccard/合并 detail/时间分档暂缓记录。 | 多 flag、触发去抖、取消态修复。 |
| 4540aaf | 2026-11-20 | 台账只显示剩余时间，规划者看不到进展，导致重复派发。 | 台账展示事实内容/产出数/最近产出/运行时长/失败原因；规划者加 priority/cancel/raise；按优先级+created 派发；最多 2 条 P1。 | 针对 a-05 的 28 任务/17 pending/5 组重复改进了调度依据。 |
| c3ec8a5 | 2026-11-20 | 方向优先级没有规则，操作级耗时无法复盘。 | policy/rules.yaml 规则带 evidence/examples，冲突取最严；review.py/retro.py；trace tool 事件加 seconds。 | 可做操作级复盘；a-05 数据发现主要浪费在 shell 读文件而不是大字典。 |
| 1a80e03 | 2026-11-20 | 黑板/trace 没有人类可读的解题报告。 | writeup.py 每轮生成 WRITEUP.md（结果/关键链/时间分布/弯路/台账）；rules v2 把 fallback 判据改成用了扫描工具就压，依据请求数实测。 | 每轮结束自动生成报告。 |
| 79bbf78 | 2026-11-20 | 达成后进程还等多 7 分半（ThreadPoolExecutor __exit__ shutdown(wait=True)）。 | 不用 with 管理线程池，改 shutdown(wait=False,cancel_futures=True)；加 stop_event，agent 每步检查后自收尾；加回归测试。 | 最小复现 91 秒降到 5 秒；新增早停回归测试。 |
| 5f1b743 | 2026-11-23 | 代码执行结果没有验证者；产出归属有 bug；提示词不可观测。 | 新增 verify.py 代码验证者、修复产出归属、增加 promptlog/prompts 与 prompts.html 视图、补测试。（提交无正文，按改动文件补记） | 验证、归属修复和提示词观测接入（无更细结果记录）。 |
| 220eef7 | 2026-12-16 | 主线工作树大量改动未提交；真实靶机产物/flag 被 git 跟踪。 | snapshot 纳入未提交主线与新文件；补 .gitignore 排除运行产物/情报；脱敏 test_web_enum 样例；移除已跟踪 flag/扫描产物。 | 形成可交接的 2026-12-16 snapshot tag。 |
| b5c64fc | 2026-12-18 | 五靶实验与 capricorn-live 推理树改动未提交；实验/前端/数据坑没有统一记录。 | 提交推理树、API、runner、bench 脚本和测试；补充实验与前端记录；见下方详细补记和 IMPLEMENTATION_LOG 2026-12-18。 | 已本地提交；完成代码、页面、文档；设计 P7 已记录待实现。 |

> 说明：`5f1b743` 提交无正文、`220eef7` 是交接 snapshot，历史细节只能按文件/改动补记；`IMPLEMENTATION_LOG.md` 中 2026-12-13/14 的 Graph/Hypothesis/Gateway 实验记录仍然有效，本表不重复展开。
