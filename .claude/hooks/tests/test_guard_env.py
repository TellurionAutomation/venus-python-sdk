"""Exercises guard_env.sh: blocks reads and edits of .env files and repo-wide grep."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1]
GUARD = str(HOOKS / "guard_env.sh")

tmp = os.path.realpath(tempfile.mkdtemp())
for d in ("frontend/src", "backend/app", "docs", "scripts"):
    os.makedirs(os.path.join(tmp, d))
Path(tmp, ".env").write_text("X=1\n")
Path(tmp, ".env.example").write_text("X=\n")
Path(tmp, "backend", ".env.local").write_text("X=1\n")

ENV = ".env"
names_block = [
    ENV,
    "./" + ENV,
    "foo/" + ENV,
    "~/" + ENV,
    " " + ENV,
    "=" + ENV,
    ENV + ".local",
    ".ENV",
]
names_allow = ["import.meta.env.VITE_X", "process.env.FOO", ENV + ".example"]
names_block2 = [ENV + ".examplefoo", ENV + ".example.local"]
fails = 0


def run(payload, env_extra=None, raw=None):
    """Runs guard_env.sh with a JSON payload and returns its exit code.

    Args:
        payload: Hook input dict, used when raw is None.
        env_extra: Environment variables to add or override.
        raw: Exact stdin text, overriding the JSON payload.

    Returns:
        The hook's exit code.
    """
    env = dict(os.environ, CLAUDE_PROJECT_DIR=tmp)
    env.update(env_extra or {})
    result = subprocess.run(
        ["/bin/bash", GUARD],
        input=raw if raw is not None else json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp,
        check=False,
    )
    return result.returncode


def tool(name, **kwargs):
    """Builds a hook payload for a tool call.

    Args:
        name: The tool name, such as Read or Bash.
        **kwargs: The tool input fields.

    Returns:
        A dict in the shape Claude Code sends to hooks.
    """
    return {"tool_name": name, "tool_input": kwargs}


def check(label, got, want):
    """Prints one OK or FAIL line and counts failures.

    Args:
        label: Short description of the case.
        got: The exit code the hook returned.
        want: The exit code the case expects.
    """
    global fails
    ok = got == want
    fails += not ok
    print("OK  " if ok else "FAIL", got, want, label)


for name in names_block + names_block2:
    check("Read " + repr(name), run(tool("Read", file_path=name)), 2)
for name in names_allow:
    check("Read " + repr(name), run(tool("Read", file_path=name)), 0)
check("MultiEdit", run(tool("MultiEdit", file_path="/x/" + ENV, edits=[])), 2)
check("NotebookEdit", run(tool("NotebookEdit", notebook_path="/x/" + ENV)), 2)
check(
    "content ignored", run(tool("Edit", file_path="a.md", new_string="see " + ENV)), 0
)
check("malformed", run(None, raw="not json"), 2)
check("empty", run(None, raw=""), 2)
check("list payload", run(None, raw="[1]"), 2)
check(
    "no python",
    run(
        tool("Bash", command="ls"),
        {"HOOK_PYTHON": "/nonexistent", "PATH": "/nonexistent"},
    ),
    2,
)
check(
    "python3 fallback",
    run(tool("Bash", command="ls"), {"HOOK_PYTHON": "/nonexistent"}),
    0,
)

allowed = [
    "grep -rn foo frontend/src",
    "grep -rn foo backend/app",
    "grep -n foo README.md",
    "grep -rn foo frontend",
    "cd frontend && grep -rn foo src",
    "grep -rn foo docs scripts",
    "grep -rln --include=*.py foo .",
    "grep -r --exclude=*env* foo .",
    "git grep -n foo",
    "grep -rn foo /etc",
    "cd docs && grep -rn foo",
    "echo hi; cd frontend/src; grep -rn foo .",
    "grep -rn -e foo frontend/src",
    "grep -rn foo frontend/src > /dev/null 2>&1",
]
blocked = [
    "grep -rn foo .",
    "grep -rn foo",
    "grep -R foo .",
    "grep --recursive foo .",
    "grep -rn foo backend",
    "grep -rn foo backend/",
    "grep -r foo ..",
    "grep -r foo /",
    "grep -rn foo *",
    "grep -rin foo ./",
    "cd backend && grep -rn foo",
    "cd backend && grep -rn foo .",
    "egrep -r foo .",
    "fgrep -r foo .",
    "grep -d recurse foo .",
    "grep -r --exclude=*.py foo .",
    "grep -rn -e foo",
    "grep -nr foo $PWD",
    "echo x | grep -r foo",
    "ls; grep -rn foo . | head",
    "grep -r API_KEY 2>/dev/null",
    "grep -r X . 2>&1 | head",
    "# check\ngrep -r SECRET .",
    "for f in $(ls); do grep -r foo . ; done",
    "case x in a) grep -r foo .;; esac",
    "(ls)&&grep -r foo .",
]
# /private holds the temp folder on macOS only; Linux has no /private.
if os.path.isdir("/private"):
    blocked.append("ls; grep -rn foo /private")
allowed += [
    "grep -rn foo frontend/src 2>/dev/null",
    "grep -rn foo backend/app | head",
    "cd frontend && npx vitest run",
    "grep -rn foo frontend/src 2>&1 | head",
]
# .env inside quoted text that is not a file operand or inline code.
allowed += [
    'scripts/gate.sh --commit "Read DB url from ' + ENV + '" backend/',
    'grep -n "load_dotenv(' + ENV + ')" backend/a.py',
    'python3 scripts/review.py reject a.py "reads ' + ENV + ' directly" "intended"',
    "git commit -m 'load " + ENV + " lazily'",
    'grep -e "' + ENV + '" backend/a.py',
    'sed -n "/' + ENV + '/p" README.md',
    'echo "see ' + ENV + '.example"',
]
blocked += [
    "cat " + ENV,
    "head " + ENV + ".local",
    "less ./config/" + ENV,
    "python3 -c \"open('" + ENV + "').read()\"",
    "source " + ENV,
    "cp " + ENV + " /tmp/x",
    "grep foo " + ENV,
    # Quoted, but still a file operand, a redirect or code that runs.
    'cat "' + ENV + '"',
    "cat '" + ENV + "'",
    'grep foo "' + ENV + '"',
    'grep -f "' + ENV + '" a.py',
    'sed -n p "' + ENV + '"',
    'awk "{print}" "' + ENV + '"',
    '. "./' + ENV + '"',
    'sudo cat "' + ENV + '"',
    'echo hi > "' + ENV + '"',
    'wc -l < "' + ENV + '"',
    "bash -c 'cat " + ENV + "'",
    "sh -lc 'source " + ENV + "'",
    "node -e \"require('fs').readFileSync('" + ENV + "')\"",
    'eval "cat ' + ENV + '"',
    'echo "$(cat ' + ENV + ')"',
    'echo "`cat ' + ENV + '`"',
    'echo hi && cat "' + ENV + '"',
    'x=$(cat "' + ENV + '")',
    "cat .e'nv'",
    "cat \\" + ENV,
    # Can't be split: fall back to the whole-string check.
    'echo "unclosed ' + ENV,
    "python3 <<EOF\nopen('" + ENV + "')\nEOF",
]
for command in allowed:
    check("allow " + command, run(tool("Bash", command=command)), 0)
for command in blocked:
    check("block " + command, run(tool("Bash", command=command)), 2)
print("FAILS", fails)
sys.exit(1 if fails else 0)
