#!/usr/bin/env bash
# 2026-12-17 猜想模式一轮（无 hint）：每段会话每个 Agent 至少新提 2 条不同猜想，fresh work dir。
set -uo pipefail
ROOT=/opt/capricorn
cd "$ROOT"
if [ -f /root/.dsh/opencode.env ]; then source /root/.dsh/opencode.env; fi
export PYTHONPATH="$ROOT" AGENTLAB_SHELL=sh AGENTLAB_SHELL_TIMEOUT=180

BASE=/mnt/e/dsh_workspace/agentlab/bench/vulnhub10
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARCHIVE_HELPER="$SCRIPT_DIR/archive_runs.py"
python3 "$ARCHIVE_HELPER" --base "$BASE" --target moonraker || { echo "[abort] archive previous runs failed"; exit 1; }
WORK="$BASE/reasoning-moonraker-20261217-burst"
if [ -e "$WORK" ]; then echo "work dir exists: $WORK"; exit 1; fi
mkdir -p "$WORK"
echo "[start] moonraker burst $(date -Is)"
python3 -m agentlab.reasoning_agents \
  --target 10.10.10.11 --goal "root flag" --work "$WORK" \
  --conjecture-burst \
  --agents 3 --minutes 30 --session-seconds 600 --reserve-seconds 45 \
  --stagger-seconds 3 --lease-ttl 120 --model deepseek-v4.1-flash > "$WORK/run.log" 2>&1
echo "[done] rc=$? $(date -Is)"
