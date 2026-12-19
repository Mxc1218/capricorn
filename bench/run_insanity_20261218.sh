#!/usr/bin/env bash
# Insanity 重跑（正确 IP 10.10.10.8）：当前架构，默认模式，30 分钟。
set -uo pipefail
ROOT=/opt/capricorn
cd "$ROOT"
if [ -f /root/.dsh/opencode.env ]; then source /root/.dsh/opencode.env; fi
export PYTHONPATH="$ROOT" AGENTLAB_SHELL=sh AGENTLAB_SHELL_TIMEOUT=180
BASE=/mnt/e/dsh_workspace/agentlab/bench/vulnhub10
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARCHIVE_HELPER="$SCRIPT_DIR/archive_runs.py"
python3 "$ARCHIVE_HELPER" --base "$BASE" --target insanity || { echo "[abort] archive previous runs failed"; exit 1; }
WORK="$BASE/reasoning-insanity-20261218"
if [ -e "$WORK" ]; then echo "exists $WORK"; exit 1; fi
mkdir -p "$WORK"
echo "[start] insanity 10.10.10.8 $(date -Is)"
python3 -m agentlab.reasoning_agents \
  --target 10.10.10.8 --goal "root flag" --work "$WORK" \
  --agents 3 --minutes 30 --session-seconds 600 --reserve-seconds 45 \
  --stagger-seconds 3 --lease-ttl 120 --model deepseek-v4.1-flash > "$WORK/run.log" 2>&1
echo "[done] insanity rc=$? $(date -Is)"
