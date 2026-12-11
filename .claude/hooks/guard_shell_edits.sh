#!/usr/bin/env bash
# PreToolUse hook (Bash): blocks shell commands that write to files.
#
# File edits should go through the Edit and Write tools, where they are visible
# in the transcript and formatted by the PostToolUse hook. This blocks in-place
# editors (sed -i, perl -pi), output redirection and tee to real files, and
# inline python/node code that writes files. Output to /dev/null, file
# descriptors and temp paths is fine, and so are quoted strings that merely
# mention these. Commands that can't be parsed are allowed. The logic lives in
# guard_shell_edits.py.
set -uo pipefail

ROOT="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"

# Hooks use only the standard library: HOOK_PYTHON if set, else python3.
if [[ -n "${HOOK_PYTHON:-}" && -x "$HOOK_PYTHON" ]]; then
  PY="$HOOK_PYTHON"
elif ! PY=$(command -v python3); then
  exit 0
fi

exec "$PY" -I "$ROOT/.claude/hooks/guard_shell_edits.py"
