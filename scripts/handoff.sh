#!/usr/bin/env bash
# Writes docs/handoff.md for the next session: the facts a script can gather,
# then empty sections for the Senior Dev to fill in with Edit.
#
# Usage:
#   scripts/handoff.sh [--no-verify]   overwrite docs/handoff.md
#   scripts/handoff.sh --commit        commit docs/handoff.md and
#                                      .claude/review/rejected.md, nothing else
#
# The file records the HEAD hash, so scripts/status.sh can list the commits
# made since. It also lists the commits since the previous handoff, the
# VERIFY line (skipped with --no-verify) and the review queue. Prints one
# line: HANDOFF: written ..., or COMMITTED <hash> / NOTHING TO COMMIT.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1
FILE=docs/handoff.md
MAX_COMMITS=30

verify=1
commit=0
for arg in "$@"; do
  case "$arg" in
    --no-verify) verify=0 ;;
    --commit) commit=1 ;;
    *)
      echo "usage: scripts/handoff.sh [--no-verify] | --commit" >&2
      exit 64
      ;;
  esac
done

if ((commit)); then
  paths=("$FILE")
  [[ -f .claude/review/rejected.md ]] && paths+=(.claude/review/rejected.md)
  git add -- "${paths[@]}"
  if git diff --cached --quiet -- "${paths[@]}"; then
    echo "NOTHING TO COMMIT"
    exit 0
  fi
  if out=$(git commit -q -m "Handoff notes" -- "${paths[@]}" 2>&1); then
    echo "COMMITTED $(git rev-parse --short HEAD)"
    exit 0
  fi
  echo "COMMIT FAILED"
  printf '%s\n' "$out" | tail -n 15 | sed 's/^/      /'
  exit 1
fi

head_hash=$(git rev-parse -q --verify HEAD) || {
  echo "HANDOFF: no commits yet; commit something first" >&2
  exit 1
}

# The previous handoff's commit, if it still exists.
previous=""
if [[ -f "$FILE" ]]; then
  previous=$(sed -n 's/^- HEAD: \([0-9a-f]\{7,\}\).*/\1/p' "$FILE" | head -n 1)
  if [[ -n "$previous" ]] && ! git cat-file -e "$previous^{commit}" 2>/dev/null; then
    previous=""
  fi
fi
if [[ -n "$previous" ]]; then
  commits=$(git log --format='- %h %s' "$previous..HEAD" -- . ":(exclude)$FILE")
  since="since the last handoff"
else
  commits=$(git log --format='- %h %s' -n 10)
  since="(no earlier handoff, so the last 10)"
fi
count=$(printf '%s' "$commits" | grep -c '^- ')

verify_line="VERIFY: skipped (--no-verify)"
if ((verify)); then
  verify_line=$("$ROOT/scripts/verify.sh" 2>&1 | tail -n 1)
fi
queue_line=$(python3 "$ROOT/scripts/review.py" queue list 2>/dev/null | tail -n 1)

mkdir -p docs
{
  echo "# Handoff"
  echo
  echo "Written by scripts/handoff.sh. Fill in the last three sections with Edit."
  echo
  echo "- Date: $(date +%Y-%m-%d)"
  echo "- HEAD: $head_hash $(git log -1 --format=%s)"
  echo "- $verify_line"
  echo "- ${queue_line:-QUEUE: unknown}"
  echo
  echo "## Commits $since"
  echo
  if ((count == 0)); then
    echo "- none"
  else
    printf '%s\n' "$commits" | head -n "$MAX_COMMITS"
    ((count > MAX_COMMITS)) && echo "- ... and $((count - MAX_COMMITS)) more"
  fi
  echo
  echo "## Decisions pending"
  echo
  echo "## Open items"
  echo
  echo "## Next step"
} >"$FILE"

echo "HANDOFF: written $FILE (HEAD $(git rev-parse --short HEAD), $count commits, $verify_line)"
