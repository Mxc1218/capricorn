"""Tool Gateway core: capability registry, command runner, callback server."""
from __future__ import annotations

import ipaddress
import json
import os
import pathlib
import secrets
import shlex
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import urlparse


class GatewayError(Exception):
    pass


def _allowed_networks() -> list[ipaddress._BaseNetwork]:
    raw = os.environ.get("GATEWAY_ALLOWED_CIDRS", "10.10.10.0/24")
    return [ipaddress.ip_network(x.strip()) for x in raw.split(",") if x.strip()]


def ensure_target(target: str) -> str:
    """Reject targets outside the configured engagement scope."""
    target = str(target or "").strip()
    if not target:
        raise GatewayError("target is required")
    try:
        ip = ipaddress.ip_address(target)
    except ValueError:
        try:
            ip = ipaddress.ip_address(socket.gethostbyname(target))
        except Exception as exc:
            raise GatewayError("cannot resolve target: %s" % target) from exc
    if not any(ip in net for net in _allowed_networks()):
        raise GatewayError("target outside allowed networks: %s" % ip)
    return target


def ensure_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise GatewayError("url must be http(s) with a hostname")
    ensure_target(parsed.hostname)
    return url


def _decode(raw: bytes) -> str:
    for enc in ("utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


class CommandRunner:
    """Run an existing CLI without a shell, with a timeout and scope check."""

    def __init__(self, prefix: str | None = None):
        self.prefix = shlex.split(prefix if prefix is not None else os.environ.get("GATEWAY_EXEC_PREFIX", ""))
        self._avail: dict[str, bool] = {}

    def available(self, command: str) -> bool:
        if command in self._avail:
            return self._avail[command]
        if not self.prefix:
            found = shutil.which(command) is not None
        else:
            found = self.run(["sh", "-lc", "command -v " + shlex.quote(command)], timeout=10).get("ok", False)
        self._avail[command] = bool(found)
        return bool(found)

    def run(self, argv: list[str], timeout: int = 120, cwd: str | None = None) -> dict[str, Any]:
        started = time.time()
        try:
            proc = subprocess.run(
                self.prefix + argv,
                capture_output=True,
                timeout=timeout,
                cwd=cwd,
            )
        except FileNotFoundError as exc:
            return {"ok": False, "error": "command not found: %s" % argv[0], "argv": argv,
                    "duration_s": round(time.time() - started, 2)}
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "timeout after %ss" % timeout, "argv": argv,
                    "duration_s": round(time.time() - started, 2)}
        return {
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout": _decode(proc.stdout)[-20000:],
            "stderr": _decode(proc.stderr)[-8000:],
            "argv": argv,
            "duration_s": round(time.time() - started, 2),
        }


class CallbackServer:
    """Small HTTP callback listener for out-of-band verification."""

    def __init__(self, host: str = "0.0.0.0", port: int = 0, public_host: str | None = None):
        self.host = host
        self.port = port
        self.public_host = public_host or os.environ.get("GATEWAY_PUBLIC_HOST") or "127.0.0.1"
        self.hits: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def _record(self, path: str, client: str, headers: dict[str, str]) -> None:
        with self._lock:
            self.hits.append({"ts": time.time(), "path": path, "client": client,
                              "headers": {k.lower(): v for k, v in headers.items()}})

    def start(self) -> str:
        server = self
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                server._record(self.path, self.client_address[0], dict(self.headers))
                body = b"ok\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, fmt, *args):
                return

        self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.url_for(secrets.token_hex(8))

    def url_for(self, token: str) -> str:
        return "http://%s:%s/t/%s" % (self.public_host, self.port, token)

    def token_hits(self, token: str) -> list[dict[str, Any]]:
        with self._lock:
            return [h for h in self.hits if token in h["path"]]

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None


class CapabilityRegistry:
    def __init__(self, runner: CommandRunner | None = None):
        self.runner = runner or CommandRunner()
        self.capabilities: dict[str, dict[str, Any]] = {}
        self.callback = CallbackServer()

    def register(self, name: str, description: str, schema: dict[str, Any],
                 fn: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        self.capabilities[name] = {"description": description, "schema": schema, "fn": fn}

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name not in self.capabilities:
            raise GatewayError("unknown capability: %s" % name)
        if not isinstance(args, dict):
            raise GatewayError("args must be an object")
        try:
            result = self.capabilities[name]["fn"](args)
            result.setdefault("ok", True)
            result.setdefault("capability", name)
            return result
        except GatewayError:
            raise
        except Exception as exc:
            return {"ok": False, "capability": name, "error": repr(exc)}

    def describe(self) -> list[dict[str, Any]]:
        return [{"name": k, "description": v["description"], "schema": v["schema"]}
                for k, v in sorted(self.capabilities.items())]

    def register_builtins(self) -> None:
        def echo(args):
            return {"echo": args}

        def recon_scan(args):
            target = ensure_target(str(args.get("target") or ""))
            ports = str(args.get("ports") or "1-1000")
            if not __import__("re").fullmatch(r"[0-9,\-]+", ports):
                raise GatewayError("ports must be a range/list like 80,443,1-1000")
            if not self.runner.available("nmap"):
                return {"ok": False, "error": "nmap not found in execution environment"}
            result = self.runner.run(["nmap", "-Pn", "-sV", "--version-light", "-p", ports, target],
                                     timeout=int(args.get("timeout") or 180))
            result["target"] = target
            result["ports"] = ports
            return result

        def web_discover(args):
            url = ensure_url(str(args.get("url") or ""))
            wordlist = str(args.get("wordlist") or "/usr/share/wordlists/dirb/common.txt")
            timeout = int(args.get("timeout") or 180)
            if not pathlib.Path(wordlist).exists():
                return {"ok": False, "error": "wordlist not found: %s" % wordlist}
            if self.runner.available("ffuf"):
                with tempfile.TemporaryDirectory() as td:
                    out = pathlib.Path(td) / "ffuf.json"
                    result = self.runner.run([
                        "ffuf", "-u", url.rstrip("/") + "/FUZZ", "-w", wordlist,
                        "-mc", "200,204,301,302,307,401,403", "-t", "20",
                        "-timeout", "5", "-of", "json", "-o", str(out),
                    ], timeout=timeout)
                    results = []
                    if out.exists():
                        try:
                            data = json.loads(out.read_text(encoding="utf-8"))
                            results = data.get("results", [])
                        except Exception:
                            pass
                    result["results"] = results
                    result["count"] = len(results)
                    return result
            if self.runner.available("gobuster"):
                result = self.runner.run(["gobuster", "dir", "-u", url, "-w", wordlist,
                                          "-q", "-t", "20", "--timeout", "5s"], timeout=timeout)
                result["lines"] = [x for x in (result.get("stdout") or "").splitlines() if x.strip()]
                result["count"] = len(result["lines"])
                return result
            return {"ok": False, "error": "neither ffuf nor gobuster found"}

        def callback_start(args):
            token = str(args.get("token") or secrets.token_hex(8))
            if not self.callback._httpd:
                self.callback.start()
            return {"token": token, "url": self.callback.url_for(token),
                    "public_host": self.callback.public_host, "port": self.callback.port}

        def callback_hits(args):
            token = str(args.get("token") or "")
            if not token:
                raise GatewayError("token is required")
            hits = self.callback.token_hits(token)
            return {"token": token, "count": len(hits), "hits": hits}

        def callback_stop(args):
            self.callback.stop()
            return {"stopped": True}

        self.register("echo", "test capability", {"type": "object"}, echo)
        self.register("recon.scan", "nmap service/port scan",
                      {"type": "object", "required": ["target"], "properties": {
                          "target": {"type": "string"}, "ports": {"type": "string"}, "timeout": {"type": "integer"}}},
                      recon_scan)
        self.register("web.discover", "ffuf/gobuster content discovery",
                      {"type": "object", "required": ["url"], "properties": {
                          "url": {"type": "string"}, "wordlist": {"type": "string"}, "timeout": {"type": "integer"}}},
                      web_discover)
        self.register("callback.start", "start/callback URL", {"type": "object", "properties": {"token": {"type": "string"}}}, callback_start)
        self.register("callback.hits", "read callback hits", {"type": "object", "required": ["token"], "properties": {"token": {"type": "string"}}}, callback_hits)
        self.register("callback.stop", "stop callback listener", {"type": "object"}, callback_stop)
