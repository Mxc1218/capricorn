# GPT Coding Task 01 — Research Model（独立模块）

## 目标

实现一个纯 Python 的研究数据结构模块，供后续多智能体、问题图、假设图和 TMS 使用。不要修改现有文件，不要联网，不要调用任何模型，不要包含任何目标/渗透逻辑。

## 交付文件

- 新增：`agentlab/research_model.py`
- 新增：`tests/test_research_model.py`

## 约束

- Python 3.10+；
- 只用标准库；
- 不依赖 `agentlab` 中已有的任何模块；
- 不执行 shell、不发 HTTP、不读其他项目文件；
- 所有对象可 JSON 序列化；
- 不使用 ORM，不接数据库；
- 数据结构必须支持追加式历史，不删除已有节点。

## 核心对象

### Node 通用字段

每个节点是 JSON 对象，至少包含：

```json
{
  "id": "string",
  "type": "Observation|Fact|Question|Hypothesis|Action",
  "label": "string",
  "status": "open|active|stale|resolved|rejected|inconclusive",
  "attributes": {},
  "evidence_ids": [],
  "state_version": "string",
  "created_at": "ISO8601 string",
  "updated_at": "ISO8601 string",
  "source_agent": "string"
}
```

### 五类节点的最低属性

- `Observation`：`source`、`raw_ref`、`payload`、`observed_at`、`tags`；
- `Fact`：`entity_type`、`entity_id`、`value`、`evidence_ids`；
- `Question`：`text`、`parent_id`、`reason`、`priority`、`exploration_freedom`、`budget`、`linked_hypotheses`；
- `Hypothesis`：`claim`、`support_ids`、`conflict_ids`、`assumptions`、`predictions`、`kill_criteria`、`confidence`；
- `Action`：`action_type`、`target`、`intent`、`status`、`state_version_before`、`state_version_after`、`side_effects`、`cost`。

`budget` 可以是普通对象，例如：

```json
{"soft_s": 120, "hard_s": 180, "max_steps": 8}
```

### Edge 通用结构

```json
{
  "source": "node id",
  "target": "node id",
  "type": "supports|contradicts|depends_on|answers|raises|derived_from",
  "attributes": {}
}
```

## ResearchStore API

```python
class ResearchStore:
    def __init__(self): ...
    def add_node(self, node: dict) -> dict: ...
    def get_node(self, node_id: str) -> dict | None: ...
    def add_edge(self, source: str, target: str, edge_type: str, attributes: dict | None = None) -> dict: ...
    def nodes_by_type(self, node_type: str) -> list[dict]: ...
    def invalidate(self, node_id: str, reason: str) -> list[str]: ...
    def to_dict(self) -> dict: ...
    def save(self, path: str) -> None: ...
    @classmethod
    def load(cls, path: str) -> "ResearchStore": ...
```

## 必须实现的语义

### 1. 追加式失效

`invalidate(node_id, reason)`：

- 把 `node_id` 置为 `stale`，把 `reason` 写进 `attributes["stale_reason"]`；
- 沿 `depends_on` / `derived_from` 边向外传播；
- 受影响节点也置为 `stale`，但不能删除；
- 返回受影响的 id 列表；
- 不要自动改 `resolved` 为 `rejected`，只标记 stale。

### 2. 不变量

- 不允许把不同 case/run 的 id 合并；
- 不允许静默覆盖已有节点，`add_node` 若 id 冲突应抛异常；
- 不允许在没有来源/目标节点时添加边；
- 不允许改变已有边类型；
- `load` 必须保持原 id 和状态。

### 3. 查询辅助

实现以下辅助查询：

```python
store.find_evidence(node_id)
store.find_dependents(node_id)
store.find_open_questions()
store.find_stale_nodes()
```

## 测试要求

至少 8 个测试：

1. 五种节点都能创建、查询、保存、加载；
2. 重复 id 抛出异常；
3. 边不存在端点时抛出异常；
4. `invalidate` 能标记直接节点；
5. `invalidate` 能沿 `depends_on` 传播；
6. `invalidate` 能沿 `derived_from` 传播；
7. stale 节点不会被删除，`find_stale_nodes` 能查到；
8. JSON 保存/加载后状态、边、证据引用保持一致。

## 验收

```bash
python -m pytest tests/test_research_model.py
```

如果没有 pytest，请用 `unittest` 写同样的测试，并在提交说明里明确运行方式。

## 不是这次任务的内容

- 不实现 `ContextBuilder`；
- 不实现调度器；
- 不实现网络/目标/工具；
- 不修改 `min_loop.py`、`recon.py`、`tools.py`。

请返回：

1. 完整文件内容；
2. 测试运行结果；
3. 你做出的设计取舍；
4. 你识别到但未实现的边界情况。
