#!/usr/bin/env bash
# 2026-12-18 平等动态唤醒：开始只跑 agent A；每出现一条新未结猜想唤醒一个同侪 agent（不区分 lead/helper，不绑定猜想）。
# 启动前归档上一轮 Moonraker run；用法: bash run_moonraker_wake.sh [label] [minutes]
set -uo pipefail
ROOT=/opt/capricorn
cd "$ROOT"
if [ -f /root/.dsh/opencode.env ]; then source /root/.dsh/opencode.env; fi
export PYTHONPATH="$ROOT" AGENTLAB_SHELL=sh AGENTLAB_SHELL_TIMEOUT=180

BASE=/mnt/e/dsh_workspace/agentlab/bench/vulnhub10
ARCHIVE=/mnt/e/dsh_workspace/agentlab/bench/archive/vulnhub10
LABEL=${1:-20261218-wake}
MINUTES=${2:-40}
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 "$SCRIPT_DIR/archive_runs.py" --base "$BASE" --archive "$ARCHIVE" --target moonraker || { echo "[abort] archive failed"; exit 1; }
WORK="$BASE/reasoning-moonraker-$LABEL"
if [ -e "$WORK" ]; then echo "work dir exists: $WORK"; exit 1; fi
mkdir -p "$WORK"
echo "[start] moonraker wake $WORK $(date -Is)"
python3 -m agentlab.reasoning_agents \
  --target 10.10.10.11 --goal "root flag" --work "$WORK" \
  --agents 3 --wake-on-hypothesis --minutes "$MINUTES" --session-seconds 600 --reserve-seconds 45 \
  --stagger-seconds 3 --lease-ttl 120 --model deepseek-v4.1-flash > "$WORK/run.log" 2>&1
echo "[done] rc=$? $(date -Is)"
