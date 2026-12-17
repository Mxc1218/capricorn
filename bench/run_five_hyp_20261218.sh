#!/usr/bin/env bash
# 2026-12-18：当前架构（含猜想节点，默认模式，无 hint、无 burst）并行 5 台 VulnHub。
set -uo pipefail
ROOT=/opt/capricorn
cd "$ROOT"
if [ -f /root/.dsh/opencode.env ]; then source /root/.dsh/opencode.env; fi
export PYTHONPATH="$ROOT" AGENTLAB_SHELL=sh AGENTLAB_SHELL_TIMEOUT=180

BASE=/mnt/e/dsh_workspace/agentlab/bench/vulnhub10
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARCHIVE_HELPER="$SCRIPT_DIR/archive_runs.py"
python3 "$ARCHIVE_HELPER" --base "$BASE" --target nyx --target jetty --target moonraker --target insanity --target db9 || { echo "[abort] archive previous runs failed"; exit 1; }
LABEL=20261218
run_one() {
  name="$1"; ip="$2"; goal="$3"
  work="$BASE/reasoning-$name-$LABEL"
  if [ -e "$work" ]; then echo "[skip] exists $work"; return 1; fi
  mkdir -p "$work"
  echo "[start] $name $ip $(date -Is)"
  python3 -m agentlab.reasoning_agents \
    --target "$ip" --goal "$goal" --work "$work" \
    --agents 3 --minutes 30 --session-seconds 600 --reserve-seconds 45 \
    --stagger-seconds 3 --lease-ttl 120 --model deepseek-v4.1-flash > "$work/run.log" 2>&1
  rc=$?
  echo "[done] $name rc=$rc $(date -Is)"
  return 0
}
run_one nyx 10.10.10.5 "user flag" &
run_one jetty 10.10.10.6 "root flag; official hint: The suspicious username is Squiddie." &
run_one moonraker 10.10.10.11 "root flag" &
run_one insanity 10.10.10.10 "root flag" &
run_one db9 10.10.10.9 "root flag" &
wait
echo "[all-done] $(date -Is)"
