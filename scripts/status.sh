#!/usr/bin/env bash
# Session-start summary for the Senior Dev, in about 25 lines.
#
# Usage:
#   scripts/status.sh [--no-verify]
#
# Warns first if HEAD is detached. Then prints the filled-in sections of docs/handoff.md (or its first lines if it
# wasn't written by scripts/handoff.sh), the commits since the commit it
# records, `git status --short`, the review queue (QUEUE line), and verify.sh's
# NOTE, RERUN and VERIFY lines. Each list is capped; --no-verify skips the checks.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1
FILE=docs/handoff.md
MAX_NOTES=8
MAX_COMMITS=5
MAX_STATUS=5
MAX_RERUN=5
MAX_VERIFY_NOTES=3

verify=1
for arg in "$@"; do
  case "$arg" in
    --no-verify) verify=0 ;;
    *)
      echo "usage: scripts/status.sh [--no-verify]" >&2
      exit 64
      ;;
  esac
done

# capped <max> <what>: prints stdin up to max lines, then "... N more <what>".
capped() {
  local max=$1 what=$2 text count
  text=$(cat)
  [[ -n "$text" ]] || return 0
  count=$(printf '%s\n' "$text" | wc -l | tr -d ' ')
  printf '%s\n' "$text" | head -n "$max"
  ((count > max)) && echo "... $((count - max)) more $what"
  return 0
}

# gate.sh --commit on a detached HEAD commits to no branch.
if git rev-parse --git-dir >/dev/null 2>&1 && ! git symbolic-ref -q HEAD >/dev/null; then
  echo "WARNING: detached HEAD at $(git rev-parse --short HEAD); commits go to no branch. Check out a branch first (git switch -c <name>)."
fi

recorded=""
if [[ -f "$FILE" ]]; then
  recorded=$(sed -n 's/^- HEAD: \([0-9a-f]\{7,\}\).*/\1/p' "$FILE" | head -n 1)
  date=$(sed -n 's/^- Date: //p' "$FILE" | head -n 1)
  if [[ -n "$recorded" ]]; then
    echo "== handoff ${date:-undated} at $(git rev-parse --short "$recorded" 2>/dev/null || echo "$recorded")"
    # Only the sections the Senior Dev fills in, skipping empty ones.
    awk '
      /^## (Decisions pending|Open items|Next step)/ { section = substr($0, 4); shown = 0; next }
      /^## / { section = ""; next }
      section != "" && NF {
        if (!shown) { print section ":"; shown = 1 }
        print "  " $0
      }
    ' "$FILE" | capped "$MAX_NOTES" "lines in $FILE"
  else
    echo "== handoff ($FILE, not from handoff.sh)"
    grep -v '^[[:space:]]*$' "$FILE" | capped "$MAX_NOTES" "lines in $FILE"
  fi
else
  echo "== handoff: none ($FILE missing)"
fi

if [[ -n "$recorded" ]] && git cat-file -e "$recorded^{commit}" 2>/dev/null; then
  commits=$(git log --format='%h %s' "$recorded..HEAD" -- . ":(exclude)$FILE")
  echo "== commits since handoff: $(printf '%s' "$commits" | grep -c .)"
else
  commits=$(git log --format='%h %s' -n "$MAX_COMMITS" 2>/dev/null)
  echo "== latest commits"
fi
printf '%s' "$commits" | capped "$MAX_COMMITS" commits

changed=$(git status --short)
echo "== working tree: $(printf '%s' "$changed" | grep -c .) changed"
printf '%s' "$changed" | capped "$MAX_STATUS" files

python3 "$ROOT/scripts/review.py" queue list 2>/dev/null | tail -n 1
if ((verify)); then
  out=$("$ROOT/scripts/verify.sh" 2>&1)
  printf '%s\n' "$out" | grep -E '^NOTE ' | capped "$MAX_VERIFY_NOTES" "NOTE lines"
  printf '%s\n' "$out" | grep -E '^RERUN:' | capped "$MAX_RERUN" "RERUN lines"
  verdict=$(printf '%s\n' "$out" | grep -E '^VERIFY:' | tail -n 1)
  # No VERIFY line means verify.sh itself broke: show its last line instead.
  printf '%s\n' "${verdict:-$(printf '%s\n' "$out" | tail -n 1)}"
else
  echo "VERIFY: skipped (--no-verify)"
fi
