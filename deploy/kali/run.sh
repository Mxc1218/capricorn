#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

if [ -f "$HOME/.dsh/opencode.env" ]; then
  . "$HOME/.dsh/opencode.env"
fi

if [ -x "$ROOT/.venv/bin/python" ]; then
  PY="$ROOT/.venv/bin/python"
else
  PY="python3"
fi

: "${DEEPSEEK_API_KEY:?export DEEPSEEK_API_KEY=... first}"

export PYTHONPATH="$ROOT"
export AGENTLAB_SHELL=sh
export AGENTLAB_SHELL_TIMEOUT="${AGENTLAB_SHELL_TIMEOUT:-300}"

export MINLOOP_TARGET="${MINLOOP_TARGET:-10.10.10.7}"
export MINLOOP_MACHINE="${MINLOOP_MACHINE:-Moonraker}"
export MINLOOP_GOAL="${MINLOOP_GOAL:-root flag}"
export MINLOOP_MINUTES="${MINLOOP_MINUTES:-30}"
export MINLOOP_WORK="${MINLOOP_WORK:-$ROOT/bench/vulnhub10/moonraker}"
export MINLOOP_GRAPH="${MINLOOP_GRAPH:-1}"

mkdir -p "$MINLOOP_WORK"

"$PY" -m viz.server --bind 0.0.0.0 --port "${UI_PORT:-8000}" \
  --runs-root "$ROOT/bench/vulnhub10" &
UI_PID=$!
trap 'kill "$UI_PID" 2>/dev/null || true' EXIT

echo "UI: http://$(hostname -I | awk '{print $1}'):${UI_PORT:-8000}/"
echo "Agent: $MINLOOP_MACHINE -> $MINLOOP_TARGET, goal=$MINLOOP_GOAL, work=$MINLOOP_WORK"

"$PY" -m bench.min_loop
