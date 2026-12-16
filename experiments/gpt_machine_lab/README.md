# MachineLab 1.0 · 多智能体机器故障诊断

先打开「开始使用.html」阅读样例。Windows 双击「启动诊断.cmd」。命令行在本目录执行，要求 Python 3.10+ 和支持 SQLite FTS5 的 Python 构建。基础诊断使用标准库。本机资源采样另需 psutil，本机模型模式另需 Ollama 与已安装的模型。缺少模型不影响基础诊断。

## 入口

~~~powershell
python -B main.py
python -B main.py --case line
python -B main.py --case line --model qwen3:0.6b
python -B windows.py
python -B signals.py
python -B loglab.py --model qwen3:0.6b
python -B main.py --live
python -B -m unittest -v
~~~

运行目录在 runs 下，按时间命名。report.html 是离线查看页，result.json 是完整的结构化结果。SQLite 的 session.db 或 free.db 保存可恢复的任务。文件在本地明文存放，分享前请检查。模型模式只把选中的片段发给本机 Ollama。导入前应去掉日志中的真实身份、机密与无关信息。没有远程模型、远程机器控制、任意命令执行或自动修复模块。

## 我有自己的数据

### 普通日志，事先不知道有哪些原因

~~~powershell
python -B loglab.py --log "设备日志.txt" --goal "为什么作业变慢，有哪些反例？" --rounds 4 --budget 14 --workers 4
~~~

UTF-8 每行一条。助手依次独立定位、探索、质疑和关联。它们保存各自的判断和引用，通过检索把下一问交给后续轮次。最后另做一次二读。预算为模型请求次数，与结构化诊断的行动单位分开。模型生成不可用的问题时会标出“策略补位”。小模型可能只复述记录、遗漏因果关系、误解指标或提出无关问题。引用存在性和部分数值方向检查无法保证推断成立。

前缀、错字或别称会影响召回。retrieval.py 使用 FTS5、中文双字片段、词与概念的稀疏向量、余弦相似度和局部查询扩展。没有下载稠密向量模型。检索结果限长，报告里能看到助手拿到的片段，完整日志在原文件与索引内。示例使用 data/machine.txt。

### 指标表，没有因果图

~~~powershell
python -B signals.py --csv "metrics.csv" --target latency_ms --baseline 6 --level 4
~~~

格式参考 data/metrics.csv，第一列 time 采用升序等间距 ISO 时间，其余列为数值，缺测留空。前 6 行默认代表正常期，请改为你实际确认的正常采样点数。程序用该段中位数作为中心，以 1.4826 倍绝对中位差、基线绝对值的 3% 和极小下限三者的最大值作为尺度。连续两点目标向上偏离指定倍数时才开始比较。其他指标比较双向偏离、起点和异常重合度。排序属于启发式，滞后、共同驱动和季节变化都可能误导判断。本模式只提供下一步检查线索。

### 能提供故障结构和已归一化的观测

~~~powershell
python -B windows.py --graph data/server.json --log data/windows.jsonl
python -B main.py --graph data/server.json --log data/single.jsonl --budget 70
python -B main.py --graph data/line.json --scenario data/line.sealed.json
~~~

- 在 data/server.json 中定义 title、goal、nodes 和 max_faults。节点包含唯一 id、label、area，可选 parents、gate、error、cost 和 hidden。没有 parents 的节点是候选原因。gate 默认 any，也能用 all。hidden=true 表示没有可直接查询的来源。图必须无环。默认误差概率为 0.04，允许 [0.001,0.5)；成本为正整数。
- 每份 JSONL 的每行至少包含 key（节点 id）、value（布尔异常或 null）、source（独立测量来源）、instant（采样时间）、raw（原文）。同一窗口同一 key 和 source 的重复行不重复计权，保留第一次。不要把同一份资料的转述标成独立来源。
- 多窗口额外提供可按字典序排序的 window，如完整 ISO 时间或零补齐的 HH:mm。windows.py 各窗口单独运行并汇总。main.py 会拒绝混合窗口。每个窗口内暂假设状态近似不变。若混在同一窗口，结果可能出错。
- --scenario 只供仿真环境使用，包含 roots、flip 和 lost。后两者为“节点:第几次读取”的数组。仿真适配器按需返回单个读数。推断器只看公开图和已付费读数。封存采用代码分层，没有进程隔离或防篡改保证。
- --library 可附加背景 TXT，每行一条。只给选题助手做检索，不会把背景文字直接算作正式测量。--context 限制助手材料字符数，不含固定提示和候选项。
- 新环境实现 environment.py 中的 read(key,attempt,blocked) 协议，返回 value、source、instant、raw。真实适配器必须设 experiment=False，仅在适配器中实现认可的只读指标，不能将模型文本当成指令。没有统一的外部系统协议，需要按照数据来源接入。为了避免真实副作用，仿真对照仅调用隔离副本。

## 恢复、重评和撤回

~~~powershell
python -B main.py --steps 2
python -B main.py --resume "runs/上一步的目录名"
python -B main.py --resume "runs/同一个目录名" --retract E1 --add-budget 15
python -B loglab.py --steps 1
python -B loglab.py --resume "runs/上一步的自由文本目录名"
~~~

结构化模式逐轮提交 SQLite 事务。重启时带上原来的 --case 或 --graph、--log、--scenario、--library 参数，内容指纹必须匹配。使用原预算、并行度等配置，--add-budget 显式追加额度。自由日志续跑需保留相同输入、目标、模型和轮次设置。断在轮次内部时，该轮的只读请求可能重新进行。不要并发恢复同一个目录。

--retract 只撤销基线测量在后续判断中的效力，原文与历史版本仍保留。任何依赖该测量的当前推断失效，另有完整独立支持的判断保留。系统重新计算竞争解释并在剩余预算内重查。已撤回来源无法凭空补回，必要时采集新材料。对照结果只属于对应仿真版本。程序没有宣称支持任意外部写入的恰好一次执行或回滚。

## 实现与边界

| 文件 | 职责 |
|---|---|
| main.py、launcher.py | 任务入口、参数、输入指纹与恢复 |
| office.py | 动态问题、父证据、优先级、去重、协调费用、确定性复核与对照 |
| agents.py | 角色化选题、上下文隔离、局部假设与工作记忆、本机模型调用 |
| causal.py | 有限因果图、多故障枚举、权重、预测、信息增益与矛盾检查 |
| environment.py、scenarios.py | 隔离仿真、观测重放和只读采样 |
| memory.py、retrieval.py | 依赖撤销、SQLite 记录和文本检索 |
| loglab.py、signals.py、windows.py | 开放提问、数值时序比较和分窗分析 |
| report.py、test_machine.py | 证据回看和自动验收 |
| benchmark.py、stress.py | 多策略对照与检索规模实验 |

默认 --budget 70，讨论每轮 1、读取按节点成本、复核 1、每组仿真对照 2。最多 --workers 4 名分别做鉴别、探索、反证和关联的助手，按当前缺口动态启用，每轮并行提案，再由程序选择最多 --batch 3 个不同项目。每项读取默认最多 --samples 4 次。按信息增益、覆盖缺口、冲突和成本选题，每四轮或停滞时额外关注盲区。模型只能建议，不可越过预算。未启用模型时用代码策略独立提案。助手状态以角色为单位保存，不是无限递归创建子进程。

结构化模式对每组根因按 prior_odds 的故障数次幂赋予相对先验，默认 prior_odds 为 0.12。每条独立二值测量按节点匹配概率或误差概率更新权重，缺测忽略。按预测测量熵减去误差熵估计信息增益。默认最多同时两个根因，可配到四个，组合数限制 20,000。候选必须通过权重、关键链路观测、独立来源、反例和对照检查。二值边、已知门逻辑、窗口稳定、条件独立和误差设定都是建模假设。权重并非真实世界准确率。图外原因无法被自动确证。对比“同时移除候选原因”以及“改变一个条件”的症状，仅为当前仿真提供检验，不能代替真实对照。

--live 只给当前 CPU、内存和系统卷聚合值，不记录个人文件、进程、网络或账号。阈值为演示值，不能用作设备故障定论。真实日志不做任何写入。当前没有自动推断任意设备完整因果图或自动修复的能力。

## 复现实验

~~~powershell
python -B benchmark.py --count 100 --seed 1971 --out check100.json
python -B stress.py --seed 823 --lines 30000
~~~

比较输出采用新文件名，防止覆盖。两种离线策略共享相同预算、故障、误报和缺测设置，分别为单助手与最多四助手。批量行动会分摊讨论成本，无法从差异分离出纯协作收益。examples/pairs.json 保留逐案数据。规模测试含独立的检索验收及结构化诊断，二者分别计分，107 万字背景不代表模型读完了整库。只统计了字符，未统计模型 token。examples/text 展示小模型复核失败被拦下的真实限制。
