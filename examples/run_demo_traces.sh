#!/usr/bin/env bash
# Generate the three traces used in the DEV post:
#   1. naive mode  (duplicate tool calls + full HTML in context)
#   2. fixed mode  (cached fetches + truncated evidence)
#   3. broken tool call (unreachable target -> error spans)
# Set SENTRY_DSN first to send them to Sentry; without it spans stay local.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PY:-.venv/bin/python}"
[ -x "$PY" ] || PY=python3

"$PY" examples/demo_server.py &
SERVER_PID=$!
trap 'kill $SERVER_PID' EXIT
sleep 1

echo "=== 1/3 naive ==="
"$PY" -m wp_surface_agent.agent http://127.0.0.1:8765 --mode naive
echo "=== 2/3 fixed ==="
"$PY" -m wp_surface_agent.agent http://127.0.0.1:8765 --mode fixed
echo "=== 3/3 broken tool call (unreachable target) ==="
"$PY" -m wp_surface_agent.agent http://127.0.0.1:9 --mode fixed || true
echo "Done. In Sentry: Dashboards -> AI Agents, or Explore -> Traces."
