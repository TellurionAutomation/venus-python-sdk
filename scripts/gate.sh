#!/usr/bin/env bash
# Senior Dev's acceptance gate for a specialist's work.
#
# Shows what changed since HEAD (tracked and untracked), flags any file outside
# the brief, runs scripts/verify.sh, prints one GATE verdict line, and ends
# with one REVIEW line (always, batch or skip) from scripts/review_tier.py.
#
# Usage:
#   scripts/gate.sh [--commit "message" [--reviewed]] <allowed path or glob>...
#   scripts/gate.sh 'src/providers/weather*' web/src/tiles/weather/
#
# A trailing slash allows a whole directory. So does a bare name of an
# existing directory (`backend` reads as `backend/`), as in brief.py.
# Arguments after `--` are passed to verify.sh:
#   scripts/gate.sh web/ -- web --full
#
# --commit "message" commits every changed file on GATE: PASS and prints
# COMMITTED <short hash>. GATE: REVIEW, FAIL or NOTHING TO REVIEW never commit.
# On PASS it also follows the review tier:
#   skip    commit.
#   batch   queue the files for the next batch review (scripts/review.py
#           queue add, with the message as the note), then commit. If queueing
#           fails, print COMMIT HELD and don't commit.
#   always  don't commit: the review packet needs the uncommitted diff. Review
#           it, then rerun with --commit "message" --reviewed.
# Files under .claude/review/ are review bookkeeping: never out of scope, not
# counted by the review tier, and committed along with the change (the queue
# file itself is gitignored).
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

allowed=()
verify_args=()
commit_msg=""
commit=0
reviewed=0
while (($#)); do
  case "$1" in
    --)
      shift
      verify_args=("$@")
      break
      ;;
    --commit)
      if (($# < 2)) || [[ -z "$2" ]]; then
        echo "--commit needs a message" >&2
        exit 64
      fi
      commit=1
      commit_msg=$2
      shift 2
      continue
      ;;
    --reviewed) reviewed=1 ;;
    *)
      # zsh doesn't word-split an unquoted $VAR, so several paths can arrive
      # as one argument. Split one that names nothing and holds whitespace.
      parts=("$1")
      if [[ "$1" == *[[:space:]]* && ! -e "$1" ]]; then
        read -r -d '' -a parts <<<"$1"
      fi
      for part in "${parts[@]}"; do
        # A bare existing folder means the folder, as brief.py reads it.
        if [[ "$part" != */ && "$part" != *[*?[]* && -d "$part" ]]; then
          allowed+=("$part/")
        else
          allowed+=("$part")
        fi
      done
      ;;
  esac
  shift
done

if ((${#allowed[@]} == 0)); then
  echo "usage: scripts/gate.sh [--commit \"message\" [--reviewed]] <allowed path or glob>... [-- verify args]" >&2
  exit 64
fi

# review_tier: prints the REVIEW line. Errors count as "always".
review_tier() {
  if command -v python3 >/dev/null 2>&1; then
    python3 "$ROOT/scripts/review_tier.py"
  else
    echo "REVIEW: always (python3 not found, so the tier is unknown)"
  fi
}

in_scope() {
  local file=$1 pattern
  [[ "$file" == .claude/review/* ]] && return 0
  for pattern in "${allowed[@]}"; do
    if [[ "$pattern" == */ ]]; then
      [[ "$file" == "$pattern"* ]] && return 0
    else
      # shellcheck disable=SC2053  # pattern is intentionally a glob
      [[ "$file" == $pattern ]] && return 0
    fi
  done
  return 1
}

echo "== changes since HEAD"
git --no-pager diff --stat HEAD | tail -n 30
# Plain while-read loops: macOS ships bash 3.2, which has no mapfile.
untracked=$(git ls-files --others --exclude-standard)
while IFS= read -r file; do
  [[ -n "$file" ]] || continue
  printf ' %s (new, %s lines)\n' "$file" "$(wc -l <"$file" | tr -d ' ')"
done <<<"$untracked"

changed_count=0
changed=()
out_of_scope=()
while IFS= read -r file; do
  [[ -n "$file" ]] || continue
  [[ "$file" == .claude/review/* ]] && continue
  changed+=("$file")
  changed_count=$((changed_count + 1))
  in_scope "$file" || out_of_scope+=("$file")
done < <(printf '%s\n%s\n' "$(git diff --name-only HEAD)" "$untracked" | sort -u)

echo
echo "== scope"
if ((changed_count == 0)); then
  echo "no changes"
elif ((${#out_of_scope[@]})); then
  printf 'OUTSIDE BRIEF  %s\n' ${out_of_scope[@]+"${out_of_scope[@]}"}
else
  echo "all $changed_count changed files are in scope"
fi

if ((changed_count == 0)); then
  echo
  echo "GATE: NOTHING TO REVIEW"
  review_tier
  exit 1
fi

echo
echo "== verify"
# The ${a[@]+...} form keeps bash 3.2 from calling an empty array unbound.
"$ROOT/scripts/verify.sh" ${verify_args[@]+"${verify_args[@]}"}
verify_status=$?

# The tier describes the uncommitted diff, so work it out before committing.
tier_line=$(review_tier)

echo
if ((verify_status != 0)); then
  echo "GATE: FAIL (checks)"
  status=1
elif ((${#out_of_scope[@]})); then
  echo "GATE: REVIEW (files outside brief; read those diffs)"
  status=2
else
  echo "GATE: PASS"
  status=0
fi

if ((commit)); then
  out=""
  if ((status != 0)); then
    echo "NOT COMMITTED (gate did not pass)"
  elif [[ "$tier_line" == "REVIEW: always"* ]] && ((!reviewed)); then
    echo "NOT COMMITTED (review first: scripts/review.py packet, then rerun with --commit \"...\" --reviewed)"
  elif [[ "$tier_line" == "REVIEW: batch"* ]] && ((!reviewed)) &&
    ! out=$(python3 "$ROOT/scripts/review.py" queue add \
      "${changed[@]}" -m "$commit_msg" 2>&1); then
    # Committing unqueued batch work would skip its review entirely.
    echo "COMMIT HELD (could not queue for review)"
    printf '%s\n' "$out" | tail -n 3 | sed 's/^/      /'
    status=1
  else
    [[ -n "$out" ]] && printf '%s\n' "$out"
    [[ -d .claude/review ]] && changed+=(.claude/review)
    if out=$(git add -A -- "${changed[@]}" 2>&1) &&
      out=$(git commit -q -m "$commit_msg" 2>&1); then
      echo "COMMITTED $(git rev-parse --short HEAD)"
    else
      echo "COMMIT FAILED"
      printf '%s\n' "$out" | tail -n 15 | sed 's/^/      /'
      status=1
    fi
  fi
fi

echo "$tier_line"
exit "$status"
