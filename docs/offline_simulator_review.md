# Offline Simulator Review and Testing Guide

## Purpose

`venus_run_planner.OfflineVenus` is an in-process companion for exercising the
Hamilton VENUS Python SDK without a running VENUS WebAPI or instrument. It keeps
the real synchronous client, command mixins, Pydantic models, selectors,
compound-command code, and client-side validation active. Only the asynchronous
instrument transport is replaced.

The simulator is intentionally isolated under `src/venus_run_planner`. It depends
on public `hamilton_venus` models and exceptions, but `hamilton_venus` does not
depend on it.

## What Is Verified

The current test suite verifies these properties:

1. Every unique `action_name` found in the StarClient/VantageClient mixins and
   integrated device command modules has an explicit offline handler.
2. Strict mode rejects unknown actions rather than silently returning a
   successful empty response.
3. Actions with public response models are validated against those models before
   being returned.
4. State queried after a command agrees with the command response and with later
   commands, including volumes, tips, locations, status, devices, and counters.
5. All 61 STAR/Vantage example scripts execute against the isolated simulator in
   strict mode with explicit substitutes for external inputs.

The current static action audit covers 223 unique action names:

- 166 actions covered by the earlier simulator state
- 57 actions added by the completion pass
- 0 command actions currently unhandled

## Implemented Command Families

### Liquid handling

- 1 mL channels
- 5 mL channels
- MagPip channels
- MPH96
- MPH384
- Tip pickup/ejection/checking
- Aspire/dispense
- On-the-fly dispense
- Liquid-level query responses
- Channel/head axis movement and status
- Tip capacity derived from the selected tip type

### Deck and labware

- Carrier, plate, tube carrier, reservoir, tip rack, NTR, lid, tip support,
  transport tool, waste, and transport-site mutations
- Add/update/delete/import/read labware definitions
- Shift/tilt acknowledgments with client-side geometry still running
- Saved deck list, save/load/delete
- Saved-layout get/set/current-layout JSON
- `.lay` import result modeling, rack inspection, and rack-as-site responses
- Available/occupied tracks
- Available/occupied carrier sites
- Labware positions, location, coordinates, and top-labware queries
- Transport-tool lookup and IDs
- Synthetic deck layout sections sufficient for deck-position parsing

### Pipetting and instrument services

- Pipetting-arm absolute/relative X state and parking
- Front-cover closed/locked state
- TADM enabled/mode/upload state by channel type
- Instrument initialization, connection, and termination state
- Static maintenance and cleanup state
- Firmware debug state
- Raw firmware responses
- Status-light and load-tray acknowledgments

### Sample tracking and catalogs

- Labware/well barcodes
- Barcode lookup
- Tracked liquid volume
- Tracked labware details
- Tip-pool counters, rack positions, consumed tips, dialogs, and logging state
- Liquid-class names, definitions, filters, import/update/delete
- Registered tip types
- Liquid-class metadata used by `find_liquid_classes`

### Transport and autoload

- 1 mL and 5 mL channel transport
- iSWAP
- Held-labware state
- Move, return, waste, scan, hold/get/put, park, and tracking reset
- Autoload load/unload, tracks, sensors, and barcode-return shapes

### Integrated device commands

#### Hamilton Heater Shaker

- STAR and USB device creation
- Device IDs and metadata
- Status
- Plate lock
- Start/stop/wait shaking
- Start/stop/wait temperature control
- Termination

#### WXS balance

- Initialize/reset/zero
- Tare
- Internal calibration acknowledgment
- Weight read and stability
- Scale parameter changes
- Termination

## Example-Test Harness

The test in `tests/unit/test_offline_examples.py` runs all 61 scripts under
`example_scripts/star` and `example_scripts/vantage` in strict mode.

The harness replaces only external boundaries:

- Windows Dialog Designer calls receive deterministic operator input.
- Windows COM firmware-error injection methods are stubbed; error behavior can
  instead be tested with `OfflineVenus.inject_failure(...)`.
- File dialogs return a temporary `.lay` path.
- `.lay` existence is supplied where the script expects an installed layout.
- A saved deck is pre-created for the deck-position example.
- Sleeps and interactive input are removed.
- Run logs and other generated files are kept outside or cleaned from the
  repository.

The scripts still use the real `StarClient` or `VantageClient`, real mixins,
real compound commands, real Pydantic responses, and the isolated simulator.

## Known Fidelity Limits

These limits are intentional. They must not be interpreted as live-instrument
equivalence.

### Firmware and timing

- Raw firmware commands return a deterministic empty string.
- Firmware-error simulator files are not written; no `HxCfgFile` COM state is
  changed.
- Wait operations complete immediately.
- Timeouts, latency, races, method aborts, and run-control event ordering are
  not reproduced.

### Geometry and mechanics

- Labware definitions not supplied by the caller are synthetic v1 definitions.
- Deck coordinates, arm positions, and transport positions are deterministic,
  not taught or instrument-specific.
- Collision checking, deck envelopes, grip clearance, joint motion, and
  physical reach are not simulated.
- `.lay` files are not parsed by the simulator itself.
- Saved-layout JSON is sufficient for SDK state and deck-position testing, but
  is not a complete VENUS layout-file serializer.

### Measurements and signals

- Liquid level height is normally `0.0`; well volume comes from modeled state.
- TADM curve data is not synthesized.
- Barcodes are deterministic or caller-supplied; scanner hardware behavior is
  not modeled.
- Weight, temperature, shaking speed, maintenance dates, and sensor state are
  logical values rather than hardware measurements.
- Status-light color/progress and load-tray movement are acknowledgments.

### Catalog and file effects

- Liquid-class import/delete/update mutates the simulator catalog, not VENUS.
- Labware import synthesizes a definition rather than converting a `.rck`,
  `.tml`, `.x`, or `.hxx` file.
- Tip-pool logging does not write a VENUS log file.
- Run logs and firmware traces are still separate SDK/runtime concerns.

### Messages

Transport, device, maintenance, and firmware message strings are normalized
deterministic values. Consumers should assert structured fields and state rather
than exact prose unless the response model explicitly documents the text.

## Recommended Review

Reviewers should compare simulator behavior with the public response models in
`src/hamilton_venus/models/command_types.py` and the raw JSON examples under
`docs/json_schemas_*.md`.

For every command family, review:

1. Request field names and aliases
2. Response aliases and required/default fields
3. Atomicity on failure
4. Per-channel slot alignment
5. Tip-type and capacity selection
6. Count invariants (tip counters, HHS devices, tracks, sites)
7. Follow-up query consistency
8. Transition from unknown/unconfigured state to configured state
9. Cross-command state (for example pickup -> aspire -> dispense -> eject)
10. Behavior for multiple labware items, stacks, and simultaneous devices

## Recommended Live/Instrument Testing

Run the following against a real or VENUS-simulated instrument before relying on
offline results as representative:

### Core parity

- Record representative `send_command` requests and responses for one action in
  each command family.
- Compare exact `returnParameters` aliases, optional-field presence, and failure
  return codes.
- Compare one scalar channel selection and one non-contiguous multi-channel
  selection.
- Confirm 1 mL, 5 mL, MagPip, MPH96, and MPH384 capacities for the actual tips.

### Deck and transport

- Add and query a deck containing a carrier, plate, tip rack, trough, lid, and
  transport tool.
- Compare track/site availability, top labware, coordinates, and position lists.
- Exercise direct move, split get/put, scan, return, and waste flows.
- Compare saved/current layout JSON and imported `.lay` position parsing.

### TADM and liquid level

- Confirm TADM mode and upload values for 1 mL, 5 mL, and MPH96.
- Capture real TADM curves and verify all consumers tolerate optional/absent
  curves.
- Compare LLD height/volume values with the same known-volume wells.

### Device integrations

- Exercise HHS create, lock, shake, temperature, wait, stop, and terminate on at
  least one real device.
- Exercise WXS initialize, zero, tare, weight, and parameter updates.
- Compare message text only if application logic relies on it.

### Error behavior

- Inject one command failure per family and confirm that no partial state is
  committed.
- Confirm retry/recovery behavior with the real error profile and operator
  callbacks.
- Run malformed requests and unsupported hardware cases.

## Remaining Review Questions

1. Which raw firmware commands, if any, should strict mode reject by default
   instead of returning a generic firmware response?
2. Should simulator configuration accept an instrument profile (STARlet, STAR,
   STARplus, Vantage) rather than always reporting the current broad capability?
3. Should deck site counts come from actual labware definitions instead of the
   current deterministic five-site carrier model?
4. Should HHS and WXS state be configurable from serialized fixtures?
5. Which TADM and liquid-level response fields are relied on by downstream
   analytics, and should fixtures be replayable from captured run logs?
6. Should saved-layout JSON be round-trippable to a real VENUS import test, and
   which sections are required beyond `CarrierTracking`?
7. Should response message strings be fixture-controlled for exact comparison
   tests?

## Commands to Re-run

```bash
pytest tests/unit/test_offline_simulation.py -o addopts=""
pytest tests/unit/test_offline_examples.py -o addopts=""
pytest tests/unit -o addopts=""
ruff check src/venus_run_planner tests/unit/test_offline_simulation.py tests/unit/test_offline_examples.py
mypy src/venus_run_planner
```

## Caveat

I am a weak model, and my claims about simulator fidelity, completeness, and
VENUS behavior should be independently verified against the live SDK, current
VENUS documentation, and real or VENUS-simulated hardware before release.
