# Handoff

Written by scripts/handoff.sh. Fill in the last three sections with Edit.

- Date: 2026-12-12
- HEAD: 9ede1edceef0747efbecaacc982f6990ea6774bc Tests: strengthen T3 machine and snapshot coverage (M2 batch review)
- VERIFY: PASS
- QUEUE: 1

## Commits since the last handoff

- 9ede1ed Tests: strengthen T3 machine and snapshot coverage (M2 batch review)
- 19d6dcc Planner: M2 batch review fixes (setTipCounter payload, stale tip origins after load)
- be7ae30 Tests: T3 hypothesis state machine (TIPS, UNIQUE-PLACEMENT, QUERY-CONSISTENCY, ATOMIC)
- ef35a0e Tests: T1-TIP state behavior and G-05 gap tests
- f003b08 Tests: T1-DECK state behavior and deferred deck/autoload/transport gaps
- 580fdd0 Planner: pipetting targets must exist on the deck (G-05 part b, 96/384 heads; closes G-05)
- 5f36646 Planner: pipetting targets must exist on the deck (G-05 part a, channels)
- 8a47941 Planner: saved-deck lifecycle on DeckScene snapshots (G-08 step 2, closes G-08)
- 45f42a4 Planner: SimulatorSnapshot and whole-command rollback in _simulate (G-08 step 1)
- 48dfd07 Planner: slot-aware tip pickup and eject (A4 step 2, closes G-07)
- fd819ef Planner: move tip state onto TipModel (A4 step 1); spec: add captures V-A4, V-B3 (Q9, Q10)
- c69c775 Planner: add TipModel, per-slot tip state for racks and pools (A4 foundation)

## Decisions pending

All provisional and pending a capture, or Luke's call:
- **Saved decks (V-F4):**
  - `loadDeck` or `deleteSavedDeck` of a name the simulator never saved, and `loadDeck(previous=True)` with nothing saved, leave state unchanged and emit `OfflineFidelityWarning` in both modes. Reason: the name is most likely a VENUS deck file on disk (`StarClient(deck_name=...)`, and strict is the default).
  - `saveDeck` without overwrite on an existing name fails with 6101.
  - A saved deck (`DeckScene`) restores the deck, tips, wells, barcodes and transport, but not channel or MPH tip state.
- **Pipetting targets (V-A3):** strict mode fails with 6101 (labware not found) or the new 6116 (position not found); non-strict mode warns once per target per command.
  - Well ids are case-sensitive.
  - Held or unplaced labware counts as present.
  - A single-well reservoir also accepts "1".
  - With `whole_head` (MPH96/384), a single-well reservoir accepts any well.
- **Codes:** the placeholder 6101 means both "labware not found" (`_deck_model`) and "saved deck exists" (`_deck.py`). Settle this when V-A3 and V-F4 are captured.
- **Rollback:** `except BaseException` is kept on purpose (KeyboardInterrupt in notebooks).
  - The snapshot deep-copies `saved_layouts`, `liquid_definitions`, `layout_transport_tools` and `tadm_modes` on every command. This was not measured; rejection recorded. If it ever matters, the first step is to skip read-only actions through an allowlist.
- **Carried over:**
  - Vantage track count of 60.
  - The A3 policies in the `_deck_model.py` docstring.
  - The `mph96.tipEject` request-model bug and the `scanPositions` serializer.
  - Shift/tilt not tracked.
  - Spec 6.6 run-log normalization.
  - TaughtLocations.json write in offline mode.
  - `HAMILTON_VENUS_ROOT`.
  - The spec §6.1 layout versus the flat `planner_tests/`.

## Open items

- **M2 is done.**
  - A3, A4, G-01, G-05, G-06, G-07, G-08 and G-18 are closed.
  - T1-DECK/TIP and T3 TIPS/UNIQUE/QUERY/ATOMIC are green.
  - The batch of 5 was reviewed and its findings fixed or recorded.
- **Queue: 1.** 9ede1ed (T3 strengthening, tests only) is deferred to the next batch.
- **Not restored by `loadDeck`:** channel and MPH tip state. Since 19d6dcc, load forgets origins for racks that are gone, so channels keep their tips. T3 re-bases only the channel term across a load.
- **Catalog (A6/M3):**
  - `Nun_300ml_384C_Rgt` has a 16×24 grid in its definition, but the simulator builds it as 1×1.
  - `labware_wells` names a 1×1 reservoir "A1" while the SDK examples use "1".
  - `getLabwareDefinition` still invents 8×12 (rejection recorded).
- **Dead branch:** `_mph384.py` detectLiquidLevel has an `if "labwareName" in parameters` branch that can't be reached, because the request model requires the field.
- **Test debt (rejections recorded):**
  - `test_t1_tips.py` overlaps `test_offline_tips.py`.
  - Helpers (`_at`, `_channel(s)`, `_head`, error-code constants) are duplicated; a shared `planner_tests/_helpers.py` would be a chore-dev task.
  - Some T1 tests assert internals.
- **Still open:**
  - `_reconcile_held_state` / autoload unload of an unplaced carrier is a silent no-op (pinned as current behavior in `test_t1_deck.py`).
  - `add_lid` onto an empty site is accepted.
  - The core and core 5ml get/put have no SDK wrapper, and iSWAP `returnLabware` has no request model.
  - The coverage margin is thin, and `_contracts._UNMODELED_RESPONSES` has 4 entries.
  - The `.git/hooks` pre-push, post-checkout and post-commit hooks are not executable.
  - CI is parked.

## Next step

Start M3 in a fresh session with this prompt:

> M3 per docs/offline_simulator_spec.md §8: A5 liquid model (§3.5, lines 202-230) and A6 real labware and liquid-class data (§3.6, lines 231-251). Exit: T1-LIQ green, T3-CONSERVE green, G-03, G-04, G-12, G-14 and G-19 closed (policies may be provisional until captures). Branch `agent-team`. Run scripts/status.sh first.
> 1. Flush the review queue (9ede1ed) to adversarial-reviewer.
> 2. Explore first: how `well_volumes`, channel and MPH tip volumes, and `labware_definitions`/`labware_wells`/`_new_item` work today, and what fixtures exist under `sdk_method_structure/Labware`. Then Senior Dev designs the A5 liquid model interface (volume plus liquid identity, levels) as a foundation, with adversarial review. It must fit into `DeckScene` and `SimulatorSnapshot`; the attribute-classification test in `test_offline_snapshot.py` will catch new state.
> 3. A6 catalog: definitions from fixtures (fixing the 384 trough's 1×1 grid and the 8×12 `getLabwareDefinition` invention), and settle the reservoir well naming ("1" vs "A1").
> 4. G-03 (MPH384 aspirate drains wells), G-04, G-14 and G-19 on top of A5.
> 5. test-writer: T1-LIQ and T3-CONSERVE added to the existing `test_t3_state_machine.py`. Optional chore-dev: shared `planner_tests/_helpers.py`.
> 6. Close M3: flush the batch, write the handoff, push `agent-team`, write the M4 prompt.
> One writer at a time, small briefs, and gate each piece before the next.
