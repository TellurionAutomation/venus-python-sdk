#!/usr/bin/env bash
# Runs every project check quietly: one line per step, failure tails only.
#
# Usage:
#   scripts/verify.sh               every component
#   scripts/verify.sh <component>   one component (see --list)
#   scripts/verify.sh --full        also runs tests marked `slow` and builds
#   scripts/verify.sh --list        prints the components and exits
#
# Prints one line per step (OK or FAIL plus a short tail), then a RERUN line
# for each failed step (a command, run from the repo root, that reproduces just
# that failure, scoped to the failing tests or files where the tool reports
# them; built by scripts/rerun.py), and ends with one line:
#   VERIFY: PASS
#   VERIFY: FAIL <step>, <step>
# Exit status is non-zero if any step fails.
#
# Out of the box this auto-detects components: the repo root and each
# top-level directory that has a pyproject.toml / requirements.txt (Python) or
# a package.json (Node). It runs whichever standard tools each one has
# installed. The root's Python checks skip the other components' folders and
# the template's own files (.claude/ and the scripts it ships), so those are
# never checked twice or under the wrong config. Once the layout settles, set AUTO_DETECT=0 and write explicit
# steps in project_checks(): explicit is faster and can't guess wrong.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TAIL_LINES="${VERIFY_TAIL_LINES:-25}"
AUTO_DETECT=0
EXPLICIT_COMPONENTS=(sdk planner)
# Python scripts that ship with the agent template. The root component's
# checks skip them; a project's own scripts/*.py are still checked.
TEMPLATE_SCRIPTS="brief changes rerun review review_tier usage_audit"
# No ANSI colors: escape codes are noise in an agent's context. CI=true makes
# test runners run once instead of watching.
export NO_COLOR=1 FORCE_COLOR=0 CI=true

full=0
list=0
only=""
for arg in "$@"; do
  case "$arg" in
    --full) full=1 ;;
    --list) list=1 ;;
    -*)
      echo "unknown argument: $arg" >&2
      exit 64
      ;;
    *) only="$arg" ;;
  esac
done

failed=()
reruns=()
selected=0
ran=0

# step <name> <dir> <command...>: runs the command in dir, prints one line.
step() {
  local name=$1 dir=$2
  shift 2
  local out
  ran=$((ran + 1))
  if out=$(cd "$dir" && "$@" 2>&1); then
    printf 'OK    %s\n' "$name"
  else
    printf 'FAIL  %s\n' "$name"
    printf '%s\n' "$out" | tail -n "$TAIL_LINES" | sed 's/^/      /'
    failed+=("$name")
    reruns+=("$(rerun_command "$dir" "$out" "$@")")
  fi
}

# rerun_command <dir> <output> <command...>: the RERUN command for a failure.
rerun_command() {
  local dir=$1 out=$2
  shift 2
  if command -v python3 >/dev/null 2>&1 &&
    printf '%s\n' "$out" | python3 "$ROOT/scripts/rerun.py" "$ROOT" "$dir" "$@" 2>/dev/null; then
    return
  fi
  printf 'cd %q &&' "$dir"
  printf ' %q' "$@"
  printf '\n'
}

# missing <name> <reason>: a component that exists but isn't set up yet.
missing() {
  ran=$((ran + 1))
  printf 'FAIL  %s (not set up yet: %s)\n' "$1" "$2"
  failed+=("$1")
}

# wants <component>: true if this run should check the component.
wants() {
  [[ -z "$only" || "$only" == "$1" ]] || return 1
  selected=$((selected + 1))
}

# ---- Auto-detected checks ------------------------------------------------

# pytest exits 5 when it collects no tests; that isn't a failure here.
run_pytest() {
  "$@"
  local status=$?
  ((status == 5)) && return 0
  return "$status"
}

# mypy fails when every file is excluded (a project with no Python code yet
# beyond the template's); that isn't a failure here either.
run_mypy() {
  local out status
  out=$("$@" 2>&1)
  status=$?
  if ((status != 0)) && [[ "$out" == "There are no .py[i] files in directory"* ]]; then
    return 0
  fi
  [[ -n "$out" ]] && printf '%s\n' "$out"
  return "$status"
}

uses_mypy() {
  [[ -f "$1/mypy.ini" || -f "$1/.mypy.ini" ]] ||
    grep -q '^\[tool\.mypy' "$1/pyproject.toml" 2>/dev/null ||
    grep -q '^\[mypy' "$1/setup.cfg" 2>/dev/null
}

# root_skips: the repo-relative paths the root component's checks leave out:
# the template's own files and every other detected component's folder.
root_skips() {
  local script cname cdir
  printf '.claude\n'
  for script in $TEMPLATE_SCRIPTS; do
    [[ -f "$ROOT/scripts/$script.py" ]] && printf 'scripts/%s.py\n' "$script"
  done
  while IFS='|' read -r cname _ cdir; do
    [[ -n "$cname" && "$cdir" != "$ROOT" ]] && printf '%s\n' "${cdir#"$ROOT"/}"
  done <<<"$components"
}

# py_tool <dir> <name>: prints how to run a Python tool for a component: from
# its .venv, else the repo root's .venv, else by name from PATH (Poetry or
# conda shells, system installs). Fails if it's nowhere.
py_tool() {
  local candidate
  for candidate in "$1/.venv/bin/$2" "$ROOT/.venv/bin/$2"; do
    if [[ -x "$candidate" ]]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  command -v "$2" >/dev/null 2>&1 && printf '%s\n' "$2"
}

python_checks() {
  local name=$1 dir=$2 path pattern="" pytest black ruff mypy=""
  # Exclusions, each one argument (rerun.py drops trailing path arguments).
  local pytest_skip=() black_skip=() ruff_skip=() mypy_skip=()
  if [[ "$dir" == "$ROOT" ]]; then
    while IFS= read -r path; do
      [[ -n "$path" ]] || continue
      pytest_skip+=("--ignore=$path")
      ruff_skip+=("--extend-exclude=./$path")
      # shellcheck disable=SC2016 # escapes regex characters, $ included
      pattern="${pattern:+$pattern|}$(printf '%s' "$path" | sed 's/[].\\*^$()+?{}|[]/\\&/g')"
    done <<<"$(root_skips | sort -u)"
    if [[ -n "$pattern" ]]; then
      black_skip=("--force-exclude=^/($pattern)(/|$)")
      mypy_skip=("--exclude=^($pattern)(/|$)")
    fi
  fi
  pytest=$(py_tool "$dir" pytest)
  black=$(py_tool "$dir" black)
  ruff=$(py_tool "$dir" ruff)
  # Strictness comes from the project's mypy config, not from this script.
  uses_mypy "$dir" && mypy=$(py_tool "$dir" mypy)
  if [[ -z "$pytest$black$ruff$mypy" ]]; then
    missing "$name" "no pytest, black, ruff or mypy in a .venv ($name or the repo root) or on PATH"
    return
  fi
  if [[ -n "$pytest" ]]; then
    if ((full)); then
      step "$name pytest" "$dir" run_pytest "$pytest" -q --tb=line -rfE -p no:cacheprovider \
        ${pytest_skip[@]+"${pytest_skip[@]}"}
    else
      step "$name pytest" "$dir" run_pytest "$pytest" -q --tb=line -rfE -p no:cacheprovider \
        ${pytest_skip[@]+"${pytest_skip[@]}"} -m "not slow"
    fi
  fi
  # black without -q, so a failure names the files it would reformat.
  [[ -n "$black" ]] && step "$name black" "$dir" "$black" --check \
    ${black_skip[@]+"${black_skip[@]}"} .
  [[ -n "$ruff" ]] && step "$name ruff" "$dir" "$ruff" check -q --output-format=concise \
    ${ruff_skip[@]+"${ruff_skip[@]}"} .
  if [[ -n "$mypy" ]]; then
    step "$name mypy" "$dir" run_mypy "$mypy" --no-error-summary \
      --exclude '(^|/)(\.venv|build|dist|node_modules)/' ${mypy_skip[@]+"${mypy_skip[@]}"} .
  fi
}

# has_script <dir> <name>: true if package.json defines a real script.
has_script() {
  (cd "$1" && node -e '
    const s = (require("./package.json").scripts || {})[process.argv[1]];
    process.exit(s && !/no test specified/.test(s) ? 0 : 1);
  ' "$2") 2>/dev/null
}

# script_uses <dir> <name> <word>: true if the package.json script mentions word.
script_uses() {
  (cd "$1" && node -e '
    const s = (require("./package.json").scripts || {})[process.argv[1]] || "";
    process.exit(s.includes(process.argv[2]) ? 0 : 1);
  ' "$2" "$3") 2>/dev/null
}

node_checks() {
  local name=$1 dir=$2 bin="$2/node_modules/.bin"
  if [[ ! -d "$dir/node_modules" ]]; then
    missing "$name" "no node_modules in $name (run npm install)"
    return
  fi
  if has_script "$dir" test; then
    if script_uses "$dir" test vitest; then
      step "$name test" "$dir" npm run -s test -- --reporter=dot
    else
      step "$name test" "$dir" npm run -s test
    fi
  fi
  if has_script "$dir" typecheck; then
    step "$name typecheck" "$dir" npm run -s typecheck
  elif [[ -f "$dir/tsconfig.json" && -x "$bin/tsc" ]]; then
    if grep -q '"references"' "$dir/tsconfig.json"; then
      step "$name tsc" "$dir" "$bin/tsc" -b
    else
      step "$name tsc" "$dir" "$bin/tsc" --noEmit
    fi
  fi
  if has_script "$dir" lint; then
    step "$name lint" "$dir" npm run -s lint
  elif [[ -x "$bin/eslint" ]] && ls "$dir"/eslint.config.* "$dir"/.eslintrc* >/dev/null 2>&1; then
    step "$name eslint" "$dir" "$bin/eslint" .
  fi
  if has_script "$dir" format:check; then
    step "$name format" "$dir" npm run -s format:check
  elif [[ -x "$bin/prettier" ]]; then
    step "$name prettier" "$dir" "$bin/prettier" --check .
  fi
  ((full)) && has_script "$dir" build && step "$name build" "$dir" npm run -s build
}

# Prints "name|kind|dir" for each detected component.
detect_components() {
  local dir name
  for dir in "$ROOT" "$ROOT"/*/; do
    dir="${dir%/}"
    name="$(basename "$dir")"
    [[ "$dir" == "$ROOT" ]] && name=root
    [[ "$name" == node_modules ]] && continue
    if [[ -f "$dir/pyproject.toml" || -f "$dir/requirements.txt" ]]; then
      printf '%s|python|%s\n' "$name" "$dir"
    fi
    [[ -f "$dir/package.json" ]] && printf '%s|node|%s\n' "$name" "$dir"
  done
}

# ---- Project checks: edit this section per project -----------------------
#
# Add steps that auto-detection can't know about, or set AUTO_DETECT=0 above
# and list every step here. Wrap each component in `if wants <name>` so
# `scripts/verify.sh <name>` still works. Examples:
#
#   if wants backend; then
#     step "backend pytest" "$ROOT/backend" .venv/bin/pytest -q --tb=short -m "not slow"
#     step "backend mypy" "$ROOT/backend" .venv/bin/mypy --strict app tests
#   fi
#   if wants e2e && ((full)); then
#     step "e2e" "$ROOT/frontend" npx playwright test
#   fi
# Python tools: .venv/bin (a native venv), else .venv-mac/bin. The shared
# .venv may be a Windows venv (Scripts/, no bin/), so Mac and Linux use their own.
py_bin() {
  local dir
  for dir in "$ROOT/.venv/bin" "$ROOT/.venv-mac/bin"; do
    [[ -x "$dir/$1" ]] && { printf '%s\n' "$dir/$1"; return 0; }
  done
  return 1
}

# The checks the README lists: pytest, ruff check src/ tests/, mypy src/.
project_checks() {
  wants sdk || return 0
  local pytest ruff mypy
  if ! pytest=$(py_bin pytest) || ! ruff=$(py_bin ruff) || ! mypy=$(py_bin mypy); then
    missing sdk "no pytest, ruff and mypy in .venv/bin or .venv-mac/bin; run: python3 -m venv .venv-mac && .venv-mac/bin/pip install -e '.[dev]'"
    return 0
  fi
  # -o addopts= drops the coverage report, which would fill the failure tail.
  step "sdk pytest" "$ROOT" run_pytest "$pytest" -q -p no:cacheprovider --tb=short -o addopts=
  step "sdk ruff" "$ROOT" "$ruff" check --no-cache -q src/ tests/
  step "sdk mypy" "$ROOT" "$mypy" src/
}

planner_checks() {
  wants planner || return 0
  local pytest ruff mypy python dir="$ROOT/packages/venus_run_planner"
  if ! python=$(py_bin python) || ! pytest=$(py_bin pytest) || ! ruff=$(py_bin ruff) || ! mypy=$(py_bin mypy); then
    missing planner "no pytest, ruff and mypy in .venv/bin or .venv-mac/bin; run: python3 -m venv .venv-mac && .venv-mac/bin/pip install -e '.[dev]' -e 'packages/venus_run_planner[dev]'"
    return 0
  fi
  # Coverage runs with no terminal table (it would fill the failure tail); the gate checks the JSON report.
  step "planner pytest" "$dir" "$pytest" -q -p no:cacheprovider --tb=short -o addopts= \
    --cov=venus_run_planner --cov-branch --cov-report=json
  step "planner coverage" "$dir" "$python" tools/coverage_gate.py
  step "planner ruff" "$dir" "$ruff" check --no-cache -q src/ planner_tests/ tools/
  step "planner mypy" "$dir" "$mypy" src/ tools/
}

# ---------------------------------------------------------------------------

components=""
((AUTO_DETECT)) && components="$(detect_components)"

if ((list)); then
  [[ -n "$components" ]] && printf '%s\n' "$components" | cut -d'|' -f1,2 | tr '|' ' '
  printf '%s\n' "${EXPLICIT_COMPONENTS[@]}"
  exit 0
fi

while IFS='|' read -r name kind dir; do
  [[ -n "$name" ]] || continue
  wants "$name" || continue
  "${kind}_checks" "$name" "$dir"
done <<<"$components"

project_checks
planner_checks

if ((selected == 0)) && [[ -n "$only" ]]; then
  echo "no component named '$only'. Components: $(printf '%s\n' "$components" | cut -d'|' -f1 | sort -u | tr '\n' ' ')${EXPLICIT_COMPONENTS[*]}" >&2
  exit 64
fi
if ((ran == 0)); then
  missing checks "nothing ran; add steps to project_checks in scripts/verify.sh"
fi

echo
if ((${#failed[@]})); then
  for rerun in ${reruns[@]+"${reruns[@]}"}; do
    printf 'RERUN: %s\n' "$rerun"
  done
  summary=""
  for name in "${failed[@]}"; do
    summary="${summary:+$summary, }$name"
  done
  echo "VERIFY: FAIL $summary"
  exit 1
fi
echo "VERIFY: PASS"
