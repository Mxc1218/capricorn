#!/usr/bin/env bash
# 3 个独立 agent（无 planner/operator）通过比赛推理图交流，跑 5 台靶机。
# 每个靶机输出到 bench/vulnhub10/reasoning-<name>-<label>，可直接在比赛版推理树 / 看到。
# Usage: run_five_reasoning.sh [vulnhub10_dir] [minutes] [agents] [session_seconds] [label]
set -uo pipefail
ROOT=/opt/capricorn
cd "$ROOT"
if [ -f /root/.dsh/opencode.env ]; then source /root/.dsh/opencode.env; fi
export PYTHONPATH="$ROOT"
export AGENTLAB_SHELL=sh
export AGENTLAB_SHELL_TIMEOUT=180

BASE=${1:-/mnt/e/dsh_workspace/agentlab/bench/vulnhub10}
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARCHIVE_HELPER="$SCRIPT_DIR/archive_runs.py"
python3 "$ARCHIVE_HELPER" --base "$BASE" --target nyx --target jetty --target moonraker --target insanity --target db9 || { echo "[abort] archive previous runs failed"; exit 1; }
LABEL=${5:-$(date +%Y%m%d)}
MINUTES=${2:-30}
AGENTS=${3:-3}
SESSION=${4:-600}

run_one() {
  name="$1"; ip="$2"; goal="$3"
  work="$BASE/reasoning-$name-$LABEL"
  mkdir -p "$work"
  echo "[start] $name $ip $(date -Is)"
  python3 -m agentlab.reasoning_agents \
    --target "$ip" --goal "$goal" --work "$work" \
    --agents "$AGENTS" --minutes "$MINUTES" --session-seconds "$SESSION" \
    --model deepseek-v4.1-flash > "$work/run.log" 2>&1
  echo "[done] $name rc=$? $(date -Is)"
}

run_one nyx 10.10.10.5 "user flag" &
run_one jetty 10.10.10.6 "root flag; official hint: The suspicious username is Squiddie." &
run_one moonraker 10.10.10.11 "root flag" &
run_one insanity 10.10.10.8 "root flag" &
run_one db9 10.10.10.9 "root flag" &
wait
echo "[all-done] $(date -Is)"
