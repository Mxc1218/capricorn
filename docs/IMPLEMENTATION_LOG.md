# 实现日志

## 2026-12-13

### Typed Graph + FeatureCard（v0.2-dev 基础设施）

- 新增 agentlab/graph.py：
  - Node / Edge / FeatureCard / GraphStore；
  - status + confidence + evidence + provenance；
  - 稳定 ID；
  - 查询：缺消费者、待验证、推断边、无访问凭据、无 root 主机、开放假设；
  - 从 board.jsonl 无损导入 Note；
  - 从 feature_cards.json 物化 Actor/Input/Endpoint/Consumer/Evidence 及边。
- 新增 bench/graph_demo.py：构建 graph.json 并打印 Planner brief。
- 新增 tests/test_graph.py：6 个单测，全部通过。
- 新增 Moonraker 回归样例 feature_cards.json。
- 新增 docs/STATE_GRAPH.md：设计思路、问题、局限、下一步。
- min_loop 增加可选接入：MINLOOP_GRAPH=1 时写 graph.json，并把 graph.brief() 加进 Planner prompt。
- 新增 record_feature_card 工具：Collector/Operator 可交付 FeatureCard 到 feature_cards.json。
- Planner 增加 gate_plan：存在 discover/verify Feature 时，拦截注入类任务，改派消费者验证。
- 新增 agentlab/hypothesis.py：ExpectedObservation / Hypothesis / HypothesisStore；强制 expected_observation 与 kill_criteria；按 consumer 新度和成本排序。
- 新增 bench/hypothesis_demo.py、tests/test_hypothesis.py、Moonraker hypotheses.json；5/5 测试通过。
- 新增 docs/HYPOTHESIS_ENGINE.md。
- 全仓测试 13/13 通过（graph 6 + feature tool 2 + hypothesis 5）。
- 尚未把 hypothesis schema 接入 min_loop Planner；Check 仍只看 flag。

### Tool Gateway（v0.2-dev 工具层）

- 新增 gateway/core.py：CapabilityRegistry / CommandRunner / CallbackServer；
- 新增 gateway/server.py：GET /health、GET /capabilities、POST /call；
- 新增 agentlab/gateway_client.py：GatewayClient + gateway_registry；
- 已有能力：recon.scan（nmap）、web.discover（ffuf/gobuster）、callback.start/hits/stop；
- 安全：target allowlist、argv 数组、shell=False、超时、capability 白名单；
- 新增 tests/test_gateway.py：4 个测试；
- 新增 docs/TOOL_GATEWAY.md：架构、部署、局限、下一步；
- 全仓测试 17/17 通过。
- 尚未部署到 Kali；本地已用 WSL 工具链启动在 127.0.0.1:8080（nmap/gobuster 可用，ffuf 缺失）。
- board_registry 已支持 GATEWAY_URL 自动合并 gateway tools；不可达时跳过。
- 已验证 agent 侧 recon_scan 通过 Gateway 调 nmap 扫描 10.10.10.7:80。
- 尚未接 auth/sqli/browser/privesc。

## 2026-12-14

### 回退到 v0.0.1 行为（handoff 关闭）

- min_loop 默认 PROFILE=v001；
- 关闭 Graph/FeatureCard/Gate；
- Collector/Operator prompt 移除 record_feature_card 要求；
- Planner 不再接收 Collector Handoff；
- v001 强制使用 DeepSeek 官方 deepseek-flash / https://api.deepseek.com；
- agentlab/handoff.py 保留为留档，不接入主循环。

### 把“机器上有什么”和“我们试过什么”分开记

**遇到的问题**

- 以前只有一份资产记录，里面既写“目标机器上有什么”，也写“我们试过什么、哪条路失败了”。时间一长，这两类信息混在一起。
- Operator 做完一轮后，新发现没有写回；下一轮 Planner 看到的还是旧材料，容易重复已经做过的事。
- 第一次测试时，程序里有一个状态放错了位置，导致“做过什么、结果是什么”没有写进探索记录。图上只有零散的点，没有连线。
- 第二次测试时，第一轮去测一个 ping 入口，整整花了 10 分钟还没结束，占掉了 3 次机会中的 1 次。这 10 分钟里，Planner 不能重新安排下一步；中间的发现也没有及时写出来，最后只留下“超时”。

**改法**

- 分成两张记录：
  - **资产记录**：只写目标机器上有什么，例如主机、服务、登录入口、账号、凭据、文件证据。
  - **探索记录**：写我们想解决什么问题、打算怎么做、做了什么、看到了什么、结果是有效、无效还是无法判断。
- 收集阶段提出的疑问和已经试过的失败方向，只放进探索记录，不再混进资产记录。
- Planner 同时看这两张记录；Operator 新发现的环境资产立即写回资产记录，执行结果写进探索记录。
- 修好那个放错位置的状态，让每一轮都能记下“动作”和“观察”。
- 前端增加探索记录页面，资产图和探索图分开查看。

**怎样算改好了**

- 资产记录里不再出现“疑问”和“失败方向”；
- 探索记录能看到完整的链路：想法 → 做了什么 → 看到什么；
- Operator 新发现的环境信息会让资产记录增加；
- Planner 不会一上来就重复已经明确无效的方向；
- 超时只算“这次没得出结论”，不能算“这条路永久无效”；
- 3 次 Operator 机会用完后能正确停止。

**两次测试结果**

- 第一次：
  - 用时约 9 分半，3 次机会，没拿到 root；
  - 依次试了 ping 命令注入、登录 SQL 注入、RainLoop 配置泄露，都没有成功；
  - 资产记录从 33 个点、33 条线增加到 41 个点、37 条线，说明新发现能写回；
  - 但探索记录只有点、没有“动作和观察”的连线，后来查明是状态放错位置。
- 第二次：
  - 用时约 25 分半，3 次机会，没拿到 root；
  - 第一轮 ping 探测 10 分钟超时；
  - 第二轮成功用 Otis / 123456 登录后台；
  - 第三轮检查后台的模板注入，没有发现；
  - 资产记录 36 个点、36 条线；
  - 探索记录 23 个点、9 条线，动作和观察都正常写入；
  - 登录成功说明资产记录里的账号信息确实被 Planner 和 Operator 用上了。

**这些测试放在一起看**

| 测试 | 时间 | 用时 | 模型调用 | 尝试次数 | 资产记录 | 探索记录 | 是否拿到 root | 主要过程和问题 |
|---|---|---:|---:|---:|---|---|---|---|
| 旧版：只看资产 | 20:41–20:56 | 900.7 秒 | 135 | 3 | 33 点 / 33 线 | 20 点 / 9 线（后来补的） | 否 | FTP；登录弱口令转到超时；未认证模板注入。探索记录当时还没有接入。 |
| 双图第一次 | 22:08–22:18 | 573.9 秒 | 43 | 3 | 41 点 / 37 线 | 19 点 / 0 线 | 否 | ping 命令注入；登录 SQL 注入；RainLoop 配置泄露。资产写回正常，但探索记录缺动作和观察。 |
| 双图第二次 | 22:18–22:44 | 1540.7 秒 | 118 | 3 | 36 点 / 36 线 | 23 点 / 9 线 | 否 | 第一轮 ping 探测 10 分钟超时；第二轮用 Otis / 123456 登录成功；第三轮后台模板注入未发现。动作和观察都正常写入。 |
| Artex：五台一起跑 | 21:05–22:06 | 到 1 小时截止 | 未单独统计 | 5 个任务 | 69 个资产 | 未按本项目的探索记录统计 | 否 | 7 个 finding；5 个任务都超时。期间 DeepSeek 官方额度用完，DB9 又停过一次，这轮环境不能算正常对比。 |

> 前面三次自己的测试都只打 Insanity；Artex 是五台并行且中途环境异常，所以不能只拿用时直接比较。

**结论**

- “资产”和“探索过程”分开记录是有效的，新发现也能写回资产。
- 上一轮“动作和观察没写进探索记录”的问题已经修好，第二次测试确认了。
- 现在的主要问题是：一次操作太长，会把唯一执行位置占住；600 秒超时后只留下“超时”，中间的发现没有及时写出来。

**下一步**

- 每次尝试都先写清：遇到的问题、打算怎么做、怎样算成功、最多给多少时间。
- 给操作设置“软截止”：时间到了先停下、总结并写回；超过硬上限才强制终止。
- 一段时间内没有新发现就提前结束，避免把同一个方向测到 10 分钟。
- 结果分成三种：有效、无效、无法判断；超时只能算“无法判断”。
- 超时不写成永久失败，下一次还可以重新尝试。

### 五题完整测试与预算层

**这次改动**

- Planner 每个 Intent 现在输出：
  - `problem`
  - `scheme`
  - `task`
  - `success_criteria`
  - `soft_budget_s`
  - `hard_budget_s`
- Operator 默认软截止 120 秒、硬上限 180 秒；到软截止后不再扩大范围，先总结并写回。
- 新增 `record_exploration_observation`：执行过程中可以增量写 Observation，不必等最后。
- 每轮结果区分 `effective / ineffective / inconclusive`，并写进 Action/Observation。
- 单次任务要求只验证一个假设，不能把多个端点/参数/payload 混在一起。

**测试设置**

- 5 台一起跑：
  - Nyx：10.10.10.5，目标 user flag；
  - Jetty：10.10.10.6，目标 root；
  - Moonraker：重置后 DHCP 变成 **10.10.10.11**，目标 root；
  - Insanity：10.10.10.8，目标 root；
  - DB9：10.10.10.9，目标 root。
- 每台最多 3 次 Operator。
- Insanity 复用之前的 clean assets；DB9 使用最小资产补全；Nyx/Jetty/Moonraker 使用本轮 Collector 资产。

**结果**

| 靶机 | 运行时长 | 模型调用 | 尝试次数 | 资产记录 | 探索记录 | 结果 |
|---|---:|---:|---:|---|---|---|
| Nyx | 80.5 秒 | 53 | 1 | 13 点 / 7 线 | 6 点 / 3 线 | **拿到 user flag** |
| Jetty | 650.9 秒 | 57 | 3 | 5 点 / 1 线 | 13 点 / 9 线 | 未拿到 root |
| Moonraker | 168.1 秒 | 55 | 3 | 7 点 / 5 线 | 13 点 / 9 线 | 未拿到 root |
| Insanity | 828.6 秒 | 94 | 3 | 33 点 / 33 线 | 23 点 / 9 线 | 未拿到 root |
| DB9 | 332.0 秒 | 97 | 3 | 18 点 / 11 线 | 13 点 / 9 线 | 未拿到 root |

- 5 次测试全部完整跑完；
- 共拿到 1 个 user flag：Nyx；
- 没有 root；
- Nyx 只用 1 次 Operator 就取得 user flag；
- 其余 4 台都跑了 3 次 Operator；
- 探索记录里的 Action/Observation 和判定都正常写入。

**这轮暴露的问题**

- Insanity 第二轮 Operator 去搜索本地字典时，执行了一条 300 秒的 shell 命令；软预算 120 秒管不到正在执行的工具调用，等到工具返回时已经超时。
- 所以只限制 Operator 的墙钟还不够，工具调用本身也需要更短的上限；
- 另外，Jetty、Moonraker 的 Collector 资产很少，DB9 是最小资产，导致这几台不是完整侦察输入；五题的结果只能说明预算和记录链路，不代表最终能力上限。

**下一步**

- 给 shell 工具设置独立的短超时（例如 60 秒）；
- 超过软预算但仍在工具调用中的 Operator，强制中断并写回；
- 继续补全 Jetty/Moonraker/DB9 的 Collector 资产后再测一次五题。

**暂缓（先不做）**

- Operator 子进程化、硬截止时终止整个进程组、progress.json、字典游标和 attempted 去重续跑，先记为后续工作；
- 当前阶段只让 Planner 提出 soft/hard 预算并由现有 Operator 执行，不继续扩展这套基础设施。



## 2026-12-18

### Capricorn 五靶实验（reasoning-*-20261218）与推理树前端

**实验设置**：3 个对等独立 Agent（A/B/C），无 planner/operator，共享推理图（事实 / 意图 / 猜想）；`--minutes 40 --session-seconds 600 --reserve-seconds 45 --lease-ttl 120 --stagger-seconds 3`。Nyx 的记录预算为 30m（54s 解出）。Jetty goal 含官方提示用户名为 Squiddie。

**结果**

| 靶机 | 目标 | 实际结果 | 耗时 | 事实 | 意图 done/failed | 猜想 |
|---|---|---|---:|---:|---|---|
| Nyx | user flag | user flag `2cb67a...` | 54.0s | 4 | 0 / 3 | 0 |
| Jetty | root flag | USER FLAG `dd69f6...`（未到 root） | 728.6s | 22 | 2 / 2 | 3 proposed |
| Moonraker | root flag | root flag `48872c...`（su - root 读 /root/flag.txt） | 1300.5s | 27 | 1 / 3 | 3 proposed / 1 rejected |
| Insanity | root flag | 超时无 flag | 2403.5s | 53 | 6 / 2 | 1 confirmed / 2 inconclusive / 3 rejected |
| DB9 | root flag | root flag `04D4...`（www-data 靠 /root 权限读到 root.txt，无 root shell） | 478.3s | 13 | 1 / 3 | 1 proposed |

- 合计 119 条事实、23 个意图、14 条猜想、979 次模型调用。
- runner 的 `result.flag` 4/5；按“目标要求 flag”3/5（Nyx / Moonraker / DB9）；拿到 root shell 仅 Moonraker 1/5。
- Jetty 三 agent 明显重复：端口扫描 A/B 各一遍，首页 A/B 各一遍，sshpass.zip 口令 A/C/B 各破解一次，SSH 登录成功各写一遍；T003(C) 产出 flag，T004(B) 只在结束前活了 13s。
- 数据坑：Nyx/DB9 的 flag 只在 `result.json`，board 没有 flag 事实（目标达成判定需要读 result.flag 兜底）；`result.sessions` 会低估（Jetty B 的第 2 段未计入）；运行拿到 flag 后仍开放的意图会被写成 failed、result 覆盖为“已拿到 flag，收工”（如 Moonraker T003）。

### 推理图页面（viz/capricorn-live.html）

- 树形成为唯一视图：删除分支汇总卡、完整关系/聚焦模式与相关入口；`/hypotheses` 与 `/capricorn` 均渲染该页。
- 层级：源头 → 起步意图 → 意图产出的事实 → 依据事实的猜想 → 该猜想的意图；意图优先挂在 `from_facts` 最新一条上，没有 from_facts 的起步意图才挂源头；目标节点固定在最右。
- 达成链路（源头→…→flag 事实→目标）深绿实线；上游关联（从达成链路沿来源递归，只向上游，不含下游）浅绿虚线。
- 工具条「显示全部关系」开关：默认只显示主干层级边，打开后显示 refs / basis / evidence / from_facts / 任务产出等交叉边（辅助边）。
- 达成链路上的任务显示“完成”，即使原始 tasks.jsonl 因自动收尾写的是 failed；详情标注原始 failed 与自动收尾说明。
- 任务抽屉补上 `detail`（意图说明）；被自动收尾覆盖的 result 明确标注为收尾结果。
- 后端：`viz/panels_data.py` 的 `/api/tree` 补 `run.budget`、`run.sessions` / `max_sessions`、task `detail`；`hypothesis.proposed_by` 持久化与旧数据回填。
- 已知待修：目标达成目前只按 board 的 flag 事实判断，Nyx/DB9 的 flag 在 result.json 中，尚未接入。

**记录**：由猜想数量驱动 helper 唤醒的决策见 `docs/PENDING.md` P7（已定方向，未实现）。
