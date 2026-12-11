# Handoff

Written by scripts/handoff.sh. Fill in the last three sections with Edit.

- Date: 2026-12-10
- HEAD: 5037f1c5ef568f2e7d68f2b2e09258e10c145ebd Offline simulator A9 b1 review fixes: exact dispatcher per family, narrowed status and pass-through exemptions, looser scan floors
- VERIFY: PASS
- QUEUE: empty

## Commits since the last handoff

- 5037f1c Offline simulator A9 b1 review fixes: exact dispatcher per family, narrowed status and pass-through exemptions, looser scan floors
- 3cfac60 Offline simulator A9 part b1: recursive per-class action discovery, unresolvable action_name guard, T0-STRICT routing assertion, model removeTransportTool response
- f2bfbe5 Update agent template to 316f234: joined path args, discovery-first delegation

## Decisions pending

- Spec 6.6 (run-log diff): offline run logs lack http_request/SignalR records; pick a normalization rule when 6.6 is planned.
- SDK bug: autoload `scanPositions` serializes list[int] as "1,2", which its own model rejects (`models/command_types.py` ~97-125). Workaround in `_requests._model_input` (TODO(SDK)).
- Whether offline mode should block the TaughtLocations.json write (spec 3.8, `OfflineNotSupportedError`). For now the recording test isolates it by monkeypatching the path.

## Open items

- A9 b1 done and reviewed: 3cfac60 (discovery hardening, T0-STRICT exact-dispatcher routing, `labware.removeTransportTool` response model), 5037f1c (review fixes). One rejection recorded (discovery over-approximation is accepted).
- A9 b2 overran 40 turns again. WIP parked on branch `a9b2-wip` (ec223e3): `tests/unit/test_offline_discovery.py`, 405 lines, 8/9 tests pass, including repo-write isolation (`git status --porcelain` check), the union, recorded⊆AST, AST⊆recorded, silent-method and unexpected-failure checks. Not yet reviewed.
  - The only failure is `test_t0_discovery_every_ack_only_action_returned_an_empty_response`: replaying `channels.1mL.dispenseOnTheFly` with recorded params fails with "cannot dispense without a loaded tip" (3302). That's state-dependent: replaying ack-only actions needs a fresh simulator with tips loaded, or the check should compare responses captured during the recording run instead of replaying.
  - Old branch `a9b-wip` is superseded; delete it.
- A9 c not started: `strict=True` default for the suite and run planner, modeling `labware.shiftLabware`/`tiltLabware` responses (remove them from `ACK_ONLY_ACTIONS`), and clear failure messages in the ast drift test (`test_offline_seam.py` ~549-572).
- Still open from A2: `_contracts._UNMODELED_RESPONSES` (4 entries); `_add_labware` lenient reads (A3). Branch `a2-request-contracts` is reference only.
- `.git/hooks/post-checkout` and `post-commit` aren't executable, so git prints a hint on every checkout and commit.
- Lesson: don't launch the next writer before the previous part is committed. The gate runs the whole suite, so an in-progress file fails it.

## Next step

- b2 finish (small, ~15 turns): bring `tests/unit/test_offline_discovery.py` over from `a9b2-wip` and fix the ack-only check by checking responses captured during the recording run, not by replaying them. Then gate with `REVIEW: always` (first recording-run pattern).
- Then A9 c as one feature-dev handoff, then A10 packaging/CI.
