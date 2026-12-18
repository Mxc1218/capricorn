"""系统预跑的基础信息收集：不消耗模型 token，生成事实 + 初始资产图。

顺序：端口/服务扫描 → 对 HTTP 服务取标题/Server/robots → 写事实和资产图。
失败不阻塞 agent；只记录错误，agent 仍可继续收集。
"""
from __future__ import annotations

import html
import json
import re
import shutil
import socket
import ssl
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from .assets import AssetStore

COMMON_PORTS = [21, 22, 23, 25, 53, 80, 110, 111, 135, 139, 143, 443, 445, 993,
                995, 1433, 1521, 2049, 3000, 3306, 3389, 4369, 5432, 5984, 6379,
                8000, 8080, 8443, 9200, 11211, 65507, 36223, 37625, 39315]
HTTP_PORTS = {80, 443, 8000, 8080, 8443, 3000, 5000, 5984, 8888, 9090}


def _parse_nmap_grep(out: str):
    ports = []
    for line in (out or "").splitlines():
        if "Ports:" not in line:
            continue
        chunk = line.split("Ports:", 1)[1]
        for item in chunk.split(","):
            parts = [x.strip() for x in item.strip().split("/")]
            if len(parts) < 5 or parts[1] != "open":
                continue
            try:
                port = int(parts[0])
            except ValueError:
                continue
            proto = parts[2] or "tcp"
            service = parts[4] if len(parts) > 4 else ""
            if "Ignored State" in service:
                service = ""
            version = "/".join(parts[6:]).strip("/ ") if len(parts) > 6 else ""
            if "Ignored State" in version:
                version = version.split("Ignored State")[0].strip("/ ")
            ports.append({"port": port, "proto": proto, "service": service,
                          "version": version, "state": "open"})
    # 去重
    seen, out_ports = set(), []
    for p in ports:
        k = (p["port"], p["proto"])
        if k in seen:
            continue
        seen.add(k)
        out_ports.append(p)
    return sorted(out_ports, key=lambda x: x["port"])


def _fallback_scan(target: str, timeout: float = 0.25):
    ports = []
    for port in COMMON_PORTS:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            if s.connect_ex((target, port)) == 0:
                ports.append({"port": port, "proto": "tcp", "service": "",
                              "version": "", "state": "open"})
        finally:
            s.close()
    return ports


def _http_probe(target: str, port: int, timeout: float = 2.0):
    scheme = "https" if port in (443, 8443) else "http"
    url = "%s://%s:%d/" % (scheme, target, port)
    req = urllib.request.Request(url, headers={"User-Agent": "Capricorn-Preflight/1.0"})
    ctx = ssl._create_unverified_context() if scheme == "https" else None
    status, headers, body = None, {}, ""
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            status = getattr(resp, "status", 200)
            headers = dict(resp.headers.items())
            body = resp.read(30000).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        status = exc.code
        try:
            headers = dict(exc.headers.items()) if exc.headers else {}
            body = exc.read(30000).decode("utf-8", errors="replace")
        except Exception:
            body = ""
    except Exception:
        return None
    title = ""
    m = re.search(r"<title[^>]*>(.*?)</title>", body or "", re.I | re.S)
    if m:
        title = re.sub(r"\s+", " ", html.unescape(m.group(1))).strip()
    server = ""
    for k, v in headers.items():
        if str(k).lower() == "server":
            server = str(v)
            break
    robots = ""
    try:
        rreq = urllib.request.Request(url + "robots.txt",
                                      headers={"User-Agent": "Capricorn-Preflight/1.0"})
        with urllib.request.urlopen(rreq, timeout=timeout, context=ctx) as rr:
            if getattr(rr, "status", 200) == 200:
                robots = rr.read(4000).decode("utf-8", errors="replace").strip()
    except Exception:
        pass
    return {"url": url, "status": status, "title": title, "server": server,
            "robots": robots}


def _write_json(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def run_preflight(target: str, work, graph, assets: AssetStore, timeout: float = 120.0) -> dict:
    """跑一轮基础收集；已跑过则直接返回已有 preflight.json（不重复扫码）。"""
    work = Path(work)
    existing = work / "preflight.json"
    if existing.exists():
        try:
            data = json.loads(existing.read_text(encoding="utf-8"))
            if data.get("ok") or data.get("skipped"):
                return data
        except Exception:
            pass

    started = time.time()
    log = []
    scan_error = ""
    source = "nmap"
    open_ports = []
    nmap = shutil.which("nmap")
    try:
        if nmap:
            cmd = [nmap, "-Pn", "-sV", "--version-light", "-p-", "--min-rate", "3000",
                   "--max-retries", "1", "-T4", "-oG", "-", target]
            log.append("$ " + " ".join(cmd))
            try:
                cp = subprocess.run(cmd, capture_output=True, text=True,
                                    timeout=max(15.0, min(timeout * 0.75, timeout - 5)))
                log.append((cp.stdout or "")[:4000])
                if cp.returncode != 0:
                    scan_error = (cp.stderr or "nmap rc=%s" % cp.returncode).strip()[:500]
                open_ports = _parse_nmap_grep(cp.stdout or "")
            except subprocess.TimeoutExpired:
                scan_error = "nmap 超时（%.0fs）" % timeout
                log.append(scan_error)
            if not open_ports and scan_error:
                log.append("nmap 失败，退回常见端口探测")
                open_ports = _fallback_scan(target)
                source = "socket-fallback"
        else:
            scan_error = "未找到 nmap，使用常见端口探测"
            open_ports = _fallback_scan(target)
            source = "socket-fallback"
        if not open_ports and not scan_error:
            log.append("未发现开放端口（nmap 无结果）")
    except Exception as exc:
        scan_error = repr(exc)[:300]
        log.append("扫描异常: " + scan_error)
        try:
            open_ports = _fallback_scan(target)
            source = "socket-fallback"
        except Exception:
            open_ports = []

    # 初始事实 + 资产
    ports_txt = ", ".join("%d/%s %s" % (p["port"], p["proto"], p.get("service") or "?")
                          for p in open_ports[:20]) or "无"
    host_fact = graph.board.add(
        "host",
        "[preflight] 基础收集：%s 开放端口：%s%s" % (
            target, ports_txt, ("（" + scan_error + "）" if scan_error else "")),
        source="preflight", produced_by="preflight", evidence_status="accepted")
    host_asset = assets.add(
        "host", target,
        details="基础收集：%s 个开放端口；来源=%s%s" % (
            len(open_ports), source, ("；" + scan_error) if scan_error else ""),
        refs=[host_fact.id], source="preflight", key="host|" + target)
    facts_added = 1
    web_seen = []
    probe_budget = max(1, int((timeout - (time.time() - started)) / 2.6))
    for p in open_ports:
        port = p["port"]
        service = str(p.get("service") or "").strip()
        version = str(p.get("version") or "").strip()
        content = "[preflight] %s:%d/%s open %s %s" % (
            target, port, p["proto"], service or "tcp", version)
        fact = graph.board.add(
            "service", content.strip(), source="preflight", refs=[host_fact.id],
            produced_by="preflight", evidence_status="accepted")
        facts_added += 1
        svc_asset = assets.add(
            "service", "%s:%d/%s" % (target, port, p["proto"]),
            details=(service + (" " + version if version else "")).strip(),
            refs=[fact.id], source="preflight", key="service|%s|%d" % (target, port))
        assets.link(host_asset["id"], svc_asset["id"], "opens", refs=[fact.id], source="preflight")
        looks_http = bool(re.search(r"http", service, re.I)) or port in HTTP_PORTS
        if looks_http and probe_budget > 0:
            probe_budget -= 1
            web = _http_probe(target, port)
            if web:
                web_seen.append(web)
                wtxt = "[preflight] Web %s HTTP %s title=%s server=%s" % (
                    web["url"], web["status"], web["title"] or "-", web["server"] or "-")
                wfact = graph.board.add(
                    "service", wtxt, source="preflight", refs=[fact.id],
                    produced_by="preflight", evidence_status="accepted")
                facts_added += 1
                details = "HTTP %s | title=%s | server=%s" % (
                    web["status"], web["title"] or "-", web["server"] or "-")
                if web.get("robots"):
                    details += " | robots: " + web["robots"][:500]
                ua = assets.add(
                    "url", web["url"], details=details, refs=[wfact.id],
                    source="preflight", key="url|" + web["url"])
                assets.link(svc_asset["id"], ua["id"], "exposes", refs=[wfact.id], source="preflight")

    summary = {
        "ok": True, "target": target, "source": source,
        "open_ports": open_ports, "web": web_seen,
        "scan_error": scan_error,
        "assets_added": assets.stats(),
        "facts_added": facts_added,
        "duration_s": round(time.time() - started, 2),
        "log": "\n".join(log)[:2000],
        "finished_at": time.time(),
    }
    _write_json(work / "preflight.json", summary)
    (work / "preflight.log").write_text(summary["log"], encoding="utf-8")
    return summary
