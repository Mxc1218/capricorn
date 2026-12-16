# Tool Gateway 设计与部署留档

日期：2026-12-13
状态：可运行骨架（HTTP API + callback + nmap/ffuf/gobuster 适配）；本地已用 WSL 工具链启动在 127.0.0.1:8080；尚未部署到 Kali

## 1. 目标

不自己搓工具，把现成工具包成能力 API：

```
Agent -> Tool Gateway -> Kali 工具链（nmap/ffuf/sqlmap/hydra/...）
```

Agent 只看到 capability 和结构化结果；不直接面对命令行参数。

## 2. 为什么需要 Gateway

直接把 Kali shell 交给 LLM 的问题：

- 参数靠模型记忆，错误率高；
- 输出是自由文本，无法稳定进图；
- 没有统一超时、范围、证据；
- 工具路径/版本不稳定；
- 失败后模型会换命令乱试。

Gateway 解决：

- 固定 schema；
- 范围校验；
- 统一超时；
- 结构化 observation；
- 证据落盘；
- 工具版本可控。

## 3. 当前实现

```
gateway/core.py              CapabilityRegistry / CommandRunner / CallbackServer
gateway/server.py            HTTP API（标准库，无 FastAPI 依赖）
agentlab/gateway_client.py   Agent 侧 HTTP client + Registry 工具
tests/test_gateway.py        4 个测试
```

### HTTP API

```
GET  /health
GET  /capabilities
POST /call
     {"capability":"recon.scan","args":{"target":"10.10.10.7","ports":"1-1000"}}
```

### 已有能力

```
echo
recon.scan        nmap -Pn -sV --version-light
web.discover      ffuf（优先）/ gobuster（回退）
callback.start    启动回调地址
callback.hits     读取 token 命中
callback.stop     停止回调
```

### 安全约束

- GATEWAY_ALLOWED_CIDRS 默认 10.10.10.0/24；
- target/url 必须落在 allowlist；
- 所有命令用 argv 数组，shell=False；
- 超时；
- 只允许已注册 capability；
- Gateway 不暴露公网，建议绑定内网/本机。

## 4. 部署到 Kali

在 Kali 里：

```
cd /opt/capricorn
export GATEWAY_ALLOWED_CIDRS=10.10.10.0/24
export GATEWAY_PUBLIC_HOST=<Kali 的 10.10.10.x>
python3 gateway/server.py --host 0.0.0.0 --port 8080
```

宿主机 Agent 侧：

```
export GATEWAY_URL=http://<Kali-ip>:8080
```

如果 Gateway 不在 Kali 本机，而在 WSL：

```
export GATEWAY_EXEC_PREFIX="wsl -d Ubuntu -e"
```

但推荐 Kali，因为 nmap/ffuf/sqlmap/hydra/impacket 等工具齐全。

## 5. Agent 侧

```
from agentlab.gateway_client import GatewayClient, gateway_registry

client = GatewayClient("http://<kali>:8080")
reg = gateway_registry(client)
reg.get("recon_scan").call({"target": "10.10.10.7"})
reg.get("callback_start").call({})
```

board_registry 已支持合并：设置 GATEWAY_URL 后，recon_scan / web_discover / callback_start / callback_hits / gateway_call 会自动加入 Collector/Operator 的工具列表。Gateway 不可达时静默跳过，不影响原有 note/recall。

## 6. 结构化结果

每个 capability 返回：

```
{
  "ok": true,
  "capability": "recon.scan",
  "target": "10.10.10.7",
  "stdout": "...",
  "stderr": "...",
  "duration_s": 12.3
}
```

后续要把 stdout 解析成端口/服务 observation，并写进 typed graph。

## 7. 当前局限

- 只在宿主机 + WSL 工具链验证过，Kali 上还没部署；
- 当前实例：GATEWAY_EXEC_PREFIX=wsl -d Ubuntu -e，health 显示 nmap=true、gobuster=true、ffuf=false；
- 还没有 auth / sqli / privesc / browser 适配；
- 还没有和 Agent 主循环合并；
- callback 的 public_host 需要手动设置，否则 target 访问不到；
- 没有鉴权，Gateway 只能在内网/本机。

## 8. 下一步

1. 部署到 Kali VM；
2. 把 gateway_registry 合入 board_registry；
3. 增加 auth.test / sqli.detect / browser.open / privesc.enumerate；
4. 把 capability observation 写进 typed graph；
5. 在 Moonraker 上验证 callback 闭环。

## 9. 设计判断

Gateway 不是“多一层 HTTP”，而是把工具从“命令”提升为“能力”：

- 能力有 schema；
- 有范围；
- 有超时；
- 有证据；
- 有结构化输出。

这样 Agent 才能真正做实验，而不是背命令行。
