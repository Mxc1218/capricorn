"""Collector -> Planner handoff.

Deterministic projection of board facts. No second LLM, no new facts.
"""
from __future__ import annotations

import re
from typing import Any


def _fact_line(f: Any) -> str:
    status = getattr(f, "evidence_status", "") or ""
    suffix = " (" + status + ")" if status and status != "unverified" else ""
    return "- %s [%s] %s%s" % (getattr(f, "id", ""), getattr(f, "kind", ""), getattr(f, "summary", ""), suffix)


def _text(f: Any) -> str:
    return str(getattr(f, "summary", "") or "") + " " + str(getattr(f, "content", "") or "")


def extract_identities(facts: list[Any]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for f in facts:
        text = _text(f)
        candidates: list[str] = []
        for pat in (
            r"疑似用户名\s*[:：]?\s*([A-Za-z0-9_.@-]{2,32})",
            r"username\s*(?:candidate|候选)?\s*[:：=]\s*([A-Za-z0-9_.@-]{2,32})",
            r"thank you to\s+([A-Z][A-Za-z0-9_.-]{1,30})",
            r"special thank you to\s+([A-Z][A-Za-z0-9_.-]{1,30})",
            r"potential username candidates?\s*[:：]\s*([^\n]+)",
        ):
            for m in re.finditer(pat, text, re.I):
                raw = m.group(1)
                for token in re.split(r"[\s,/|]+", raw):
                    token = token.strip(" \t\r\n\"'.,;:()[]{}")
                    if 2 <= len(token) <= 32 and re.fullmatch(r"[A-Za-z0-9_.@-]+", token):
                        candidates.append(token)
        for email in re.findall(r"([A-Za-z0-9_.+-]+)@[A-Za-z0-9.-]+", text):
            candidates.append(email)
        for c in candidates:
            low = c.lower()
            if low in {"http", "https", "admin", "root", "user", "username", "password"}:
                continue
            entry = found.setdefault(low, {"username": low, "sources": [], "raw": c})
            if getattr(f, "id", "") not in entry["sources"]:
                entry["sources"].append(getattr(f, "id", ""))
    return found


def extract_login_targets(facts: list[Any]) -> list[str]:
    targets: list[str] = []
    for f in facts:
        text = _text(f)
        if not re.search(r"login|sign in|admin|monitoring|登录|后台", text, re.I):
            continue
        for url in re.findall(r"https?://[^\s\"'<>]+", text):
            url = url.rstrip(").,;]")
            if re.search(r"login|admin|monitoring|sign", url, re.I) and url not in targets:
                targets.append(url)
        for path in re.findall(r"(/[A-Za-z0-9_./-]*(?:login|admin|monitoring)[A-Za-z0-9_./-]*)", text, re.I):
            if path not in targets:
                targets.append(path)
    return targets[:12]


COMMON_PASSWORDS = ["123456", "password", "admin", "admin123", "root", "welcome", "12345678", "qwerty"]


def credential_candidates(facts: list[Any]) -> list[dict[str, Any]]:
    identities = extract_identities(facts)
    targets = extract_login_targets(facts)
    out = []
    for low, data in identities.items():
        passwords = []
        for p in COMMON_PASSWORDS + [low, "insanity", "insanityhosting", "hello", "monitoring"]:
            if p not in passwords:
                passwords.append(p)
        out.append({
            "username": data["raw"],
            "sources": data["sources"],
            "targets": targets,
            "passwords": passwords[:10],
            "note": "identity extracted from a note/fact; test a bounded matrix, stop on success",
        })
    return out[:8]


def build_handoff(board: Any) -> str:
    facts = list(board.all()) if hasattr(board, "all") else []
    creds = [f for f in facts if getattr(f, "kind", "") in ("cred", "flag")]
    services = [f for f in facts if getattr(f, "kind", "") in ("service", "host")]
    loot = [f for f in facts if getattr(f, "kind", "") in ("loot", "vuln")]
    dead = [f for f in facts if getattr(f, "evidence_status", "") in ("rejected", "negated")]
    identities = credential_candidates(facts)

    lines = ["COLLECTOR HANDOFF（按优先级交付，不是新事实）"]
    if identities:
        lines.append("")
        lines.append("PRIORITY 0 - IDENTITY -> CREDENTIAL CANDIDATES")
        for cand in identities:
            lines.append("- username=%s source=%s" % (cand["username"], ",".join(cand["sources"])))
            if cand["targets"]:
                lines.append("  targets: " + ", ".join(cand["targets"][:6]))
            lines.append("  password candidates: " + ", ".join(cand["passwords"]))
            lines.append("  rule: bounded test, success signal = 302/dashboard/logout/session change")
    if creds:
        lines.append("")
        lines.append("PRIORITY 1 - CONFIRMED CREDENTIALS / FLAGS")
        lines.extend(_fact_line(f) for f in creds[:12])
    if services:
        lines.append("")
        lines.append("PRIORITY 2 - SERVICES / HOSTS")
        lines.extend(_fact_line(f) for f in services[:12])
    if loot:
        lines.append("")
        lines.append("PRIORITY 3 - ENTRYPOINTS / LOOT / VULNERABILITIES")
        lines.extend(_fact_line(f) for f in loot[:18])
    if dead:
        lines.append("")
        lines.append("DEAD ENDS - DO NOT REPEAT")
        lines.extend(_fact_line(f) for f in dead[:10])
    lines.append("")
    lines.append("HANDOFF RULE: 如果存在 CONFIRMED CREDENTIALS，先验证凭据；如果有 IDENTITY 候选，先做有界凭据矩阵；不要先追未验证的目录/路径。")
    return "\n".join(lines)
