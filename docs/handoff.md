# Handoff

Written by scripts/handoff.sh. Fill in the last three sections with Edit.

- Date: 2026-12-12
- HEAD: 2d5d767f4dfb500c75e7c2b2d69ad86f7a6b045f Offline simulator A10 part 5: planner README, CLAUDE.md commands and paths
- VERIFY: PASS
- QUEUE: empty

## Commits since the last handoff

- 2d5d767 Offline simulator A10 part 5: planner README, CLAUDE.md commands and paths
- c46de61 Offline simulator A10 part 4: CI workflow for the SDK and the planner
- 8792860 Offline simulator A10 part 3: runtime SDK version check replaces a pip floor
- 357af7a Offline simulator A10 part 2: planner coverage gate (>=95% line, >=85% branch)
- c6483c2 Offline simulator A10 part 1: venus_run_planner as standalone package under packages/venus_run_planner

## Decisions pending

- Carried over, unchanged: labware shift/tilt state not tracked (`_deck.py`); spec 6.6 run-log normalization; SDK `scanPositions` list[int] bug (workaround in `_requests._model_input`); whether offline mode should block the TaughtLocations.json write.
- Non-editable SDK installs need `HAMILTON_VENUS_ROOT`, or SDK dialog loading fails with `FileNotFoundError` (`hamilton_venus.dialogs.runtime` looks for `tools/Hamilton Dialog Designer/...`). It's documented in the planner README and set in CI. Fixing it in the SDK (ship the runtime, or a fallback) is Luke's call, since `src/hamilton_venus` is vendor code.
- Spec §6.1 still describes `packages/venus_run_planner/tests/` with `t0_drift/`-style subfolders. The real layout is a flat `planner_tests/`. Update the spec or the layout when T-suites are reorganized.

## Open items

- A10 is complete and reviewed: package split (c6483c2), coverage gate (357af7a), runtime SDK version check (8792860), CI (c46de61), docs (2d5d767).
- Layout: `packages/venus_run_planner/{src,planner_tests,tools}`. The SDK dependency is unpinned (untagged checkouts report 0.0.0). `SdkVersionWarning` covers known old releases, and `OfflineSeamError` names the installed and minimum versions.
- CI has never run: `.github/workflows/ci.yml` isn't pushed. Only the macOS / Python 3.12 planner job was rehearsed locally. Linux, Windows and 3.11 are unproven. A possible risk is the module-level `tkinter` import in `test_offline_examples.py` on Linux runners.
- Coverage margin is thin: line 95.2% against a 95% floor, branch 89.9%. New planner code needs full tests or the gate fails.
- The spec item "rebase onto vendor main" is moot: `origin/main` (5b68e35 Release 20261201.1) is already an ancestor. Local `main` is stale at 2e99239.
- Still open from earlier: `_deck.py` invents state for unknown labware (`_get_labware_coordinates`, `_get_labware_params`); `_contracts._UNMODELED_RESPONSES` (4 entries); `.git/hooks/post-checkout`/`post-commit` aren't executable.

## Next step

- Push the branch and confirm CI is green on all 3 OSes × 2 Pythons. Fix any runner failures (infra-dev) before new feature work.
- Then the M1 exit audit (spec §8): T0 green; G-02, G-09, G-10, G-11, G-16 and G-17 closed. Use Explore to map each gap (§4) to its closing commit and test, and report the gaps that aren't closed. After that, start M2 (A3 deck model, A4 tip model).
