#!/usr/bin/env bash
# UserPromptSubmit hook, and PostToolUse hook for the Agent tool: tells the
# session when its context is getting large. The PostToolUse wiring reaches a
# long autonomous run that never sees a new prompt.
#
# Long sessions get slow and expensive because every turn re-reads the whole
# context. When the latest assistant message shows a context at or above
# CONTEXT_NUDGE_TOKENS (default 120000), this adds one line suggesting a
# handoff and a fresh session at the next milestone boundary. It reads only the
# tail of the transcript, writes nothing, and never blocks the prompt.
set -uo pipefail

ROOT="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"

# Hooks use only the standard library: HOOK_PYTHON if set, else python3.
if [[ -n "${HOOK_PYTHON:-}" && -x "$HOOK_PYTHON" ]]; then
  PY="$HOOK_PYTHON"
elif ! PY=$(command -v python3); then
  exit 0
fi

"$PY" -I "$ROOT/.claude/hooks/context_nudge.py" || true
exit 0
