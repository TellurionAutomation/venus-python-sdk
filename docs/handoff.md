# Handoff

Written by scripts/handoff.sh. Fill in the last three sections with Edit.

- Date: 2026-12-12
- HEAD: 83086f046d87abea24c8599ad669c3c5e36efbd0 Planner: route all deck state through DeckModel (A3; closes G-01, G-06, G-18)
- VERIFY: PASS
- QUEUE: empty

## Commits since the last handoff

- 83086f0 Planner: route all deck state through DeckModel (A3; closes G-01, G-06, G-18)
- 6b3153f Planner: add DeckModel, the single source of truth for labware placement (A3 foundation)

## Decisions pending

- **New, provisional, Luke's call or a capture:** Vantage deck track count is set to 60 (`VANTAGE_TRACK_COUNT` in `_instrument.py`), chosen only so the Vantage tilt examples, which use track 59, still run. STAR stays 54. The seam's `start` hook sets the deck's track count from `InstrumentType`.
- Other provisional A3 policies are listed in the `_deck_model.py` module docstring (V-A1 name case: stored as sent, compared casefold; V-A2 stacking pairs and placeholder error codes 6101/6110-6115; carrier `sites`/`trackWidth`; synthetic carriers get their site count from `_L<n>`/`_P<n>` in the name, otherwise 5, with trackWidth 1). Each is pending a capture.
- Carried over, unchanged: `mph96.tipEject` request-model bug and SDK `scanPositions` serializer/validator mismatch (vendor code, Luke's call); labware shift/tilt not tracked; spec 6.6 run-log normalization; whether offline mode should block the TaughtLocations.json write; `HAMILTON_VENUS_ROOT` for non-editable installs; spec §6.1 layout vs the flat `planner_tests/`.

## Open items

- **M2 in progress.** A3 is done: DeckModel (6b3153f, reviewed twice) and handler migration (83086f0, reviewed twice, no open blockers). G-01, G-06 and G-18 are closed by these. Still to do: A4 tips (G-07), G-08 lifecycle/snapshot, G-05 pipetting existence checks, T1-DECK/TIP and T3 TIPS/UNIQUE/QUERY/ATOMIC.
- **Review findings deferred into the next M2 work (not rejected):**
  - Atomicity is per model call: `_deck_rules` in `_common.py` clones the deck and side maps and restores them only on `DeckRuleError`. `_transport_hold` parses `offsetGrip` after mutating, so a bad value raises `ValueError` and leaves the hold in place. Fix this with the G-08 `SimulatorSnapshot`, by rolling back the whole command in `OfflineVenus._simulate` on any exception. That also gives T3-ATOMIC.
  - `loadDeck` restores the deck and `tip_racks` but not the tip-pool counts or capacities. It also silently succeeds for an unknown deck name. Both belong to G-08 and A4.
  - `_reconcile_held_state` leaves `offset_grip`/`parked` stale when the tool holds nothing.
  - Autoload unload of an already-unplaced carrier is a silent no-op. Decide whether it should fail.
  - Missing tests:
    - Sensor status for an unplaced carrier.
    - Autoload by track: load, unload, and missing carrier.
    - `moveToWaste` of the held item.
    - `deck.held_by` after removing held labware.
    - The pool asserts in `test_a_failed_ntr_...` pass vacuously.
    - From the model review: a failed `move` of a placed carrier onto occupied tracks leaves its Track and `occupied_tracks()` unchanged.
- Rejection recorded: `getLabwareDefinition` still invents an 8×12 definition for unknown names (catalog, A6/M3).
- Process note: one feature-dev handoff (the full handler migration) ran out of turns. Split A4 and G-08 into smaller briefs.
- Still open from before: the coverage margin is thin; `_contracts._UNMODELED_RESPONSES` has 4 entries; `.git/hooks/pre-push`, `post-checkout` and `post-commit` are not executable. CI is parked (Luke's decision).

## Next step

Continue M2 on `agent-team`, one writer at a time, gating and committing each piece:
1. Explore first: how `_channels.py`, `_mph96.py` and `_mph384.py` use `tip_pool_counts` and `tip_racks`, and what `getAvailableTips`/`getTipCounter` responses must look like. Then A4 per spec §3.4 (lines 177-201): a `TipRackState` with per-slot state and a `TipPool`, which replace `tip_pool_counts`/`tip_pool_capacities`/`tip_pool_tip_types`/`tip_racks`. Senior Dev designs the interface; adversarial review.
2. G-08: a `SimulatorSnapshot` (deck, tips, wells, transport, barcodes), whole-command rollback in `_simulate`, and the saved-deck lifecycle per spec 3.3/T1-DECK-SAVE-LOAD. Fold in the deferred atomicity items above.
3. G-05: pipetting from labware not on the deck, or from a nonexistent well, fails.
4. test-writer: T1-DECK/TIP (spec lines 388-432) and a hypothesis `RuleBasedStateMachine` for T3 TIPS/UNIQUE/QUERY/ATOMIC (lines 463-478). Include the deferred test gaps.
5. Close M2: review the batch, handoff, push `agent-team`, and write the M3 prompt.
