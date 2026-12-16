#!/usr/bin/env bash
# Asset-graph 3-agent experiment across the five VulnHub targets.
# Usage: run_five_asset.sh [base_dir] [minutes] [turns] [agents]
# Output per target: asset_graph.json asset_claims.jsonl observations.jsonl
#                    messages.jsonl private_A/B/C.jsonl traces/{run,A,B,C}.jsonl
set -uo pipefail
ROOT=/opt/capricorn
cd "$ROOT"
if [ -f /root/.dsh/opencode.env ]; then source /root/.dsh/opencode.env; fi
export PYTHONPATH="$ROOT"
export AGENTLAB_SHELL=sh
export AGENTLAB_SHELL_TIMEOUT=180

BASE=${1:-/mnt/e/dsh_workspace/agentlab/bench/isolated/five-asset-$(date +%Y%m%d)}
MINUTES=${2:-30}
TURNS=${3:-60}
AGENTS=${4:-3}

mkdir -p "$BASE"
echo "[base] $BASE minutes=$MINUTES turns=$TURNS agents=$AGENTS"

run_one() {
  name="$1"; ip="$2"; goal="$3"
  work="$BASE/$name"
  mkdir -p "$work"
  echo "[start] $name $ip $(date -Is)"
  python3 -m agentlab.asset_agents \
    --target "$ip" --goal "$goal" \
    --work "$work" --model deepseek-v4.1-flash \
    --agents "$AGENTS" --minutes "$MINUTES" --turns "$TURNS" \
    > "$work/run.log" 2>&1
  local rc=$?
  echo "[done] $name rc=$rc $(date -Is)"
  echo "rc=$rc" > "$work/runner_status.txt"
}

run_one nyx 10.10.10.5 "user flag" &
run_one jetty 10.10.10.6 "root flag; official hint: The suspicious username is Squiddie." &
run_one moonraker 10.10.10.11 "root flag" &
run_one insanity 10.10.10.8 "root flag" &
run_one db9 10.10.10.9 "root flag" &
wait
echo "[all-done] $(date -Is)"
