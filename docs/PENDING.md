# 未采纳的方案与待决问题

> 记录"想过但没做"的东西和原因。比记录"做了什么"更重要——
> 因为三个月后会想不起来为什么不那么做，然后重新踩一遍。

## P1. 规划者台账：显示"做到哪一步"（部分采纳，暂缓）

**现象（2026-11-20，e1-04）**

```
t003  登录认证与注入测试      done   36s   产出 2 条事实
t005  登录表单注入与认证绕测试  failed  0s   （从未起跑）
t004  页面源码与静态资源泄露分析 failed  0s   （从未起跑）
t006  登录页源码与静态资源分析  failed  0s   （从未起跑）
```

规划者会对"半成功"的方向**生成细化变体**（t003→t005、t004→t006）。
这不是瞎重复，是"上一次没做完，想带着更具体的指令重来"。

**原本的提案**

1. 台账里依据事实显示内容（不只是 id）
2. 算依据事实的 Jaccard 重叠度，给个提示
3. prompt 要求"必须说明与已有方向的区别"

**为什么没做**

- **Jaccard 提示没有意义**：同一批事实可以撑不同角度（f001 是登录表单，可派 SQLi/弱口令/CSRF），
  重叠度高不代表方向重复。用户原话："依据重叠，并不代表什么吧"。
- **prompt 硬要求**会增加模型工作量，效果存疑。
- 更根本的：问题的成因不是"没看清台账"，而是"重试被实现成了新建任务"。

**更可行的方向（待验证）**

- 台账里失败方向的 result 不再截断 100 字，把"做到哪、卡在哪"摊开
- planner 写 `retry_of: t003` → 新任务**注入上一次的结果摘要**（不合并 detail）
- 同一重试链最多 2 次，超了拒绝派发，强制换攻击面

**为什么暂缓**：

用户判断"加强原任务会让协作熵增大"——这是对的：
1. worker 的 brief 越叠越长，抓不住重点
2. 两次指令可能互相矛盾（"手工测"和"用 sqlmap"打架）
3. 复盘读不懂，一条任务的历史变成大杂烩

所以方向改成"独立任务 + 注入上下文"，但**还没验证**这样是否真的减少变体。
需要先有 a/b 系列的数据（e 系列太简单，不触发变体）。

## P2. 时间分档（probe_timeout）—— 等 b 系列验证后再迁

Cairn 的实现（`dispatcher/config.py` ExploreTaskConfig）：

```
第 1 档  从没产出过        → probe_timeout（短 Q 试探，如 300 秒）
第 2 档  已产出过 fact     → timeout（大 Q，复杂任务不被切碎）
第 3 档  零产出且超时耗尽   → 结案，不再派发
```

**为什么好**：方向存活中位 153 秒、p90 817 秒，方差极大，固定档位对一部分必然错得离谱。

**为什么暂缓**：升档会触发"关容器重开"，靶场地址会变、黑板要迁移。
那是个独立工程，要等 b 系列验证完（b 系列才需要长时间片）。

## P3. 覆盖标签去重（已否决）

最初提的：planner 给每条方向打 coverage 标签，代码按标签去重。

**否决理由**：
- LLM 打标签不一致（"登录绕过"可能写成 auth-bypass / login / sqli-login）
- **误合并的方向找不回来**，那片攻击面就没人管了；而漏合并只是浪费一个槽
- 代价不对称 ⇒ 宁可漏合并，不可误合并
## P4. 授权白名单的边界（明确不做"沙箱"）

**现状**：`policy.py` 只看 `run_shell` 的 command 字符串里有没有
"域名形态"或"IPv4 形态"的目标，白名单外就拒绝。够挡住"随手换个 IP 打"，
但下面这些它**挡不住**：

- 把地址写进脚本文件再执行（命令里只有 `bash x.sh`）
- `nmap 10.0.0.0/24` 这种网段（正则只认完整 IP，认不出 /24 的含义）
- 工具自己读配置文件里的目标（sqlmap -r request.txt）
- DNS 名字解析到未授权 IP

**为什么不再往前做**：要在这一层做全，就得做流量侧拦截（Cairn 的 `--internal`
网络、iptables、代理白名单），那是另一个工程，而且本项目现在跑在 WSL 里、
没有容器网络可用。**真正的兜底是靶场网络本身**，这一层只保证"最常见的误打"不发生。

**验证方式**：等有 DVWA 那种多目标靶场，跑一次"故意写未授权地址"的题，
看它是拒绝还是绕过去 —— 不实测不许在文档里写"能防住"。

## P5. 方向分档（probe_seconds）要不要开

Cairn 的分档判据已搬过来（`_slice_seconds` / `_chain_earned_full`），
但默认 `--probe-seconds 0`（关）。**理由**：开与不开哪个强，只能靠 A/B。

需要的数据：同一批 e 系列，`0` vs `120` 各跑一次，比解出率、平均 token、
"方向数 / 事实数"。样本至少 5 题再下结论（单题不调规则，见 rules.yaml 第 8 条）。

**已知风险**：agentlab 的重试是"新建任务"，标题归一只是近似 ——
如果 planner 给同一个方向换个说法（"LFI 读 flag" vs "路径遍历取 flag"），
`_chain_earned_full` 会把它当新方向、又给短片，出现"永远在试探"。
所以开之前先看一轮真实的标题分布。


## P6. 经验库：规则怎么才算"验证过"

**现状**（2026-12-09）：v2 把案例和规则分开；10 张卡里只有 a-05 提炼出 1 条候选规则，
其余 9 张是 case-only；全部 `status=unverified`，`inject=False`，默认不注入。

**未决**：
- 谁来把规则从 unverified 改成 validated？人工签字，还是独立样本自动跑？
- 独立样本从哪来：换一个靶场实例？换一个技术栈相同、实现不同的题？
- 规则误用的代价不对称：误判 supported 比漏判严重（和验证者那条一致），
  所以"验证"至少要包含一个**反例**（规则不该成立的样本）。
- 同题检索回自己只算"检索链路通过"，不能算规则验证 —— 这条要写进验收口径。

**暂缓**：检索算法（现在是标签 + 二元组）、policy 误判、是否注入规划者，都等这条走通再说。


## P7. 由猜想数量触发 agent 唤醒（平等版，已实现，待实验验证，2026-12-18）

**背景**：Jetty 三 agent 重复探索；用户提出：一开始只跑 1 个 agent，当它提出猜想意味着路径出现分支，按“一次完整 session 里提出的猜想数量”决定是否唤醒新 agent。**所有 agent 必须完全平等**：没有 lead/helper 之分，系统不给某 agent 绑定专属猜想。

**统计**（traces 里的 `graph_propose_hypothesis`，reasoning-*-20261218）：

| 项目 | A-s01 | B-s01 | C-s01 | 后续 session |
|---|---:|---:|---:|---|
| Nyx | 0 | 0 | 0 | — |
| Jetty | 2（h002,h003） | 1（h001） | 0 | s02 全 0 |
| Moonraker | 2（h001,h004） | 1（h002） | 1（h003） | s02 全 0 |
| Insanity | 1（h004） | 3（h001,h002,h003） | 0 | C-s02 1（h005）；B-s03 1（h006） |
| DB9 | 0 | 1（h001） | 0 | — |

- 共 30 个 agent-session；10 个 session 提过猜想，共 14 条；用户定义 **≥1 条新猜想即分叉**，所以阈值是 ≥1。

**实现（平等版，2026-12-18）**

- `agentlab/reasoning_agents.py` 新增 `--wake-on-hypothesis`（默认关闭，固定 3 agent 作为对照）：
  - 开始时只启动 A；主循环每 2s 检查新出现的未结猜想（proposed/running/inconclusive）；每出现一条新猜想就唤醒一个空闲的 B/C…，最多 `--agents` 个（默认 3）；
  - 被唤醒的 agent 与 A 使用**完全相同**的 prompt、工具、权限和身份（都叫 agent A/B/C），**不绑定指定猜想、不设 lead/helper**；
  - 新 agent 自己读共享图并自主认领未结/未认领的猜想或意图；去重仍依赖 `graph_claim_intent` 的认领/租约/一 agent 一 running 意图；
  - 只有当空闲名额存在时才唤醒；名额用完（达到上限）后不再唤醒；新猜想来源可以是任意 agent；
  - 记录 `agent_wakeups.jsonl`；result/run 写入 `agent_mode`、实际 `agents`、`max_agents`、`agent_wakeups`；启动脚本 `bench/run_moonraker_wake.sh`。
- 状态：代码已完成，py_compile + 既有测试通过；**尚未跑对照实验**（Moonraker 3000 服务在上一轮 RCE 后仍 closed，需要先重启/还原 VM）。
- 仍需验证：动态唤醒时机是否够早（现有猜想多在本轮末尾才 propose）；平等 agent 自主选题是否足够减少重复（需对照 Jetty/Moonraker 的重复事实率/时间/token）。

**首轮五靶实验（2026-12-18 23:21–00:01）**

- 配置：五靶各 40 分钟，`--wake-on-hypothesis`，无 hint，旧 run 已归档；Insanity 先回滚到 clean-before-agent。
- 唤醒：Nyx 无猜想→只 A（94.1s 拿到 user flag）；Jetty A→B（h001）；DB9 A→B（h001）；Moonraker A→B（h001）→C（B 的 h002）；Insanity A→B（h001）→C（h002）。三个 agent 身份/prompt 完全相同，没有 lead/helper，也没有绑定猜想。
- 结果：

| 靶机 | 结果 | 耗时 | agents | facts / intents / hyps |
|---|---|---:|---|---|
| Nyx | user flag | 94.1s | A | 2 / 1 / 0 |
| DB9 | **root flag** | 996.3s | A,B | 8 / 3 / 1 |
| Jetty | timeout | 2407.4s | A,B | 20 / 3 / 1 |
| Moonraker | timeout | 2414.4s | A,B,C | 35 / 4 / 4 |
| Insanity | timeout | 2411.7s | A,B,C | 32 / 3 / 4 |

- 观察：本轮唯一拿到 root flag 的是 DB9（不是最长线路）；线路更长的是 Moonraker（35 facts、3 agents、4 hyps）和 Insanity（32 facts、3 agents、4 hyps），但本轮均未拿到 root flag。
- 另外：Nyx/DB9 的 flag 仍是 `system_fallback` 检测（没有走 `graph_declare_goal` agent 声明）；动态唤醒本身按预期工作。


## P8. 系统预跑基础收集 + 资产图 + 去意图（已实现两阶段，2026-12-18）

**用户决定**：系统先跑一轮基础信息收集，生成资产图，然后交给 agent；agent 也可以继续收集。资产图单独一个页签。收集本身可以是一条普通猜想，不另立“收集类”。

**已实现（第一阶段）**

- `agentlab/assets.py`：`assets.jsonl` 资产图存储（节点 + 关系，按 kind+name 去重，refs 指向事实）；资产类型 host/service/url/webapp/identity/credential/file/note 等。
- `agentlab/preflight.py`：系统预跑，不耗模型 token；nmap 端口/服务扫描 + HTTP 标题/Server/robots；失败退回常见端口探测；写 `preflight.json/log`、事实（`produced_by=preflight`）和初始资产图；同一工作目录已跑过则不重复扫。
- `agentlab/reasoning_agents.py`：默认开启预跑（`--no-preflight` 可关，`--preflight-timeout`）；新增 agent 工具 `asset_read` / `asset_add` / `asset_link`；每段 prompt 带上资产图，并说明可继续收集；启动前 touch `tasks.jsonl` 让项目立即可见；run/result 带 preflight 摘要。
- 前端：新增独立页签/页面 `/assetgraph`（`viz/capricorn-assets.html`）；推理图导航加“资产图”；API `/api/assets?project=...`；显示主机→服务→入口层级、其它资产、关系和预跑状态。
- 测试：`tests/test_assets.py`（3 项，资产去重/关系/快照/nmap 解析）通过；既有目标校验 5/5、hypothesis 10/10 通过；预跑实测 DB9：14.6s，3 端口/1 Web，5 资产/4 关系，5 事实；资产页 headless 渲染正常。

**第二阶段（2026-12-18 已实现）：去掉意图，改成每轮一条猜想驱动**

- agent 端不再有意图：去掉 `graph_claim_intent` / `graph_close_intent` 工具；新增 `graph_claim_hypothesis(hid)`，一轮认领一条未结猜想（标 running、owner=agent）；改状态为非 running 即释放本轮。
- 事实的 `produced_by` 改为当前认领的猜想 id（hNNN），前端直接挂到猜想下；新 run 的 tasks 为空，不再画意图节点；旧 run 有 tasks 仍兼容展示。
- 猜想可以自由提、一次提多条；收集/侦察也写成普通猜想，不单独立类；提示词、CHECKPOINT/FINAL_CONCLUDE 全部改为猜想轮次表述。
- 工作工具门禁从“必须有未收尾意图”改为“必须认领了猜想”；预算最终仍保留 running 的猜想，不自动改写结论。
- 验证：新增 `tests/test_hypothesis_rounds.py` 2 项通过；total asset 3 + goal 5 + hypothesis 10 + round 2 = 20 项通过。短测 Nyx：46s 拿 user flag，5 facts/3 hyps/0 tasks，唤醒 B/C，事实 f005 produced_by=h002；树页 10 节点/0 意图节点，资产图页正常。


**补充（2026-12-18）：无预跑时的种子事实**

- 实测 `--no-preflight` 在没有任何事实时会死锁：猜想必须有 basis 事实，但 0 条事实 → 写不了猜想 → 无法认领 → run_shell 被拦；Nyx 172s 只 A、0 facts/0 hyps、无 flag。
- 修复：`--no-preflight` 时只写一条 `[seed]` 种子事实（目标/任务/授权范围，produced_by=seed），不做任何扫描；agent 用它作为 basis 写第一条收集类猜想。写 `preflight.json` 标记 source=seed-only/skipped=true。
- 复测 Nyx（无预跑+种子）：46s 拿 user flag，3 facts / 3 hyps / 0 tasks，B/C 由 h001/h002 唤醒；种子后事实 produced_by=h001。对比有预跑：预跑 9.55s + 46s，5 facts / 3 hyps，约 202k input；无预跑+种子约 196k input。


**回退（2026-12-19）**：用户决定回退到 `79582ed` 的“意图+猜想”版本；去意图/每轮猜想驱动、无预跑种子事实、前端未收尾状态等实验性改动撤回；`tests/test_hypothesis_rounds.py` 删除；系统预跑 + 资产图（第一阶段）保留。
