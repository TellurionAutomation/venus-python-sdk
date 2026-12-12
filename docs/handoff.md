# Handoff

Written by scripts/handoff.sh. Fill in the last three sections with Edit.

- Date: 2026-12-12
- HEAD: 7b73456c54112530b196a6bb5bbc18f3c5e0e047 CI: drop macOS from the SDK and planner matrices
- VERIFY: skipped (--no-verify)
- QUEUE: empty

## Commits since the last handoff

- 7b73456 CI: drop macOS from the SDK and planner matrices
- 7d96a53 CI: make getfqdn fast on macOS runners so the SDK job finishes
- cd88d97 T0-VENDOR-CANARY: nightly and on-demand planner tests against SDK main
- 393fcc7 T0-REQ-ROUNDTRIP: hypothesis roundtrip of SDK requests through the simulator; drop G-16 test
- befad86 CI: time-box the SDK job and name a hung test
- a7d5ffa Spec §8: move T0-DEVICES-SIM from the M1 exit to M4

## Decisions pending

- **New, vendor code:** `mph96.tipEject` request model bug. The `AliasChoices` on `mph_selection` also reads the `mphPattern` alias, so a request with `mphPattern` set and `mphSelection` unset is rejected for its own int. The SDK serializes requests it can't read back. It's pinned by `test_t0_req_roundtrip_known_bug_mph96_tip_eject_rejects_its_own_mph_pattern`, which fails ("DID NOT RAISE") once it's fixed. The fix belongs in `src/hamilton_venus`, which is Luke's call.
- Carried over, unchanged: labware shift/tilt not tracked (`_deck.py`); spec 6.6 run-log normalization; SDK `scanPositions` serializer/validator mismatch (workaround in `_requests._model_input`, which the roundtrip test also routes through for `autoload.loadCarrierById`/`ByTrack`); whether offline mode should block the TaughtLocations.json write; `HAMILTON_VENUS_ROOT` needed for non-editable SDK installs (vendor fix or keep the env var); spec §6.1 describes `tests/t0_*` subfolders, but the real layout is a flat `planner_tests/`.

## Open items

- **M1 closed.** T0 green except T0-DEVICES-SIM, which moved to M4 (a7d5ffa). G-02, G-09, G-10 and G-11 were closed per the audit. G-16 closed in 393fcc7. G-17 closed with CI green on 7b73456 (run 49016724729). The vendor divergence is moot, because origin/main is an ancestor.
- **CI matrix is Windows + Ubuntu only** (Luke's decision, 7b73456). macOS arm64 hosted runners went unacquired in 5 of 6 attempts. Local `scripts/verify.sh` covers macOS. Known if macOS ever returns: `socket.getfqdn()` takes ~35s per call on those runners (see 7d96a53 for the /etc/hosts workaround).
- **T0-VENDOR-CANARY** (cd88d97): a `vendor-canary` job that runs on schedule (03:17 UTC) and dispatch, installs SDK `main` non-editable and runs the planner tests. The schedule only fires once ci.yml is on the default branch. Until then, it only runs on dispatch. Proven by dispatch run 49017164854: 394 passed against main 5b68e35, imported from site-packages.
- **T0-REQ-ROUNDTRIP** covers 136 actions (not 137 as first stated), with 10 strategy overrides. It's the first hypothesis use (pinned `>=6.100,<7`), and its pattern is reviewed: derandomized, `_ROUNDTRIP_SETTINGS`.
- Since G-16 was dropped, no test asserts that every client action has an *explicit* simulator handler. The closest is `test_t0_discovery_recorded_and_static_actions_are_handled_or_exempt`, which a generic fallback can still satisfy.
- Still open: coverage margin thin (95.2% line vs 95% floor); `_deck.py` invents state for unknown labware (`_get_labware_coordinates`, `_get_labware_params`), which is directly relevant to A3; `_contracts._UNMODELED_RESPONSES` has 4 entries; `.git/hooks/pre-push`, `post-checkout` and `post-commit` aren't executable.

## Next step

- Start M2 (spec §8): A3 deck model (§3.3, spec lines 143-176) and A4 tip model (§3.4, lines 177-201). Exit: T1-DECK/TIP green; T3 TIPS/UNIQUE/QUERY/ATOMIC green; G-01, G-05..G-08 and G-18 closed. Policies may stay provisional until captures exist.
- **CI is parked until the end of the project (Luke's decision).** Milestones close on local `scripts/verify.sh` and the gate. Don't wait on, fix or extend CI. The workflow stays in place and runs on push, but its results don't block anything.
- Foundation first: the Senior Dev designs the deck model interface (it will likely match `.claude/contracts.txt`, so review is always required) and one reference implementation, then fans out A4 and the T1/T3 tests.
