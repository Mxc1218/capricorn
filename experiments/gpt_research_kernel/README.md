# research_kernel · 未知环境研究内核

这是一个单独的可执行实验。运行时只依赖 Python 3.10+ 标准库。没有 MachineLab 依赖、不接大模型，不需要网络服务。

## 验收

在同时包含 research_kernel 和 tests 的目录执行。未安装 pytest 时先运行 `python -m pip install -r requirements-dev.txt`，也可以使用独立虚拟环境。

~~~bash
python -m pytest tests
python -m research_kernel.cli --demo
~~~

可选示例。trace 文件使用新文件名，避免覆盖已有记录。--window 的单位是每次交给 Agent 的事实数。--budget 是可收费的环境动作总数，内部推断不收费。

~~~bash
python -m research_kernel.cli --demo --seed 1 --window 2 --trace run.json
python -m research_kernel.cli --demo --seed 2 --agents 1
python -m research_kernel.cli --demo --budget 3
~~~

退出码 0 表示已确认目标，1 表示未确认，2 表示参数错误。预算不足只报告 inconclusive。默认 seed 0 在本次测试中先出现同标记的两个候选，一把试用失败，另一把成功。读取门后的封存物才算确认目标；打开门本身不算成功。不同 seed 的探索次序可能不同。

## 知识边界

运行前已知的内容为初始观察动作 look、动作回执协议、设施公开提供的动作 offers、语义谓词以及 mark 与 requires 相等可提出试用假设的通用规则。相等只说明值得尝试。初始实体、拓扑、可用入口、需要哪个标记、哪个物件能生效、隐藏目标均未知。环境内部预设世界并用 seed 生成不透明标识，内核只调用 step(intent, version)。不从运行时对象读取环境内部字段。这里做的是协议级隔离，未使用独立进程沙箱。

| 文件 | 责任 |
| --- | --- |
| models.py | Observation、Fact、Question、Hypothesis、Action 和相关值对象 |
| store.py | 不可变原始观察、时序事实、派生依赖、失效事件、历史查询 |
| question_graph.py | 父子关系、图合并、防环、剪枝、挂起、重开、预算 |
| context_builder.py | 当前事实筛选、跨实体联结、反证和覆盖统计 |
| generic_agent.py | 同一类 Agent 发现入口、提出候选、选择动作和请求目标验证 |
| verifier.py | 五字段投影与无状态三值验证 |
| fake_environment.py | 盒子、标记物、门与隐藏目标的仿真 |
| runtime.py、cli.py | 顺序调度、版本核对、问题生长、回执处理、导出 |

## 运行协议

1. 初始有目标问题和一次 look 的任务。问题图与世界图分开，前者可有待查事项，后者没有事实。
2. 环境回执包含 Action 和原始 JSON 字符串。facts 是字符串三元组的列表。变化依赖 action.changes 中的 (实体, 谓词) 槽。只在发生变化时增加世界版本。每次观察均有单调增长的 tick。每个动作价格为 1。
3. WorldStore.record 先校验回执再追加观察。当前事实由追加记录与失效事件计算，原文保留。一个旧回执可以部分过期。依赖旧前提的派生事实会沿依赖链传递失效。current(at=版本) 可查看指定世界版本下的事实。只读动作可能属于同一版本，按 tick 可区分先后。
4. 观察到新入口时建立未解释观察问题；发现锁定状态时挂起未决问题；跨分支匹配产生多项假设、冲突问题与验证动作；预测失败则重新打开问题。合并重连父子并归档旧节点，不允许合并祖先与后代。问题变化以不可变快照追加。运行时自由度影响分支优先级，预算另有全局上限。
5. 每次调用只传挑选后的事实。contexts 中的 selected 列出事实编号和选择理由，coverage 列出当前可用数、选中比例、历史累计读过多少、分支、联结编号及各理由的数量。理由可重叠。来源历史可在 observations 里回查。验证失败后可对未同时进入窗口的匹配项做分批联结。
6. project 在验证器外挑选与主张、前提、预测和否决条件有关的当前直接观察，包括提案者未列出的反证。Verifier 只拿 claim、support、assumptions、predictions 和 kill_criteria。它没有环境、助手身份、原假设分数或可写历史。满足显式否决条件立即 refuted；主张、各前提和预测均有观察支持时 supported；否则 inconclusive。过期依据不用于新验证，派生推论不能自证。

## 实验范围

本版使用规则 Agent 和结构化感知，不训练模型，不学习谓词含义。多名同构 Agent 轮流提交动作，避免共享状态写冲突。这不是并发性能测试。覆盖率计算基于已发现的有效事实，不能计算未知世界中全部线索的覆盖率。默认 trace 保留每次上下文和问题快照以便复查，没有自动续跑。无需使用旧项目或修改其配置。
