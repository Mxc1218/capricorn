"""Minimal HTTP API for the Tool Gateway. Standard library only."""
from __future__ import annotations

import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from gateway.core import CapabilityRegistry, GatewayError


def make_server(registry: CapabilityRegistry, host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        server_version = "CapricornGateway/0.1"

        def _send(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.rstrip("/") == "/health":
                self._send(200, {
                    "ok": True,
                    "service": "capricorn-tool-gateway",
                    "capabilities": [c["name"] for c in registry.describe()],
                    "nmap": registry.runner.available("nmap"),
                    "ffuf": registry.runner.available("ffuf"),
                    "gobuster": registry.runner.available("gobuster"),
                })
                return
            if self.path.rstrip("/") == "/capabilities":
                self._send(200, {"ok": True, "capabilities": registry.describe()})
                return
            self._send(404, {"ok": False, "error": "not found"})

        def do_POST(self):
            if self.path.rstrip("/") != "/call":
                self._send(404, {"ok": False, "error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 2_000_000:
                    raise ValueError("invalid body length")
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                name = str(body.get("capability") or "")
                args = body.get("args") if isinstance(body.get("args"), dict) else {}
                result = registry.call(name, args)
                self._send(200, result)
            except GatewayError as exc:
                self._send(403, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send(400, {"ok": False, "error": repr(exc)})

        def log_message(self, fmt, *args):
            return

    server = ThreadingHTTPServer((host, port), Handler)
    server.registry = registry
    return server


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("GATEWAY_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("GATEWAY_PORT", "8080")))
    args = ap.parse_args()
    registry = CapabilityRegistry()
    registry.register_builtins()
    server = make_server(registry, args.host, args.port)
    print("gateway listening on http://%s:%s" % (args.host, server.server_address[1]))
    print("capabilities:", ", ".join(c["name"] for c in registry.describe()))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
