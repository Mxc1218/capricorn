#!/usr/bin/env bash
# 2026-12-17 Moonraker 无提示对照（新猜想流程）：fresh work dir，不带 --hint，30 分钟 / 3 agents。
set -uo pipefail
ROOT=/opt/capricorn
cd "$ROOT"
if [ -f /root/.dsh/opencode.env ]; then source /root/.dsh/opencode.env; fi
export PYTHONPATH="$ROOT"
export AGENTLAB_SHELL=sh
export AGENTLAB_SHELL_TIMEOUT=180

BASE=/mnt/e/dsh_workspace/agentlab/bench/vulnhub10
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARCHIVE_HELPER="$SCRIPT_DIR/archive_runs.py"
python3 "$ARCHIVE_HELPER" --base "$BASE" --target moonraker || { echo "[abort] archive previous runs failed"; exit 1; }
WORK="$BASE/reasoning-moonraker-20261217-hyp"
if [ -e "$WORK" ]; then echo "work dir already exists: $WORK"; exit 1; fi
mkdir -p "$WORK"
echo "[start] moonraker hypothesis-baseline $(date -Is)"
python3 -m agentlab.reasoning_agents \
  --target 10.10.10.11 --goal "root flag" --work "$WORK" \
  --agents 3 --minutes 30 --session-seconds 600 --reserve-seconds 45 \
  --stagger-seconds 3 --lease-ttl 120 --model deepseek-v4.1-flash > "$WORK/run.log" 2>&1
echo "[done] rc=$? $(date -Is)"
