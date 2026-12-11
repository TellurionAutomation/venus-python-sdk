# Handoff

Written by scripts/handoff.sh. Fill in the last three sections with Edit.

- Date: 2026-12-10
- HEAD: 9567ab97481d7cc9b2a854dd1fa2358d7909b978 Offline simulator A9 c2 review fixes: drift test parses only _AsyncInstrumentClient.start, reports any eval failure with location; OfflineVenus strict docstring accuracy
- VERIFY: PASS
- QUEUE: empty

## Commits since the last handoff

- 9567ab9 Offline simulator A9 c2 review fixes: drift test parses only _AsyncInstrumentClient.start, reports any eval failure with location; OfflineVenus strict docstring accuracy
- 09715d5 Offline simulator A9 part c2: strict=True is the OfflineVenus default; clear failure messages in the start drift test
- 03933d7 Offline simulator A9 part c1: fix six strict-mode handler alias reads, model shiftLabware/tiltLabware responses
- 6b179af Offline simulator A9 part b2: T0 discovery recording-run tests
- 14fd263 Update agent template to 3db0de8: brief.py outlines, gate-before-next-writer rule

## Decisions pending

- Labware position/tilt state: the simulator tracks none. `shiftLabware` returns offsets from a nominal origin (doesn't compound), `tiltLabware` returns nominal wells + sent deltas, and `getLabwareCoordinates` ignores both. Documented at the handlers in `_deck.py`. Track state only if planner scripts need follow-up moves from returned coordinates.
- Spec 6.6 (run-log diff): offline run logs lack http_request/SignalR records; pick a normalization rule when 6.6 is planned.
- SDK bug: autoload `scanPositions` serializes list[int] as "1,2", which its own model rejects (`models/command_types.py` ~97-125). Workaround in `_requests._model_input` (TODO(SDK)).
- Whether offline mode should block the TaughtLocations.json write (spec 3.8, `OfflineNotSupportedError`). The recording test isolates it by monkeypatching the path.

## Open items

- A9 complete and reviewed: b2 discovery tests (6b179af), c1 handler alias fixes + shift/tilt responses (03933d7), c2 `strict=True` default + drift-test messages (09715d5, 9567ab9). WIP branches `a9b-wip`/`a9b2-wip` deleted.
- `_deck.py` handlers other than shift/tilt (`_get_labware_coordinates`, `_get_labware_params`) still invent state for unknown labware instead of failing; `_add_labware` mixes `sent_value` and `.get` reads.
- Still open from A2: `_contracts._UNMODELED_RESPONSES` (4 entries); `_add_labware` lenient reads (A3). Branch `a2-request-contracts` is reference only.
- `.git/hooks/post-checkout` and `post-commit` aren't executable, so git prints a hint on every checkout and commit.
- Lesson: split parts so each writer fits ~40 turns (c1/c2 split worked: 44 and 15 tool uses).

## Next step

- A10 packaging and CI (spec §3.10, `docs/offline_simulator_spec.md` ~291-296): own `pyproject.toml` for `venus_run_planner`, excluded from the SDK's package find; own pytest config with coverage gate (≥95% line, ≥85% branch); CI running ruff, mypy --strict and the suite. Packaging is a shared-structure change: get Luke's call on layout (`packages/venus_run_planner/` vs in place) before delegating, then infra-dev.
