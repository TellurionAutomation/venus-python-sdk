# Offline Simulator: Fidelity Gap Closure Spec and Parity Test Suite

Status: Draft for review
Scope: `packages/venus_run_planner/src/venus_run_planner/` (the `OfflineVenus` companion package)
Supersedes: the "Known Fidelity Limits" and "Recommended Live/Instrument Testing" sections of
`docs/offline_simulator_review.md` (that document stays as the original design notes)

---

## 1. Purpose

`OfflineVenus` exists so Hamilton VENUS Python SDK scripts can be developed, simulated and validated
with free tools only: no VENUS install, no instrument. This spec does two things:

1. Closes the gaps found in the review of the `run-planner` branch (section 4). Each gap has a fix
   and an acceptance test.
2. Defines a test suite (section 6) whose purpose is to *demonstrate* that simulator behavior matches
   real VENUS runs. Wherever possible, VENUS itself provides the expected behavior, through captured
   run logs (section 7), not the simulator author's assumptions.

### 1.1 Goals

- A script that runs cleanly offline also runs cleanly in VENUS. A script that fails in VENUS
  (deck conflict, empty tips, underfilled well, wrong liquid class, ...) fails offline with the same
  error class and the same return code.
- Wire parity: for any request the SDK sends, the simulator's response has the same shape, aliases,
  optional-field presence and (where deterministic) values as VENUS.
- Vendor resilience: a new `hamilton_venus` release either works unchanged or fails a test that names
  exactly what drifted. It never fails silently.
- Every fidelity claim is backed by a test, and every value-level parity claim is backed by a captured
  VENUS fixture.

### 1.2 Non-goals

- Physical emulation: motion timing, collisions, arm kinematics, firmware timing, clot physics.
- Emulating VENUS GUI dialogs. Operator prompts stay injectable callbacks.
- Bit-exact message prose. Messages are compared only where SDK code parses them.

### 1.3 Fidelity levels

Each command family is scored against these levels (section 6.8 scorecard):

| Level | Name | Meaning | Evidence |
|---|---|---|---|
| F0 | Accepted | Action has a handler; strict mode does not reject it | Drift tests (T0) |
| F1 | Wire contract | Request validates against the SDK request model; response validates against the SDK response model | Contract tests (T0, T1) |
| F2 | State | Follow-up queries agree with prior commands; invariants hold | Unit and property tests (T1, T3) |
| F3 | Error parity | Invalid operations fail with VENUS's return code and error shape, with no partial state | Negative tests (T2) backed by V-captures |
| F4 | Value parity | Responses match captured VENUS responses field by field under the normalization rules | Replay tests (T5) |

Target for this spec: every family at F3, and the core families (channels, MPH96, deck, tips,
transport, liquid tracking) at F4.

---

## 2. Current state (baseline)

Measured on `run-planner` at `c80ce7d`:

- 223 statically discoverable actions have a handler. 180 return modelled data and 43 return `{}`.
- `tests/unit/test_offline_simulation.py` + `tests/unit/test_offline_examples.py`: 85 passed,
  2 skipped (pandas). Simulator line coverage is about 93%.
- Full `tests/unit` suite: 358 failures that are identical with or without the offline tests
  (vendor tests failing on macOS), so there is no patch leakage.
- Ten fidelity bugs reproduced by probe scripts (G-01 to G-10 below).

---

## 3. Architecture changes

### 3.1 A1: Move the seam to the run-message dispatcher

**Problem.** `OfflineVenus` patches all of
`hamilton_venus._internal._base_instrument_client._AsyncInstrumentClient` with a `MagicMock`. This
skips SDK logic that runs on every real command:

- `RunMessageCommandDispatcher.send_command`: the command guard, the `_before_command` hook, run
  logging, and `success == False` → `VenusCommandFailedError`.
- `_AsyncInstrumentClient._before_command`: liquid-class push on aspirate, the
  liquid-class/device check (`LiquidClassMismatchError`), and tip-reach tracking and warnings.
- `pop_command_warnings`, `error_resolver`, `liquid_class_library` (real class backed by real
  queries), and the DeckWatch exporter. These are currently auto-generated `MagicMock`s that silently
  return mocks.

**Design.** Construct the real `_AsyncInstrumentClient` and replace only what touches the network.

| Replace | With | Why |
|---|---|---|
| `RunMessageCommandDispatcher._push_command(category, action_name, parameters) -> str` | Simulator call; returns a synthetic message id and stores the `CommandResponse` | This is the outbound HTTP push |
| `RunMessageCommandDispatcher._wait_for_response(action_name, message_id) -> CommandResponse \| None` | Pops the stored response | This is the SignalR/HTTP wait |
| `_AsyncInstrumentClient.start()` | Offline `start` that performs only the non-network steps: `self._venus.set_before_command(self._before_command)`, `reset_command_state()`, optional `deck_name` load via the simulator, and optional `instrument_connect` as a simulated command | The real `start` launches the executor, the SignalR listener and the auth probe |
| `_AsyncInstrumentClient.stop()`, `status_is_connected()`, `status_is_idle()` | Simulator-backed equivalents | Lifecycle |
| `_SignalRListener.state` | `ConnectionState.CONNECTED` | `connection_state` property |
| `VenusClient` non-command HTTP helpers that SDK paths use (`get_file_asset`, `get_system_paths`, `get_run_guid`, `get_deckwatch_enabled`, camera calls, error-handler registration) | Explicit offline implementations. Any helper without one raises `OfflineNotSupportedError` naming it | No silent `MagicMock` returns |

Everything above `_push_command` then runs as it does in production, so new vendor checks added there
apply offline automatically.

**Resilience requirements.**

- R-A1.1 The patch targets are resolved by name at `__enter__` and verified for signature with
  `inspect.signature`. A mismatch raises `OfflineSeamError` that names the target and the
  expected and actual signatures.
- R-A1.2 No `MagicMock` is used anywhere in the runtime path. Any attribute access that the offline
  layer does not implement raises (it is not auto-generated).
- R-A1.3 The run log stays disabled by default (`HAMILTON_VENUS_RUN_LOG_ENABLED=false`). An
  option, `OfflineVenus(run_log_dir=...)`, enables the real run log so offline runs produce the same
  `*_SdkRunLog.json` files as VENUS runs. Section 6.6 diffs these files.

**Acceptance.** T0-SEAM tests (section 6.2):

- A 96-head liquid class on `channels.1mL.aspirate` raises `LiquidClassMismatchError` *before* the
  simulator sees the command.
- An aspirate with a liquid class records a preceding `liquidClass.pushLiquidClasses` command.
- A too-short tip in a deep well produces the same `pop_command_warnings()` message as the SDK unit
  tests expect.

### 3.2 A2: Request-contract validation

**Problem.** Handlers read raw dict keys by guesswork. Confirmed defect: the SDK sends
`labwareName` to `labware.getLabwareParamsFromID` (`LabwareParamsFromIdParameters`), but the
simulator reads `labwareId`. Every definition lookup therefore returns a nameless 8×12 plate.

**Design.**

- Add `_requests.py` with `_ACTION_REQUEST_MODELS: dict[str, type[BaseModel]]`, mirroring
  `_contracts.py`.
- `_simulate` parses `parameters` through the model with `model_validate(..., by_alias=True)`
  (strict, forbid extras). Handlers receive the typed model, not the dict.
- Actions whose request is legitimately free-form (raw `send_command` passthrough, firmware strings)
  are listed in `_UNTYPED_REQUESTS` with a reason comment.
- The map can be built mostly by script. Record the `parameters=` model passed at each
  `send_command` call site in `hamilton_venus/mixins` and `hamilton_venus/devices`; the AST shows
  `XParameters(...)` assigned to `parameters` immediately before the call.

**Acceptance.**

- T0-REQ-COVERAGE: every discovered action is in `_ACTION_REQUEST_MODELS` or `_UNTYPED_REQUESTS`.
- T0-RESP-COVERAGE: every discovered action that returns data is in `_ACTION_RESPONSE_MODELS` or
  in an explicit exemption list.
- G-02 regression test: `star.get_labware_params_from_id("P384")` returns a 16×24 definition.

### 3.3 A3: One deck model as the single source of truth

**Problem.** Labware position lives in two places. `OfflineLabwareState.carrier/site` is written by
`labware.add*`; `self.labware_locations` is written by transport. Status queries read the first, so
after any move they report the old site (G-01). The deck also has no occupancy, site-count or
existence checks (G-05, G-06).

**Design.** Replace `labware`, `labware_locations` and the carrier/site fields with a `DeckModel`:

```
DeckModel
  labware: dict[LabwareKey, LabwareItem]      # LabwareKey = case policy from V-A1
  LabwareItem: name, definition, kind, parent: Placement | None, children: list[LabwareKey]
  Placement: Track(left_track:int) | Site(carrier:LabwareKey, site:str) | Held(tool:str) | Waste
  sites(carrier) -> list[str]                 # from definition, not the hard-coded 5
  occupant(carrier, site) -> stack (bottom..top)
  place(item, placement)  -> validates existence, site validity, stacking rules, occupancy
  move(item, placement)   -> atomic: validate destination, then detach and attach
```

- All handlers (deck status, transport, autoload, tracking, teaching) read and write only through
  `DeckModel`. The `labware_locations=` constructor argument becomes a convenience that calls
  `place`.
- Stacking rule: a site holds at most one non-lid item. A lid may sit on a plate. A plate may sit
  on an adapter or pedestal. Exact rules come from capture V-A2; unknown combinations raise in strict
  mode and are allowed with a warning otherwise.
- Name case policy (store as given, compare case-insensitively, return VENUS's form) is decided by
  capture V-A1 and applied in one function.
- `deck.saveDeck` / `loadDeck` / `deleteSavedDeck` / `setSavedDeck` / `getSavedDeck` snapshot and
  restore the whole simulator state through one `SimulatorSnapshot`: deck, tip state, well
  contents and transport state (G-08).

**Acceptance.** T1-DECK and T2-DECK (section 6); G-01, G-05, G-06 and G-08 regression tests.

### 3.4 A4: Per-position tip model

**Problem.** Tip pools are a single integer. The same rack position can be picked twice (G-07);
`getAvailableTips` reports the first N wells regardless of what was used; the `positions` eject mode
is not handled; adding a rack resets a partly used pool to full.

**Design.**

```
TipRackState: name, tip_type, positions: dict[str, TipSlot]   # TipSlot = PRESENT | EMPTY | USED_RETURNED
TipPool: name, racks: list[rack name] (in VENUS's order), cursor policy
```

- `tipPickup` with `tipPool`: choose positions by the VENUS pool policy, measured by capture V-C1
  (expected: column-major from the first rack, skipping empty slots, with channel-to-row
  alignment). Fail with VENUS's code if not enough tips are available (V-C4).
- `tipPickup` with explicit `positions`: fail if any slot is empty (V-C2).
- `tipEject` modes: `waste` (slots stay empty), `return` (back to the pickup slots), `tipPool`
  (back to the pool per V-C3) and `positions` (to the given slots, which must be empty).
- `getTipCounter`, `getAvailableTips`, `getEmptyTips` and `showTipCounter(s)` are derived from
  slot state, never from a separate counter.
- Adding a rack to an existing pool appends its tips without resetting consumed tips (per V-C5).
- MPH96 and MPH384 pickups consume the whole footprint (or the partial rows/cols footprint), aligned
  to the rack per V-E1.

### 3.5 A5: Liquid model

**Problem.** Wells are a bare float with no capacity (G-04). MPH384 aspirate never drains the
source and its tip-capacity check is not cumulative (G-03). Liquid identity is not tracked, and
liquid level is always 0.

**Design.**

```
WellState: volume_ul (None = untracked/unlimited), max_volume_ul (from definition volumeModel),
           contents: dict[liquid_name, volume_ul]
TipContents: volume_ul, contents: dict[liquid_name, volume_ul], liquid_class
```

- One shared `transfer(source_wells, tips, volumes)` / `deposit(tips, dest_wells, volumes)` engine
  is used by channels, MagPip, MPH96, MPH384 and dispense-on-the-fly, so every head obeys the same
  rules.
- Aspirating more than a tracked volume fails with the VENUS code (V-D1). An untracked well stays
  unlimited, but each such aspiration is recorded in `offline.report.untracked_sources` so a planner
  can flag it.
- Dispensing beyond `max_volume_ul` fails or warns per V-D2.
- `liquidLevel_mm` and `liquidVolume_uL` (and the MPH `detectedLiquidHeight`) are computed from the
  definition's `volumeModel` segments. This is an inverse volume→height function, validated against
  V-D3 captures within ±0.5 mm.
- Tip capacity is checked against the registered tip type's `Max Liquid Volume`, cumulatively, for
  every head (V-D4).
- Liquid-class checks: the device check comes from A1. Volume range and tip-type match warn or fail
  per V-D4.

### 3.6 A6: Real labware and liquid-class data

**Problem.** Labware geometry is guessed from substrings of the definition name
(`_grid_size`: "24" → 4×6, "6" → 2×3, ...). Liquid classes are synthetic `Offline_*` names, even
though the SDK ships a catalog (`hamilton_venus/catalog`).

**Design.**

- `venus_run_planner/data/labware/*.json`: v1 definitions captured from VENUS (V-F1), keyed by
  definition name. Lookup order: user-supplied definitions → captured fixtures → synthetic fallback.
- Using a synthetic fallback emits `OfflineFidelityWarning(labware=..., reason="synthetic
  definition")`. In strict mode it raises unless `allow_synthetic_labware=True`.
- `venus_run_planner/data/liquid_classes/*.json`: definitions captured with
  `getLiquidClassDefinitions` (V-F3), so `find_liquid_classes`, device checks and volume ranges use
  real data. The `hamilton_venus.catalog.LIQUID_CLASS` names are exposed as known classes.
- `venus_run_planner/data/instruments/*.json`: `getConfiguration` captures (V-F2), selected with
  `OfflineVenus(instrument="STAR"|"STARlet"|"Vantage"|path)`. Default: STAR with 8 channels,
  iSWAP and MPH96.
- A `tools/capture_fixtures.py` script, run on the VENUS PC, produces all of the above in one pass
  (section 7.1).

### 3.7 A7: Error model

**Problem.** `inject_failure(action, return_code=1, message=...)` raises a flat error with arbitrary
values. Firmware-error recovery paths (error profile, Retry/Cancel/Exclude, operator escalation) are
never exercised. The example harness turns `simulate_error` into a no-op.

**Design.**

- `ErrorCatalog`, loaded from `hamilton_venus/error_simulator/data/error_simulator.json` (the
  same knowledge base the SDK's `simulate_error` uses) plus captured responses (V-G1).
- `OfflineVenus.simulate_error(module, step, error, *, channels=None, count=1)` mirrors the SDK
  signature. `StarClient.simulate_error` / `clear_simulated_errors` are routed to it when offline,
  so example scripts keep their error branches.
- A raised error reproduces the captured VENUS shape: `returnStatus`, `returnCode`,
  `returnParameters` (including per-channel error entries where VENUS gives them) and the error
  notification that feeds `error_resolver`.
- Recovery: when the active error profile chooses Retry, the command is retried against simulator
  state. Exclude marks the channel excluded for that command. Cancel raises. Behavior is
  validated against V-G2.
- Atomicity (already partly present) becomes an invariant: a failed command leaves no state change.
  Tested by T3-ATOMIC.

### 3.8 A8: Standalone devices

HHC, ODTC, Inheco TEC, CAP, tilt module and media fill talk to hardware directly. The SDK already has
`_Sim*Transport` classes for them. On `__enter__`, `OfflineVenus` forces those managers into
simulation (patching their transport factory, or setting `simulate=True`) on every platform.
Opening a real COM/USB/SOAP transport while offline raises `OfflineNotSupportedError`.

### 3.9 A9: Strict-mode hardening

- Every family dispatcher returns `None` for unknown operations (today autoload and teaching return
  `{}`; G-09).
- Actions that intentionally return `{}` are listed in `_ACK_ONLY_ACTIONS` with a reason. Strict
  mode rejects anything that is neither modelled nor listed.
- `strict=True` becomes the default for the test suite and the run planner. Non-strict mode stays
  available for incremental adoption.

### 3.10 A10: Packaging and branch hygiene

- `venus_run_planner` gets its own `pyproject.toml` (e.g. `packages/venus_run_planner/`)
  depending on `hamilton-venus-sdk` with a version floor. Exclude it from the SDK's
  `[tool.setuptools.packages.find]`.
- Its own pytest config, with `--cov=venus_run_planner` and a coverage gate (≥ 95% line, ≥ 85% branch).
- CI runs `ruff`, `mypy --strict` and the full section 6 suite.
- The branch is rebased onto vendor `main` (which currently carries `2e99239 run planner WIP`
  and lacks `Release 20261201.1`).

---

## 4. Gap register

Severity: **High** = a script can pass offline and fail in VENUS (or the reverse) in normal use;
**Med** = wrong in less common paths or affects resilience; **Low** = cosmetic or consistency.

| ID | Gap | Sev | Fix | Acceptance test | Capture |
|---|---|---|---|---|---|
| G-01 | `get_labware_location` / `get_top_labware` / carrier-site queries report the pre-move site after a transport move | High | A3 | T1-DECK-MOVE-QUERY | V-B1 |
| G-02 | `getLabwareParamsFromID` reads `labwareId`; the SDK sends `labwareName`, so lookups return a default 8×12 plate | High | A2 | T0-REQ-COVERAGE, T1-LW-PARAMS | V-F1 |
| G-03 | MPH384 aspirate does not drain source wells; tip capacity is not cumulative | High | A5 | T1-MPH384-TRANSFER, T3-CONSERVE | V-E3 |
| G-04 | No well maximum volume; overfill accepted | Med | A5 | T2-LIQ-OVERFILL | V-D2 |
| G-05 | Pipetting from labware not on the deck, or a nonexistent well, is accepted | High | A3/A5 | T2-DECK-UNKNOWN-LW | V-A3 |
| G-06 | No occupancy, site-count or carrier-existence checks; carriers are fixed at 5 sites | High | A3 | T2-DECK-PLACE | V-A2 |
| G-07 | Tip slots not tracked; same position can be picked twice; `positions` eject mode ignored; pool reset on rack add | High | A4 | T1-TIP-*, T2-TIP-* | V-C1..C5 |
| G-08 | Saved-deck lifecycle inconsistent (delete leaves the layout; `saveDeck` ignores overwrite; load restores labware only) | Med | A3 | T1-DECK-SAVE-LOAD | V-F4 |
| G-09 | Strict mode accepts unknown `autoload.*` / `teaching.1mL.*` | Med | A9 | T0-STRICT | none |
| G-10 | SDK pre-send checks bypassed (liquid-class device mismatch, liquid-class push, tip-reach warnings) | High | A1 | T0-SEAM-* | V-D5 |
| G-11 | Unmodelled client attributes return `MagicMock`s silently | Med | A1 | T0-NO-MAGICMOCK | none |
| G-12 | Labware geometry guessed from names; liquid classes synthetic | High | A6 | T1-LW-CATALOG, T5 replay | V-F1, V-F3 |
| G-13 | Injected errors not VENUS-shaped; recovery paths never run; `simulate_error` stubbed in examples | High | A7 | T2-ERR-*, T4-EX-ERRORS | V-G1, V-G2 |
| G-14 | Liquid level always 0; no liquid identity | Med | A5 | T1-LIQ-LEVEL, T1-LIQ-COMPOSITION | V-D3 |
| G-15 | Standalone devices may try real hardware on Windows | Med | A8 | T0-DEVICES-SIM | none |
| G-16 | Completeness test treats any exception as "handled"; f-string actions are hand-listed | Med | A2/A9 | T0-DISCOVERY | none |
| G-17 | Package ships inside the SDK wheel; coverage not measured; branch diverged from vendor `main` | Med | A10 | CI config | none |
| G-18 | Labware name case handling inconsistent (lowercased internally, not in constructor inputs) | Med | A3 | T1-DECK-NAMES | V-A1 |
| G-19 | MPH96 on 384-well plates: quadrant/offset handling not modelled | Med | A4/A5 | T1-MPH96-384 | V-E2 |
| G-20 | Autoload track resolution falls back to "max+1" when unknown; barcode scan behavior not modelled | Low | A3 | T1-AUTOLOAD | V-H1 |

---

## 5. Design rules for all handlers

1. **Validate, then mutate.** Every handler computes the complete new state, raises if anything
   is invalid, and only then commits. No partial state on failure.
2. **One owner per fact.** Deck placement is owned by `DeckModel`, tip slots by `TipRackState`,
   and liquid by `WellState`/`TipContents`. Nothing caches a copy.
3. **Typed in, typed out.** Requests are parsed through the SDK's request model and responses
   through its response model (A2 plus `_contracts.py`).
4. **No silent defaults for unknown inputs.** Unknown labware, wells, pools or devices raise in
   strict mode. In non-strict mode they warn (`OfflineFidelityWarning`) and are recorded in
   `offline.report`.
5. **Errors come from the catalog.** Return codes and shapes come from `ErrorCatalog`/captures,
   never invented. Where VENUS's code is not yet captured, use a reserved range `9xxx`, mark it
   `# TODO(V-...)`, and have T2 tests marked `xfail(reason="awaiting capture V-...")`.
6. **Determinism.** No wall clock, randomness or environment dependence in responses. Timestamps
   come from an injectable clock (`OfflineVenus(clock=...)`).

---

## 6. Test suite

### 6.1 Layout

```
packages/venus_run_planner/tests/
  t0_drift/          # vendor-resilience and seam tests (run first, fast)
  t1_state/          # per-family state behavior
  t2_errors/         # negative and error-parity tests
  t3_properties/     # hypothesis-based invariants
  t4_scenarios/      # example scripts and golden transcripts
  t5_parity/         # replay of captured VENUS run logs
  fixtures/
    venus_runs/<capture-id>/<file>_SdkRunLog.json
    labware/, liquid_classes/, instruments/, errors/
  conftest.py        # offline fixture (strict), fixture loaders, normalization helpers
```

Markers: `@pytest.mark.parity` (needs fixtures), `@pytest.mark.awaiting_capture("V-...")`
(xfail until the fixture exists). CI reports the awaiting-capture count so progress is visible.

### 6.2 T0: Drift and seam (vendor resilience)

| Test | Asserts |
|---|---|
| T0-DISCOVERY | Discovers every action the SDK can send by (a) AST constants, (b) f-strings whose prefix resolves through each class's `_ACTION_PREFIX`, and (c) a recording run that calls every public `StarClient`/`VantageClient` command method with model-generated minimal arguments. The union must equal the handled set plus the explicit exemptions. |
| T0-STRICT | For each discovered family, `<family>.doesNotExist` raises `NotImplementedError` in strict mode. |
| T0-REQ-COVERAGE / T0-RESP-COVERAGE | See A2. |
| T0-REQ-ROUNDTRIP | For each action, build a request with the SDK model (hypothesis `from_type`), serialize `by_alias`, and parse with the simulator's request map. It must round-trip. This catches vendor alias renames. |
| T0-SEAM-SIGNATURES | The A1 patch targets exist with the expected signatures. A failure names the target. |
| T0-SEAM-LC-MISMATCH | A MagPip class on 1 mL channels raises `LiquidClassMismatchError`, and the simulator receives no aspirate. |
| T0-SEAM-LC-PUSH | An aspirate is preceded by `liquidClass.pushLiquidClasses` in `offline.commands`. |
| T0-SEAM-TIP-REACH | A 50 µL tip in a deep-well plate yields the SDK's tip-reach warning via `pop_command_warnings()`. |
| T0-NO-MAGICMOCK | Walk the constructed client object graph: no `unittest.mock` instances are reachable. |
| T0-DEVICES-SIM | Entering `OfflineVenus` forces HHC/ODTC/TEC/CAP/tilt/media-fill managers to simulated transports; constructing a real transport raises. |
| T0-VENDOR-CANARY | A CI job installs the latest vendor `hamilton-venus-sdk` (or vendor `main`) and runs T0 to T4. It runs nightly and on each vendor release. |

### 6.3 T1: State behavior (per family)

Each test drives the real `StarClient`/`VantageClient` and asserts both the response and the
follow-up queries.

**Deck (T1-DECK-\*)**
- ADD-QUERY: add a carrier, plate, tip rack, trough and lid; then `getAdded*`, `getLabwareOnCarrier`,
  `getAvailable/OccupiedCarrierSites`, `getAvailable/OccupiedTracks`, `getTopLabware` and
  `getLabwarePositions` all agree.
- MOVE-QUERY (G-01): for each of `iswap_transport`, `core_transport`, `core_5ml_transport`,
  get+put and return-plate, the location, top labware (old and new site) and occupied sites
  reflect the move.
- STACK: a lid on a plate, then a lid removed by `transport.*.holdLid`; the top labware changes.
- REMOVE: `removeLabware` removes children, barcodes and liquid; the site becomes available.
- SAVE-LOAD (G-08): save → mutate (move, pipette, use tips) → load restores everything; delete
  removes both views; save without overwrite fails per V-F4.
- NAMES (G-18): the case policy from V-A1 is applied consistently across every query.
- LW-PARAMS (G-02) and LW-CATALOG (G-12): definitions come from fixtures; the 384 plate is
  16×24, the 32-tube carrier has 32 numeric positions, and a trough has VENUS's position naming.

**Tips (T1-TIP-\*)**
- POOL-ORDER: sequences of 1, 8 and non-contiguous [1,3,5] pickups consume exactly the slots
  recorded in V-C1.
- EXPLICIT: pickup by position marks the slot used.
- EJECT-MODES: `waste`, `return`, `tipPool` and `positions` leave slot states per V-C3.
- RACK-ADD: adding a rack to a used pool behaves per V-C5.
- MPH-FOOTPRINT: MPH96 full, rows=2, cols=2; MPH384 full; consumed slots match V-E1.

**Liquid (T1-LIQ-\*)**
- TRANSFER: for each head (1 mL, 5 mL, MagPip, MPH96, MPH384, dispense-on-the-fly), source wells
  decrease and destination wells increase by the same amount.
- COMPOSITION: after transfers of water then buffer, the destination contents equal the sum by
  liquid; `get_labware_details` volume equals the total.
- LEVEL (G-14): `liquidLevel_mm` for known volumes in a 96 PCR plate, a deep-well plate and a
  trough is within ±0.5 mm of V-D3.
- TIP-CAPACITY: cumulative aspirates up to and beyond `Max Liquid Volume` for each tip type.

**Transport, autoload, devices, instrument, teaching, tracking**
- Held-labware state through get → put, get → return, get → waste and present-and-scan.
- Autoload load/unload by id and by track; sensor status; barcode returns for `*`, explicit
  positions and none (V-H1).
- HHS/WXS: device ids, lock, shake, temperature start/wait/stop, tare and weight.
- TADM get/set per channel type; front cover; pipetting arm; maintenance.
- Teaching needle lifecycle and measurements; tracking barcodes and volumes.

### 6.4 T2: Errors and negative parity

Each row is a test that asserts the exception type, `return_code`, the `returnParameters` keys
(and per-channel entries where applicable) and **no state change** (snapshot before and after).
Expected values come from the named capture. Until a capture exists, the test is
`awaiting_capture`.

| Test | Operation | Capture |
|---|---|---|
| T2-DECK-PLACE-OCCUPIED | Plate onto an occupied site | V-A2 |
| T2-DECK-PLACE-BAD-SITE | Site 9 on a 5-site carrier | V-A2 |
| T2-DECK-PLACE-NO-CARRIER | Parent carrier does not exist | V-A2 |
| T2-DECK-DUP-ID | Duplicate labware id | V-A2 |
| T2-DECK-UNKNOWN-LW | Aspirate from labware not on the deck; from well `Z99` | V-A3 |
| T2-XPORT-OCCUPIED | Move onto an occupied site | V-B2 |
| T2-XPORT-PARK-HOLDING | Park the iSWAP while holding | V-B2 |
| T2-XPORT-RETURN-NO-ORIGIN | Return with no origin | V-B2 |
| T2-TIP-EXHAUSTED | Pickup from an empty pool | V-C4 |
| T2-TIP-EMPTY-SLOT | Explicit pickup from an empty slot | V-C2 |
| T2-TIP-ALREADY-LOADED | Pickup with a tip on | V-C2 |
| T2-TIP-NONE-LOADED | Eject or aspirate with no tip | V-C2 |
| T2-LIQ-UNDERFILL | Aspirate more than the tracked volume, LLD off and on | V-D1 |
| T2-LIQ-OVERFILL | Dispense beyond well capacity | V-D2 |
| T2-LIQ-TIP-OVERFILL | Aspirate beyond tip capacity | V-D4 |
| T2-LIQ-DISPENSE-MORE | Dispense more than the tip holds | V-D4 |
| T2-LC-DEVICE | Class for another device (SDK-side) | V-D5 |
| T2-LC-TIP / T2-LC-RANGE | Class for another tip type; volume outside range | V-D4 |
| T2-ERR-INJECT-\<module\>-\<step\> | One `simulate_error` per family: channel pickup, aspirate (insufficient liquid, clot), dispense, MPH96 pickup, iSWAP get, autoload load | V-G1 |
| T2-ERR-RECOVERY-\<choice\> | Retry, Cancel and Exclude under the standard error profile; the resulting state and calls match | V-G2 |

### 6.5 T3: Property-based invariants (hypothesis)

A stateful `RuleBasedStateMachine` generates random valid and invalid command sequences over a
small deck (1 plate carrier, 2 plates, 1 trough, 1 tip rack, 1 lid). After every step it checks:

- **T3-CONSERVE**: total liquid (all wells + all tips + an accumulated "waste" tally from ejected
  tips) is constant except for explicit `setLabwareVolume`.
- **T3-TIPS**: present slots + tips on heads + tips in waste = initial tips (+ racks added).
- **T3-UNIQUE-PLACEMENT**: every labware item is in exactly one placement, and no site holds two
  base items.
- **T3-QUERY-CONSISTENCY**: every status query agrees with `DeckModel` (location, top labware,
  sites, tracks, pool counts).
- **T3-ATOMIC**: when a command raises, the full `SimulatorSnapshot` is unchanged.
- **T3-CONTRACT**: every response validates against its SDK model.
- **T3-DETERMINISM**: replaying the same command sequence yields byte-identical responses.

### 6.6 T4: Scenarios and golden transcripts

- **T4-EX-ALL**: all STAR/Vantage example scripts run in strict mode (as today), now with the
  A1 seam and *without* stubbing `simulate_error` (G-13).
- **T4-EX-GOLDEN**: each example's normalized command transcript (`offline.dump()`) is stored
  under `fixtures/golden/`. A diff fails the test, and `--update-golden` re-records. This catches
  behavior changes from vendor updates in the SDK layer above the seam.
- **T4-EX-ERRORS**: for examples with error branches, run once with each branch's error injected
  and assert the script reaches its recovery path.
- **T4-WORKFLOWS**: representative planner workflows (serial dilution, plate replication with
  MPH96, cherry-pick from tubes, normalization from a worklist, lid handling with an incubation
  step) assert the final deck and liquid state.

### 6.7 T5: Parity replay against captured VENUS runs

This layer is what *demonstrates* fidelity: VENUS supplies the expected answers.

**Fixture format.** The unmodified `*_SdkRunLog.json` from a VENUS run (simulation mode is
acceptable unless the capture says hardware), plus a sidecar `capture.yaml`:

```yaml
id: V-C1
venus_version: "6.x.y"
sdk_version: "20261201.1"
instrument: STAR            # from configuration.getConfiguration
mode: simulation            # or hardware
deck: fixtures/venus_runs/V-C1/deck.json   # deck.getCurrentLayout at start
initial_state:              # anything set before the logged commands
  well_volumes: {...}
notes: "..."
```

**Replay algorithm (T5-REPLAY).**

1. Build `OfflineVenus(instrument=capture.instrument)` and restore the deck and initial state.
2. Read `command_request` / `command_response` pairs in `sequence` order from the run log.
3. Send each request's `(category, action_name, parameters)` to the simulator at the seam.
4. Compare the simulator's response with VENUS's under the normalization rules below. Compare
   success with success; on failure compare `returnCode` and `returnParameters` keys.
5. Report per-field diffs. A replay passes when all pairs match.

**Normalization rules** (`fixtures/normalization.yaml`, versioned):

| Field class | Rule |
|---|---|
| Timestamps, GUIDs, message ids, run ids | Ignored |
| Free-text `message` fields | Ignored unless listed as parsed by the SDK |
| Coordinates (x, y, z) | Absolute ±0.1 mm when `capture.mode == hardware`; skipped for synthetic deck coordinates until A6 geometry is complete |
| Liquid level / height | ±0.5 mm |
| Volumes | ±0.01 µL |
| Weights, temperatures | Ignored (device physics) |
| Field presence | Must match exactly (optional fields present or absent as in VENUS) |
| Types | Must match exactly |

**T5-RUNLOG-DIFF.** In addition to replay, run the *same script* offline with
`run_log_dir=...` and diff the two run logs' command sequences. This catches differences in what
the SDK sends (e.g. a liquid-class push or tip-counter query that only happens when VENUS answers
in a certain way).

### 6.8 Fidelity scorecard

A pytest plugin (`--fidelity-report`) aggregates results into `fidelity_report.md`:

```
Family        F0  F1  F2  F3        F4        awaiting
channels.1mL  ✓   ✓   ✓   14/14     9/9       0
mph96         ✓   ✓   ✓   6/7       3/5       V-E2
deck          ✓   ✓   ✓   9/9       6/6       0
...
```

CI fails if any family drops a level relative to the committed `fidelity_baseline.json`.

---

## 7. VENUS capture plan

Captures are run on a VENUS PC (simulation mode unless marked **HW**). Each produces a run log
plus `capture.yaml` (section 6.7) and is placed in `fixtures/venus_runs/<id>/`.

### 7.1 Capture setup

1. Environment:
   - `HAMILTON_VENUS_RUN_LOG_ENABLED=true`
   - `HAMILTON_VENUS_RUN_LOG_DIR=<capture folder>`
   - Raise `run_log.max_payload_bytes` (default 1 MiB; larger payloads are replaced with
     `{"_truncated": true}`) to e.g. 16 MiB in the SDK config file, so definitions and layouts
     are captured in full.
2. Start each capture from a known deck. Call `deck_get_current_layout()` first so the layout is
   in the log.
3. Use one script per capture id, named `capture_<id>.py`. `tools/capture_fixtures.py` bundles
   them and writes `capture.yaml` automatically (VENUS and SDK versions, instrument configuration).
4. For error captures, wrap each call in `try/except VenusCommandFailedError` and continue, so one
   capture records several errors.

### 7.2 Capture list

**A. Naming and deck validation**
- **V-A1** Add a carrier `MyCarrier` and plate `MyPlate` (mixed case). Query `get_added_plates`,
  `get_labware_location("MyPlate")` and `get_labware_location("myplate")`. *Question:* does VENUS
  preserve case, and is lookup case-insensitive?
- **V-A2** Error cases, each captured: a second plate on an occupied site; site 9 on a 5-site
  carrier; a missing carrier id; a duplicate plate id; a lid on a plate; a plate on a lid; a plate
  on an adapter/pedestal. *Question:* which placements does VENUS refuse, with what code?
- **V-A3** Aspirate with `labwareId` not on the deck; aspirate from well `Z99` of a real 96 plate.
- **V-A4** On a STAR and on a Vantage, call `instrument_get_deck_tracks()` and
  `instrument_get_deck_dimensions()`, then `add_carrier` at the highest reported track and one past it.
  *Question:* how many tracks does each deck have, and how does VENUS reject a carrier past the
  last one? (The simulator uses STAR 54 and a provisional Vantage 60, `VANTAGE_TRACK_COUNT`.)

**B. Transport**
- **V-B1** For each of `iswap_transport`, `core_transport`, and `iswap_get_labware` +
  `iswap_put_labware`, query `get_labware_location`, `get_top_labware` (old and new site),
  `get_occupied_carrier_sites` and `get_labware_on_carrier` afterwards.
- **V-B2** Move onto an occupied site; `iswap_park` while holding; `transport_return_labware` with
  no origin; `transport.*.holdLid` then a query of the plate's top labware.
- **V-B3** Transport destination resolution. In VENUS a transport takes a source and a destination
  labware sequence; the SDK sends only `labwareName` plus a destination `carrier`/`site`, so the
  WebAPI builds the destination itself. With `iswap_transport` and with `iswap_get_labware` +
  `iswap_put_labware`, move a plate and, separately, a lid onto (a) an empty site, (b) a site
  holding a plate, (c) a site holding a lidded plate. Also put a held lid (from `core_hold_lid`)
  back to the carrier/site of its own plate. Record each response and return code, then
  `get_top_labware`, `get_labware_location` and `get_occupied_carrier_sites`. *Question:* does
  the WebAPI aim at the site itself, at the top of the stack on it, or refuse; and does that
  depend on the labware pair? Run in VENUS simulation mode first: case (b) can collide on
  hardware. Repeat on hardware only with empty labware and someone watching.

**C. Tips**
- **V-C1** A 96-tip pool. Pickups of 1 channel, then 8, then channels [1,3,5], with
  `get_available_tips` after each. *Question:* which slots are consumed, and in what order?
- **V-C2** Explicit-position pickup, eject to waste, pickup of the same slot again. Pickup with a
  tip already loaded. Eject with no tip.
- **V-C3** Eject with each mode (`waste`, `return`, `tipPool`, `positions`), with
  `get_tip_counter` and `get_available_tips` after each.
- **V-C4** Exhaust a pool, then pick up once more. Capture the code and whether VENUS prompts for
  a reload.
- **V-C5** Use 10 tips, then `add_tip_rack` into the same pool; query the counter.

**D. Liquid**
- **V-D1** `set_labware_volume` a well to 100 µL; aspirate 150 µL with LLD off, then with LLD on
  (cLLD), then with pLLD if available. *Question:* does VENUS's volume tracking error, clamp or go
  negative?
- **V-D2** Dispense repeatedly into one well past its maximum volume; `get_labware_details` after
  each.
- **V-D3** For a 96 PCR plate, a 1 mL deep-well plate and a trough: set volumes of 10, 50, 100 and
  200 µL (scaled to the container), then `detect_liquid_level` and one aspirate on each. Record
  `liquidLevel_mm` / `liquidVolume_uL`. **HW** preferred (real LLD heights); simulation also useful.
- **V-D4** Aspirate beyond tip capacity (350 µL on 300 µL tips). Use a liquid class for another tip
  type. Use a volume outside the class's range. Dispense more than the tip holds.
- **V-D5** A 96-head liquid class on 1 mL channels. *Expected:* SDK-side
  `LiquidClassMismatchError`, nothing sent; confirms the A1 behavior.

**E. Multi-probe heads**
- **V-E1** MPH96 full pickup, `rows=2`, `cols=2`; MPH384 full pickup. Then `get_available_tips`.
- **V-E2** MPH96 aspirate and dispense on a 384-well plate. *Question:* which parameter selects
  the quadrant, and which wells change?
- **V-E3** MPH384 aspirate from a plate with tracked volumes; `get_labware_details` afterwards.

**F. Reference data**
- **V-F1** `get_labware_params_from_id` for: 96 PCR, 96 flat, 96 deep-well 1 mL and 2 mL, 384
  plate, 24-well plate, 32-tube carrier (and a 24-tube carrier), troughs (60 mL, 120 mL), 50/300/1000
  µL and 5 mL tip racks, an NTR, a plate carrier, a tip carrier, a lid. Also
  `labware.getLabwareDefinitions` for the full catalog in one payload.
- **V-F2** `configuration.getConfiguration`, `getDeckTracks`, `getDeckDimensions` and
  `getWasteLocations` for each instrument you target (STAR, STARlet, Vantage).
- **V-F3** `liquidClass.getTipTypes`, and `liquidClass.getLiquidClassDefinitions` with no
  filters (all classes).
- **V-F4** Saved decks: save, save again without overwrite, `get_saved_deck`, `get_saved_decks`,
  delete, then `get_saved_deck` again.

**G. Errors** (VENUS simulation mode with the SDK `simulate_error`)
- **V-G1** One error per module/step: channel tip pickup (no tip), aspirate (insufficient liquid;
  clot), dispense, MPH96 tip pickup, iSWAP get (plate not found), autoload load (carrier not
  detected). Record the full `CommandResponse`, the SignalR error notification and the
  `error_resolver` decision.
- **V-G2** Repeat three V-G1 cases under the standard error profile, answering Cancel, Retry and
  Exclude (where offered). Record the command sequence and the final state.

**H. Autoload**
- **V-H1** `load_carrier` with barcode scanning on: all barcodes present, one missing, and
  scanning off. Record `barcodeReturns`.

### 7.3 Priority order

1. **V-F1, V-F2, V-F3** (reference data). These unblock A6 and most T1 assertions.
2. **V-A1, V-A2, V-A4, V-B1, V-B3, V-C1, V-C3, V-D1** (decide the core state-model policies).
3. **V-G1, V-G2** (error parity).
4. The rest.

---

## 8. Milestones

| M | Content | Exit criteria |
|---|---|---|
| M1 | A1 seam, A2 request contracts, A9 strict mode, A10 packaging and CI | T0 green except T0-DEVICES-SIM (moved to M4); G-02, G-09, G-10, G-11, G-16 and G-17 closed; existing tests still pass |
| M2 | A3 deck model, A4 tip model | T1-DECK/TIP green; T3 TIPS/UNIQUE/QUERY/ATOMIC green; G-01, G-05..G-08, G-18 closed (policies may be provisional until captures) |
| M3 | A5 liquid model, A6 data (after V-F) | T1-LIQ green; T3-CONSERVE green; G-03, G-04, G-12, G-14, G-19 closed |
| M4 | A7 errors, A8 devices | T0-DEVICES-SIM green; T2 green except awaiting-capture rows; T4-EX-ERRORS green; G-13 and G-15 closed |
| M5 | T5 parity on captured runs | All captured V-ids replay clean; scorecard committed as the baseline |

---

## 9. Open questions (each answered by a capture)

| Q | Question | Answered by |
|---|---|---|
| Q1 | Does VENUS preserve labware id case, and is lookup case-insensitive? | V-A1 |
| Q2 | Which placements/stacks does VENUS refuse, and with which codes? | V-A2 |
| Q3 | Tip pool selection order for single, multi and non-contiguous channel pickups | V-C1 |
| Q4 | Effect of each eject mode on the counter and slots | V-C3 |
| Q5 | Does VENUS volume tracking error on underfill/overfill, or only track? | V-D1, V-D2 |
| Q6 | Height ↔ volume accuracy of VENUS's container model | V-D3 |
| Q7 | MPH96 quadrant handling on 384-well plates | V-E2 |
| Q8 | Exact error response shapes and recovery sequences | V-G1, V-G2 |
| Q9 | How many deck tracks do STAR and Vantage have (Vantage: 59 or 60)? | V-A4 |
| Q10 | Where does the WebAPI put labware transported to an occupied site: on the site, on top of the stack, or nowhere (refused)? Does it depend on the labware pair? | V-B3 |

---

## Appendix A: Probe scripts that reproduced G-01 to G-10

The review's probe scripts become the first regression tests (`t1_state/test_review_regressions.py`).
Each probe below currently *passes silently* and must raise or report correctly after the fix:

| Gap | Probe |
|---|---|
| G-01 | Add a plate at `Car` site 1, `iswap_transport` to site 3, then `get_labware_location` returns site 1 |
| G-02 | Add a `Cos_384_Sq` plate; `getLabwareParamsFromID {"labwareName": ...}` returns 8×12 |
| G-03 | `tip_pick_up_mph384`; `aspirate_mph384` 20 µL from a well holding 10 µL; the well stays at 10 µL |
| G-04 | 500 µL dispensed into a `Cos_96_Rd` well |
| G-05 | Aspirate from `NotOnDeck@Z99` |
| G-06 | Two plates on one site, site 9 of `PLT_CAR_L5_MTP`, a plate on a missing carrier |
| G-07 | Explicit pickup of rack `A1` twice with an eject in between |
| G-08 | `deck_save` → `deck_delete_saved` → `getSavedDeck` still returns the layout |
| G-09 | Strict mode: `autoload.doesNotExist` returns `{}` |
| G-10 | A 96-head liquid class on `channels.1mL.aspirate` is accepted |
