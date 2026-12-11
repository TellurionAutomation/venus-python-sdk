#!/usr/bin/env bash
# Runs the project's dev processes together. Ctrl-C stops all of them.
#
# Usage:
#   scripts/dev.sh            default mode (edit the modes below)
#
# Edit the two marked sections for this project: the modes (flags that set
# environment variables, such as offline fixtures vs. live upstreams) and the
# services (one line per long-running process).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# ---- Modes: edit per project ----------------------------------------------
# Example: recorded fixtures by default, real upstream APIs with --live.
#   "") export APP_FIXTURES=true ;;
#   --live) export APP_FIXTURES=false ;;
case "${1:-}" in
  "") ;;
  *)
    echo "usage: scripts/dev.sh" >&2
    exit 64
    ;;
esac

services=0
# service <dir relative to repo root> <command...>: starts one process.
service() {
  local dir=$1
  shift
  (cd "$ROOT/$dir" && exec "$@") &
  services=$((services + 1))
}

# Job control gives each service its own process group, so cleanup can stop a
# service and everything it spawned without touching whatever started this
# script (`kill 0` would also kill a calling shell that has no job control).
set -m
cleanup() {
  trap - INT TERM EXIT
  local pid
  for pid in $(jobs -p); do
    kill -TERM -- "-$pid" 2>/dev/null || true
  done
}
trap cleanup INT TERM EXIT

# ---- Services: edit per project -------------------------------------------
# Examples (a FastAPI backend and a Vite frontend):
#   service backend .venv/bin/uvicorn app.main:app --port 8000 --reload --timeout-graceful-shutdown 3
#   service frontend npm run dev

if ((services == 0)); then
  echo "scripts/dev.sh: no services configured yet. Edit the Services section." >&2
  exit 1
fi
wait
