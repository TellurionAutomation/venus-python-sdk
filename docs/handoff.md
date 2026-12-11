# Handoff

Written by scripts/handoff.sh. Fill in the last three sections with Edit.

- Date: 2026-12-10
- HEAD: d3d9db0de4060504c2dbc9ffb5b2d8e3df5aa48b Offline simulator A9 part a: strict mode rejects unknown actions per family, ACK_ONLY_ACTIONS, seam fixes
- VERIFY: PASS
- QUEUE: empty

## Commits since the last handoff

- d3d9db0 Offline simulator A9 part a: strict mode rejects unknown actions per family, ACK_ONLY_ACTIONS, seam fixes

## Decisions pending

- Spec 6.6 (run-log diff): offline run logs lack http_request/SignalR records; pick a normalization rule when 6.6 is planned.
- SDK bug: autoload `scanPositions` serializes list[int] as "1,2", which its own model rejects (`models/command_types.py` ~97-125). Workaround in `_requests._model_input` (TODO(SDK)). Fix the model; check whether VENUS accepts "1,2".
- `labware.shiftLabware` / `labware.tiltLabware` are in `ACK_ONLY_ACTIONS` as "not tracked", but VENUS returns coordinates (`LayoutShiftLabwareResponse`, `LayoutTiltLabwareResponse`). Recommend modeling them in A9c rather than listing.

## Open items

- A9 part a done and reviewed (d3d9db0): G-09 closed, `_ack_only.py`, T0-STRICT, both `_seam.py` fixes. Commit 2a8c814 reviewed: no blockers.
- A9 part b (T0-DISCOVERY) not done: feature-dev hit 40 turns. Unfinished, failing `tests/unit/test_offline_discovery.py` is parked on branch `a9b-wip` (f76e853), reference only.
- The recording run wrote `C:\Program Files (x86)\HAMILTON\SDK/Active Layout/TaughtLocations.json` into the repo root on macOS (teaching `register=True` path in `teaching.py` isn't isolated offline). Deleted. The run must patch that path to `tmp_path`; consider whether offline mode should block that write (spec 3.8, `OfflineNotSupportedError`).
- Remaining A9 worth-fixing findings, all test-side:
  - `_offline_actions.py`: flag any unresolvable `action_name=` regardless of callee (~102-159).
  - Recursive source scan with a floor on file/action counts (~24-30).
  - Recognize `_typed(XResponse, ...)` in `_parses_response_model` (~117-125).
  - Guard `_send_teaching`'s `teaching.1mL.` prefix (~15-21).
  - Per-class `_ACTION_PREFIX` instead of expanding to all three (~70-76).
  - `test_offline_strict.py` ~14-31 passes for families with no dispatcher (falls through to the final `else` in offline.py); assert routing.
  - Every `ACK_ONLY_ACTIONS` entry returns `{}` with valid params, and every `{}` seen in the recording run is listed.
  - Ast drift test in `test_offline_seam.py` ~549-572 needs clear failure messages.
- Still open from A2: `_contracts._UNMODELED_RESPONSES` (4 entries); `_add_labware` lenient reads (A3). Branch `a2-request-contracts` is reference only; delete when done. `review.py queue add` needs separate path args under zsh. A1 release-note items: see git history of this file at 487d7dc.

## Next step

- Finish A9 in a fresh session, in parts that each fit 40 turns:
  - b1: discovery fixes in `_offline_actions.py` plus the T0-STRICT routing assertion.
  - b2: the recording run, isolating the TaughtLocations write; start from `a9b-wip`.
  - c: `strict=True` default (suite and run planner), shift/tilt response modeling, drift-test messages.
- Then A10 packaging/CI.
