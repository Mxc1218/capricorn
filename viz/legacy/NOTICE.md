# viz/legacy —— 来源与许可

本目录（index.html 与 tree/*.js、tree/*.css）**不是本项目原创**，
复制并改自 Cairn 项目的只读攻击树前端：

- 上游：Cairn（多 agent 协作渗透框架，https://github.com/Mxc1218/cairn）
- 上游许可：GNU Affero General Public License v3.0（见本目录 LICENSE）
- 本项目的改动：适配层字段映射（viz/adapter.py）需要的 goal 卡片定位、
  起点/终点特殊节点、计时字段等；改动同样按 AGPL-3.0 发布。

**分发注意**：AGPL-3.0 是传染性许可。本项目如果把 viz/legacy 一起分发
（包括通过网络提供服务），整体就需要按 AGPL-3.0 提供对应源码。
不想承担这一点的话，请删掉本目录并改写 viz 的 /tree 页面。
