#!/usr/bin/env bash
# PreToolUse hook (Read, Bash): blocks whole-file reads of long text files.
#
# A Read with no offset or limit on a file over READ_GUARD_LINES lines
# (default 300) is blocked, and so is cat, less or more on a tracked file that
# long. head, tail, sed -n and anything piped into grep stay allowed. The
# message points the agent at Grep, then a ranged Read. Images, PDFs and notebooks are skipped. Fails open: if the check
# can't run, the call is allowed. The logic lives in guard_reads.py.
set -uo pipefail

ROOT="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"

# Hooks use only the standard library: HOOK_PYTHON if set, else python3.
if [[ -n "${HOOK_PYTHON:-}" && -x "$HOOK_PYTHON" ]]; then
  PY="$HOOK_PYTHON"
elif ! PY=$(command -v python3); then
  exit 0
fi

exec "$PY" -I "$ROOT/.claude/hooks/guard_reads.py"
