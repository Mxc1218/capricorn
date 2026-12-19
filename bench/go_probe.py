"""Probe OpenCode Go (or another OpenAI-compatible endpoint) without printing the key."""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_BASE = "https://opencode.ai/inference/go/v1"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("OPENCODE_BASE_URL", DEFAULT_BASE))
    ap.add_argument("--model", default=os.environ.get("MINLOOP_MODEL", ""))
    ap.add_argument("--session", default=os.environ.get("AGENTLAB_SESSION_ID", "go-probe"))
    ap.add_argument("--chat", action="store_true")
    args = ap.parse_args()

    key = os.environ.get("OPENCODE_API_KEY", "").strip() or os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        print("missing OPENCODE_API_KEY (or DEEPSEEK_API_KEY)")
        return 2
    base = args.base.rstrip("/")
    headers = {
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
        "User-Agent": "capricorn-agent/0.2",
        "x-opencode-session": args.session,
    }

    req = urllib.request.Request(base + "/models", headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        print("models HTTP", exc.code, exc.read().decode("utf-8", "replace")[:1000])
        return 1
    except Exception as exc:
        print("models error:", repr(exc))
        return 1

    items = data.get("data") if isinstance(data, dict) else data
    if not isinstance(items, list):
        print(json.dumps(data, ensure_ascii=False)[:2000])
        return 1
    print("models:", len(items))
    for item in items[:80]:
        mid = item.get("id") if isinstance(item, dict) else str(item)
        print(" -", mid)

    if args.chat:
        if not args.model:
            print("--chat requires --model (use one id above)")
            return 2
        body = {
            "model": args.model,
            "messages": [{"role": "user", "content": "Reply with exactly: pong"}],
            "max_tokens": 64,
        }
        req = urllib.request.Request(base + "/chat/completions", data=json.dumps(body).encode(), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            msg = (result.get("choices") or [{}])[0].get("message") or {}
            print("chat:", (msg.get("content") or "")[:200])
            print("usage:", result.get("usage"))
        except urllib.error.HTTPError as exc:
            print("chat HTTP", exc.code, exc.read().decode("utf-8", "replace")[:1000])
            return 1
        except Exception as exc:
            print("chat error:", repr(exc))
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
