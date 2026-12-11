"""Exercises guard_shell_edits.sh and context_nudge.sh with block and allow cases."""

import json
import os
import subprocess
import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1]
GUARD = str(HOOKS / "guard_shell_edits.sh")
NUDGE = str(HOOKS / "context_nudge.sh")

block = [
    "sed -i '' 's/a/b/' backend/app/x.py",
    "python3 - <<'EOF'\nfrom pathlib import Path\nPath('x.py').write_text('y')\nEOF",
    "python3 -c \"open('f.ts','w').write('x')\"",
    "echo hi > frontend/src/a.ts",
    "cat >> docs/x.md <<EOF\ntext\nEOF",
    "perl -pi -e 's/a/b/' f.py",
    "printf x | tee backend/app/a.py",
    "find . -name '*.py' | xargs sed -i 's/a/b/'",
    "for f in *.ts; do sed -i '' s/a/b/ $f; done",
    "if true; then perl -pi -e 's/a/b/' f; fi",
    "env FOO=1 sed -i s/a/b/ f",
    "find . -exec sed -i s/a/b/ {} \\;",
    "find . -execdir sed -i s/a/b/ {} +",
    "python3 <<'EOF'\nfrom pathlib import Path\nPath('x.py').write_text('y')\nEOF",
    "python3 <<-EOF\n\topen('f','w').write('x')\n\tEOF",
    'grep x <<< "foo"\nsed -i s/a/b/ f',
    "sudo sed -i s/a/b/ f",
    "time nohup sed -i s/a/b/ f",
    "while true; do echo x > f; done",
    "xargs -n1 -P4 perl -pi -e s/a/b/",
    "VAR=1 command sed -i s/a/b/ f",
    "grep '>' x; echo hi > out.txt",
]
allow = [
    'git commit -q -m "a > b; sed -i is bad"',
    "npm test 2>&1 | tail -5",
    ".venv/bin/pytest -q > /dev/null 2>&1",
    "python3 - <<'EOF'\nimport json; print(json.load(open('a.json')))\nEOF",
    "scripts/new_tile.py foo --dry-run",
    "make_report > /tmp/out.log",
    'grep -n "=>" a.ts',
    'python3 -c "print(1 > 0)"',
    "cd frontend && npx vitest run --reporter=dot",
    "git commit -m \"$(cat <<'EOF'\nfix: a > b\n\nit's fine\nEOF\n)\"",
    "echo x # don't > f\nls",
    "unterminated 'quote > f",
    'grep ">" CHANGELOG.md',
    "cut -d '>' -f1 file",
    "tr -d '>' < x",
    "find . -name x -exec echo {} \\;",
    "find . -name '*.py' | xargs grep -n foo",
    "for f in *.ts; do echo $f; done",
    "env FOO=1 ls",
    "python3 <<'EOF'\nimport json; print(json.load(open('a.json')))\nEOF",
    'grep x <<< "foo"\nls',
    'echo "a; b | c > d" | wc -l',
    "echo a\\>b",
    "find . -exec grep -l x {} +",
]
fails = 0


def bash_payload(command):
    """Builds a PreToolUse payload for a Bash command.

    Args:
        command: The shell command text.

    Returns:
        A JSON string in the shape Claude Code sends to hooks.
    """
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})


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
    print("OK  " if ok else "FAIL", label, got)


for name, cases in (("BLOCK", block), ("ALLOW", allow)):
    want = 2 if name == "BLOCK" else 0
    for command in cases:
        result = subprocess.run(
            [GUARD],
            input=bash_payload(command),
            capture_output=True,
            text=True,
            check=False,
        )
        check(f"{name} {command[:60]!r}", result.returncode, want)

payload = bash_payload("sed -i s/a/b/ x.txt")
for label, extra, want in (
    (
        "fallback python3 blocks",
        {"HOOK_PYTHON": "/nonexistent"},
        2,
    ),
    (
        "no python fails open",
        {"HOOK_PYTHON": "/nonexistent", "PATH": "/nonexistent"},
        0,
    ),
):
    env = dict(os.environ, **extra)
    result = subprocess.run(
        ["/bin/bash", GUARD],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    check(label, result.returncode, want)
    result = subprocess.run(
        ["/bin/bash", NUDGE],
        input="{}",
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    check("nudge " + label, result.returncode, 0)

print("FAILS", fails)
sys.exit(1 if fails else 0)
