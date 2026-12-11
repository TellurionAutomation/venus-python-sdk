#!/usr/bin/env bash
# PostToolUse hook: formats and lints the one file Claude just edited.
#
# Formatting is fixed silently. Lint problems that can't be auto-fixed are
# printed to stderr with exit code 2, which hands them back to Claude so it
# fixes them right away instead of finding them at verify time.
#
# Tools are found per file, so this works for a single-root repo and for one
# with several components (backend/, frontend/, ...):
#   Python   ruff, and black if the project configures it (see uses_black),
#            from the nearest .venv (the file's project, then the repo
#            root), else from PATH.
#   JS/TS    prettier and eslint from the nearest node_modules/.bin. CSS,
#   and co.  JSON, Markdown, HTML and YAML get prettier only. Files with no
#            node_modules above them are left alone.
# Files outside the repo or in .venv/node_modules, and tools that aren't
# installed, are skipped silently. Add other languages to the case below.
set -uo pipefail

ROOT="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"

# Hooks use only the standard library: HOOK_PYTHON if set, else python3.
if [[ -n "${HOOK_PYTHON:-}" && -x "$HOOK_PYTHON" ]]; then
  PY="$HOOK_PYTHON"
elif ! PY=$(command -v python3); then
  exit 0
fi

# The hook payload arrives as JSON on stdin; pull out tool_input.file_path.
file=$("$PY" -c 'import json, sys; print(json.load(sys.stdin).get("tool_input", {}).get("file_path", ""))' 2>/dev/null)
[[ -n "$file" && -f "$file" ]] || exit 0
case "$file" in
  */node_modules/* | */.venv/* | */.git/*) exit 0 ;;
  "$ROOT"/*) ;;
  *) exit 0 ;;
esac

# nearest_dir <name>: the closest directory, from the file up to the repo
# root, that contains <name>.
nearest_dir() {
  local dir
  dir=$(dirname "$file")
  while :; do
    if [[ -e "$dir/$1" ]]; then
      printf '%s\n' "$dir"
      return 0
    fi
    [[ "$dir" == "$ROOT" || "$dir" == / ]] && return 1
    dir=$(dirname "$dir")
  done
}

# py_tool <name>: prints the path of a Python tool for this file's project.
py_tool() {
  local candidate
  for candidate in "$project/.venv/bin/$1" "$ROOT/.venv/bin/$1"; do
    if [[ -x "$candidate" ]]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  command -v "$1"
}

# uses_black <dir>...: whether any of the dirs configures black: a [tool.black]
# section, or black named as a dependency in pyproject.toml, setup.cfg or a
# requirements file. A project formatted some other way (ruff format, or
# nothing) would otherwise see every file it touches reformatted.
uses_black() {
  local dir
  for dir in "$@"; do
    grep -q '^\[tool\.black\]' "$dir/pyproject.toml" 2>/dev/null && return 0
    grep -qE "[\"']black[][<>=~!; \"']" "$dir/pyproject.toml" "$dir/setup.cfg" 2>/dev/null && return 0
    grep -qE '^[[:space:]]*black([][<>=~!; ]|$)' "$dir/setup.cfg" "$dir"/requirements*.txt 2>/dev/null && return 0
  done
  return 1
}

problems=""
status=0
case "$file" in
  *.py | *.pyi)
    project=$(nearest_dir pyproject.toml) || project=$ROOT
    cd "$project" || exit 0
    # ruff first: its fixes can leave formatting to clean up. Unused imports
    # and variables (F401, F841) are neither fixed nor reported here: an
    # import added in one edit is often used only in the next, and deleting
    # it would break that edit. verify.sh's ruff step still catches leftovers.
    if ruff=$(py_tool ruff); then
      problems=$("$ruff" check -q --fix --unfixable F401,F841 --ignore F401,F841 "$file" 2>&1) || status=1
    fi
    if uses_black "$project" "$ROOT" && black=$(py_tool black); then
      "$black" -q "$file" 2>/dev/null
    fi
    ;;
  *.ts | *.tsx | *.js | *.jsx | *.mjs | *.cjs | *.vue | *.svelte | *.css | *.scss | *.json | *.md | *.html | *.yaml | *.yml)
    project=$(nearest_dir node_modules) || exit 0
    bin="$project/node_modules/.bin"
    cd "$project" || exit 0
    [[ -x "$bin/prettier" ]] && "$bin/prettier" --write --ignore-unknown "$file" >/dev/null 2>&1
    case "$file" in
      *.ts | *.tsx | *.js | *.jsx | *.mjs | *.cjs | *.vue | *.svelte)
        if [[ -x "$bin/eslint" ]]; then
          if ls "$project"/eslint.config.* >/dev/null 2>&1; then
            problems=$("$bin/eslint" --fix --no-warn-ignored "$file" 2>&1) || status=1
          elif ls "$project"/.eslintrc* >/dev/null 2>&1; then
            problems=$("$bin/eslint" --fix "$file" 2>&1) || status=1
          fi
        fi
        ;;
    esac
    ;;
esac

if ((status)); then
  printf 'Lint problems in %s (formatting was already fixed):\n%s\n' \
    "${file#"$ROOT"/}" "$(printf '%s\n' "$problems" | head -n 20)" >&2
  exit 2
fi
exit 0
