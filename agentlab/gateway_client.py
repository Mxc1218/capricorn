"""Client-side wrappers for the Tool Gateway.

The agent should call capabilities, not raw Kali commands. This module exposes
the gateway as ordinary Registry tools so an Agent can use them through the
same tool loop as note/recall.
"""
from __future__ import annotations

import json
import urllib.request
from typing import Any

from agentlab.tools import Registry, Tool


class GatewayClient:
    def __init__(self, base_url: str, timeout: int = 300):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        data = None
        headers = {"Content-Type": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def health(self) -> dict[str, Any]:
        return self._request("/health")

    def capabilities(self) -> dict[str, Any]:
        return self._request("/capabilities")

    def call(self, capability: str, args: dict[str, Any]) -> dict[str, Any]:
        return self._request("/call", {"capability": capability, "args": args})


def gateway_registry(client: GatewayClient) -> Registry:
    reg = Registry()

    def recon_scan(target: str, ports: str = "1-1000") -> str:
        return json.dumps(client.call("recon.scan", {"target": target, "ports": ports}), ensure_ascii=False)

    def web_discover(url: str, wordlist: str = "") -> str:
        args = {"url": url}
        if wordlist:
            args["wordlist"] = wordlist
        return json.dumps(client.call("web.discover", args), ensure_ascii=False)

    def callback_start() -> str:
        return json.dumps(client.call("callback.start", {}), ensure_ascii=False)

    def callback_hits(token: str) -> str:
        return json.dumps(client.call("callback.hits", {"token": token}), ensure_ascii=False)

    def gateway_call(capability: str, args: str = "{}") -> str:
        try:
            parsed = json.loads(args) if args else {}
        except Exception:
            parsed = {}
        return json.dumps(client.call(capability, parsed), ensure_ascii=False)

    reg.add(Tool(
        name="recon_scan",
        description="通过 Kali Tool Gateway 做端口/服务扫描（底层 nmap），返回结构化结果。",
        parameters={"type": "object", "properties": {
            "target": {"type": "string"}, "ports": {"type": "string"}},
            "required": ["target"]},
        fn=recon_scan,
        risk="read",
    ))
    reg.add(Tool(
        name="web_discover",
        description="通过 Kali Tool Gateway 做 Web 内容发现（底层 ffuf/gobuster）。",
        parameters={"type": "object", "properties": {
            "url": {"type": "string"}, "wordlist": {"type": "string"}},
            "required": ["url"]},
        fn=web_discover,
        risk="read",
    ))
    reg.add(Tool(
        name="callback_start",
        description="启动带外回调地址，用于验证 XSS/SSRF/日志泄露等延迟副作用。",
        parameters={"type": "object", "properties": {}},
        fn=callback_start,
        risk="read",
    ))
    reg.add(Tool(
        name="callback_hits",
        description="读取某个 callback token 的命中记录。",
        parameters={"type": "object", "properties": {"token": {"type": "string"}}, "required": ["token"]},
        fn=callback_hits,
        risk="read",
    ))
    reg.add(Tool(
        name="gateway_call",
        description="直接调用已注册的 Gateway 能力（高级用法；capability 必须存在，args 是 JSON 字符串）。",
        parameters={"type": "object", "properties": {
            "capability": {"type": "string"}, "args": {"type": "string"}},
            "required": ["capability"]},
        fn=gateway_call,
        risk="exec",
    ))
    return reg
