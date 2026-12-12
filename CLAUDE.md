# Hamilton VENUS Python SDK

A Python SDK (`src/hamilton_venus`) for programming Hamilton liquid-handling instruments (STAR, Vantage, standalone devices) through the VENUS WebAPI. Users are lab automation scientists writing protocol scripts. It runs on Windows machines that have VENUS installed. The SDK supports Python 3.11+; the desktop apps in `tools/` and the installer need 3.12. Development also happens on macOS, where the unit tests run without VENUS. `packages/venus_run_planner` (its own package) is the offline run planner and simulator.

## Commands

Use these instead of running tools by hand. They are quiet when things pass.

| Need | Run |
|---|---|
| Check everything | `scripts/verify.sh`: pytest, `ruff check src/ tests/` and `mypy src/` (about a minute). Ends with `VERIFY: PASS` or `VERIFY: FAIL`; run its `RERUN:` lines to dig into a failure |
| One component | `scripts/verify.sh sdk` or `scripts/verify.sh planner` (the planner also runs its coverage gate) |
| Set up tools on macOS | `python3 -m venv .venv-mac && .venv-mac/bin/pip install -e '.[dev]' -e 'packages/venus_run_planner[dev]'`. The shared `.venv` is a Windows venv; don't touch it |
| One test file | `.venv-mac/bin/pytest -q -o addopts= <path>` (`addopts=` drops the coverage report). Planner tests: run from `packages/venus_run_planner` |
| After changing a hook in `.claude/hooks/` | `python3 -I .claude/hooks/tests/<test>.py` for each test file there |

## Read only when your task needs it

| Working on | Read |
|---|---|
| Where the last session left off | `docs/handoff.md` |
| Offline simulator / run planner | `packages/venus_run_planner/README.md`, `docs/offline_simulator_spec.md`, `docs/offline_simulator_review.md` |
| Instrument commands | `docs/star_commands.md`, `docs/vantage_commands.md` |
| Auth, config, errors | `docs/authentication.md`, `docs/configuration.md`, `docs/error_handling.md` |

Read the section you need, not the whole file.

## Already enforced (don't spend turns on these)

- Auto-fixable lint runs on every edit (ruff, with the project's rules). Lint errors the hook can't fix come back to you right away. Unused imports and variables are left alone until `scripts/verify.sh`, so you can add an import before the code that uses it.
- `scripts/verify.sh` runs pytest (`tests/`), `ruff check src/ tests/` and `mypy src/` (strict, `platform = win32`). Failing any of them fails the gate.
- Shell commands can't write files (use Edit and Write), and `.env` files are off limits.
- Reading a whole text file over 300 lines (Read with no offset or limit, or `cat`, `less`, `more`) is blocked. Grep first, then Read a range.

## Shared contracts

The globs in `.claude/contracts.txt` (data models, interfaces, API shapes). Changing a file that matches is a Senior Dev decision, and every change goes to adversarial-reviewer. If your task needs a change there, stop and ask.

## Rules that no test checks

- Touch only the files your brief owns.
- Secrets come from environment variables and never get committed.
- The SDK runs on Windows against a real instrument. Don't add macOS- or Linux-only code paths to `src/`, and keep Windows-only imports (`pywin32`, COM) where they already are.
- `src/hamilton_venus/dialogs/` and `src/hamilton_venus/error_simulator/_generated_*.py` are generated (Dialog Designer, generator scripts). Don't edit them by hand.
- Smoke tests (`smoke_tests/`) read as direct, user-facing SDK usage examples, without extra scenario abstractions. This doesn't apply to unit tests.
- American English in code and identifiers (`normalized`, not `normalised`).
- `tools/`, `example_scripts/`, `smoke_tests/` and `Experimental/` aren't covered by `scripts/verify.sh`. If your brief touches them, run their own checks or say in your report that nothing checked them.

## Code style

- Python: ruff (line length 120, rules in `pyproject.toml`), type hints everywhere (`mypy --strict` on `src/`), Google Python Style Guide, Google-style docstrings on public modules, classes and functions. Don't run black or `ruff format`: the project isn't formatted with either, so they'd rewrite whole files.
- Readable over clever. No comments that restate the code.

## When unsure

If the brief is ambiguous, ask Luke rather than guessing.
