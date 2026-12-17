# Liquid Handling Rules and Constraints

**Scope:** Hamilton STAR and Vantage liquid handling with the `hamilton_venus` SDK (`StarClient` / `VantageClient`), in simulation and on hardware. Calls and parameters below are the SDK's own names; check any call with `describe_sdk_command` before using it. Rules marked *(VENUS)* describe behavior VENUS enforces; everything else is practice that prevents common failures.

**Purpose:** Prevent invalid command sequences, volume violations and liquid class mismatches that lead to runtime failures, wasted reagents or hardware errors. For choosing and tuning liquid classes (dispense mode, LLD, mixing, MAD / ADC / TADM, 384 head) use the liquid class optimization guide; for carriers and labware heights use the labware compatibility guide; for plate transport use the gripper transport guide.

---

## Critical Rule: State Tracking is Manual

The SDK and VENUS execute commands as issued. They do not track tip or liquid state or validate sequences for you, and some mistakes are not caught in simulation (for example dispensing more than was aspirated). **Track tip state, liquid state and command order in the script.**

---

## Rule 1: Tip Pickup Before Aspirate or Dispense

A tip must be on the channel before it aspirates or dispenses.

- 1 mL channels: `tip_pickup`, `aspirate`, `dispense`, `tip_eject`
- 5 mL channels: `tip_pickup_5ml`, `aspirate_5ml`, `dispense_5ml`, `tip_eject_5ml`
- MagPip channels (Vantage): `tip_pickup_magpip`, `aspirate_magpip`, `dispense_magpip`
- MPH96 head: `tip_pick_up_mph96`, `aspirate_mph96`, `dispense_mph96`, `tip_eject_mph96`

```python
# Positions are selector strings: "<labware id>@<wells>"
star.tip_pickup(positions="TipRack1@A1:H1")
star.aspirate(positions="Plate1@A1:H1", volumes=50.0, liquid_class=lc)
star.dispense(positions="Plate2@A1:H1", volumes=50.0)
star.tip_eject()
```

Aspirating with no tip loaded fails. To check which channels hold tips: `star.tip_check().return_parameters.active_channels`.

---

## Rule 2: Aspirate Before Dispense

Dispense uses the liquid class of the most recent aspirate on that channel, so a dispense with nothing aspirated fails with *"Cannot dispense before aspiration"* *(VENUS, 0x28-0x2-0x80a)*.

```python
star.tip_pickup(positions="TipRack1@A1")
star.aspirate(positions="Source@A1", volumes=200.0, liquid_class=lc, channels=[1])
star.dispense(positions="Dest@A1", volumes=100.0, channels=[1])
star.dispense(positions="Dest@A2", volumes=100.0, channels=[1])
star.tip_eject(channels=[1])
```

- Total dispensed must not exceed what was aspirated. This is **not caught in simulation**, so check it in the script.
- A multi-dispense needs a **Part-volume** liquid class (`..._DispenseJet_Part` or `..._DispenseSurface_Part`) and an aspirate large enough for all aliquots plus the pre- and post-dispense volumes. See the optimization guide (multi-dispense).

---

## Rule 3: Eject Only Loaded Tips

Don't eject without a pickup, and don't eject twice. Use `tip_check()` when the state is uncertain, for example in a script that may be re-run or branches.

```python
status = star.tip_check()
if not status.return_parameters.active_channels:
    star.tip_pickup(positions="TipRack1@A1", channels=[1])
```

---

## Rule 4: Volume Must Fit the Tip (No Auto-Splitting)

The system does not split a volume that is larger than the tip. Check the volume against the tip before issuing the command, and split the transfer yourself or use a larger tip.

**Don't hardcode tip capacities or tip type ids.** Read them from the installed system:

```python
tips = star.get_registered_tip_types()        # {tip type id: TipTypeInfo}
info = tips[4]                                 # example id: 1000 µL tip
info.max_liquid_volume, info.max_tip_volume, info.filter, info.conductive, info.tip_length
```

- `max_liquid_volume` is the most liquid the tip may hold (10 / 50 / 300 / 1000 µL for the standard 10 / 50 / 300 / 1000 µL tips; 5000 µL for the 5 mL tip). `max_tip_volume` is the total tip volume including air (for example 15 / 65 / 400 / 1250 µL), and is smaller for filter tips.
- Example ids on a typical STAR installation: 0 = 300 µL, 1 = 300 µL filter, 2 = 10 µL, 4 = 1000 µL, 22 = 50 µL, 25 = 5 mL. Ids and the clear (non-conductive) variants vary with the system, so query them.
- MagPip: keep the total aspirated volume (including air and blowout) under the channel's limit, 912 µL.
- A tip type that doesn't match the liquid class stops the step with *"Tip type mismatch"* *(VENUS, 0x28-0x1-0x827)* and a volume outside the class's correction curve gives *"Volume is not in the range of the correction curve"* *(VENUS, 0x6f-0x2-0x55)*.
- Pick the tip so the volume is within roughly 5 - 100 % of its capacity (see the optimization guide), and larger tips are better than splitting a transfer.
- The tip must also be long enough for the container: check with `check_tip_reach` (the tip's `length_below_channel` must cover how deep it pipettes, otherwise the channel itself goes into the well).

```python
total, cap = 1500.0, tips[4].max_liquid_volume
for i in range(math.ceil(total / cap)):
    v = min(cap, total - i * cap)
    star.aspirate(positions="Source@A1", volumes=v, liquid_class=lc, channels=[1])
    star.dispense(positions="Dest@A1", volumes=v, channels=[1])
```

---

## Rule 5: Liquid Class on Every Aspirate

`liquid_class` is a required argument of `aspirate`, `aspirate_5ml`, `aspirate_magpip` and `aspirate_mph96`. Dispense takes no liquid class and uses the aspirate's.

The aspirate and dispense also have settings objects: `AspirateSettings` and `DispenseSettings` (LLD, submerge depth, fixed height, mixing, dispense mode, touch-off, and so on). Choose them for the liquid and the labware; don't leave the defaults. See the optimization guide.

```python
from hamilton_venus.models import DispenseSettings
from hamilton_venus.models.enums import DispenseMode

star.dispense(
    positions="Dest@A1:H1", volumes=50.0,
    settings=DispenseSettings(dispense_mode=DispenseMode.SURFACE_EMPTY_TIP),
)
```

`DispenseMode` values: `JET_PART_VOLUME` 0, `JET_EMPTY_TIP` 1, `SURFACE_PART_VOLUME` 2, `SURFACE_EMPTY_TIP` 3, `DRAIN_TIP_JET_MODE` 4, `FROM_LIQUID_CLASS` 8 (default), `BLOWOUT_TIP` 9. Leave it at `FROM_LIQUID_CLASS` unless the liquid class mode needs overriding.

**MAD and ADC settings:** MAD (`mad_enabled=True`, `mad_threshold=...`) exists only on the aspirate step and is off by default; it switches off again on the next aspirate that doesn't set it. ADC (`adc=True`) exists on both steps; if you enabled it, set `adc=False` on the next step that should not use it. ADC needs a liquid class with little or no transport air gap (0 - 3 µL).

**LLD and tips:** cLLD works only with black (conductive) tips; pLLD works with black and clear tips but needs fresh, dry tips (a pre-wetted or reused tip gives false detections) and cannot be used with Consecutive Aspiration.

---

## Rule 6: Don't Mix Channel Types in One Command

Each command acts on one kind of channel: 1 mL channels, 5 mL channels, MagPip channels (Vantage) or the MPH96 head. Use the matching command family from Rule 1, and pick channel numbers from `instrument_get_configuration`.

```python
star.tip_pickup(positions="TipRack1@A1:D1", channels=[1, 2, 3, 4])
star.tip_pickup_5ml(positions="TipRack5ml@A1:D1", channels=[1, 2, 3, 4])   # only on systems with 5 mL channels
```

---

## Rule 7: Position Count Must Match Channel Count

Give one position per channel, or a single selector that expands to the same number of positions.

```python
star.tip_pickup(positions="TipRack1@A1:D1", channels=[1, 2, 3, 4])    # 4 positions, 4 channels
star.aspirate(positions="Plate1@col:1", volumes=50.0, liquid_class=lc)  # a column = 8 wells = 8 channels
```

Selectors: `"Plate1@A1:H1"`, `"Plate1@col:1"`, `"Plate1@all"`. Use `well_order=` to control how a selector is assigned to channels. 8 positions with 4 channels (or the reverse) fails.

---

## Rule 8: Use Consistent MPH96 Patterns

The MPH96 head picks up a full set of tips from fixed tip racks (`add_tip_rack`), nested tip racks (`add_ntr`) and tip boxes (`add_tip_box`). A partial pickup (some columns or rows) needs a tip support on the carrier site, added to the layout first with `add_tip_support(carrier_id, site)`; `mph96_clear_tip_support(tip_pool)` clears it.

```python
from hamilton_venus.models.enums import MphPickupMode

pattern = ["A1", "B1", "C1", "D1", "E1", "F1", "G1", "H1"]
star.tip_pick_up_mph96_partial(mode=MphPickupMode.COLUMNS, count=1, tip_pool="Tips96")
star.aspirate_mph96("Plate1", mph_pattern=pattern, volume=50.0, liquid_class=lc)
star.dispense_mph96("Plate2", mph_pattern=pattern, volume=50.0)
star.tip_eject_mph96()
```

Use the same pattern (`mph_pattern`) for the aspirate and dispense that belong to a partial pickup. A mismatch accesses the wrong wells.

- **List order is not channel order.** The head re-sorts the wells to suit the tips it holds (the last pickup mode and the labware's rotation) before aspirating or dispensing, so you cannot map sources to targets by reordering the list.
- **384-well plates need an explicit quadrant.** With no list, every well of the labware is selected, which on a 384-well plate is more than the 96 head can address and fails the step. Pass the 96 wells of one quadrant, for each of the four quadrants.
- **Eject takes no list in `mph_pattern`.** `tip_eject_mph96`'s `mph_pattern` is an `MPH96Pattern` value. To eject to chosen wells, pass the list as `mph_selection` with `eject_mode=EjectMode.POSITIONS`. Check the values `MphPickupMode` offers with `describe_sdk_command("tip_pick_up_mph96_partial")`.

---

## Rule 9: Add Labware to the Layout Before Using It

Add carriers and labware to the deck layout first; referencing an unknown id fails with "labware not found". Ids come from the SDK catalog (`search_labware`); VENUS stores labware ids in lower case.

```python
star.add_carrier("PLT_CAR_L5AC", left_track=10, labware_id="plates")   # check width_tracks with search_labware first
star.add_carrier("TIP_CAR_480BC", left_track=17, labware_id="tips")
star.add_plate("Cos_96_Rd", "plates", site="1", plate_id="plate1")
star.add_tip_rack("Tip_Rack_50ul", "tips", site="1", tip_pool="Tips50")
```

For tubes use `add_tube_carrier` with an `SMP_CAR_*` carrier. After adding tip racks, reset the tip counters (Rule 10). Use `describe_sdk_command` for the exact parameters, and the labware compatibility guide for which carrier fits which labware.

---

## Rule 10: Tip Pools and Tip Counters

A tip pool is named when a rack is added (`add_tip_rack(..., tip_pool="Name")`); there is no separate create call. After the last rack is added, initialize the counter with `tip_pool_initialize_tip_counter("Name")` (also `tip_pool_reset_tip_counter`, `tip_pool_show_tip_counters`): in simulation reset it, on a live instrument confirm the rack contents with the user first. Without it, the first pickup fails with "Rack transport is not possible". See the tip counter setup guide.

```python
star.add_tip_rack("Tip_Rack_50ul", "tips", site="1", tip_pool="Tips50")
star.tip_pool_reset_tip_counter("Tips50")        # simulation
star.tip_pickup(tip_pool="Tips50", channels=[1, 2, 3, 4])
```

---

## Rule 11: Liquid Class Must Match the Device, Tip, Dispense Mode and Liquid

A liquid class is defined for one combination of liquid, tip type and dispense mode, and VENUS rejects a class that doesn't match the tip. Pick the class with `find_liquid_classes` (device, tip pool or tip type, dispense mode, volume), never by guessing a name.

Hamilton's naming pattern is `<TipPrefix>_<Liquid>_Dispense<Jet|Surface>_<Empty|Part>`, for example `StandardVolume_Water_DispenseJet_Empty`, `LowVolume_Water_DispenseSurface_Part`. The prefix names the tip (for example `LowVolume` = 10 µL, `StandardVolume` = 300 µL, `HighVolume` = 1000 µL, `...Filter` for filter tips). Judge a class by its summary and numbers, not only its name. To list the classes installed: `star.get_liquid_classes(tip_type=...).return_parameters.liquid_class_names`.

```python
tip_id = star.tip_pool_get_tip_counter("Tips50").return_parameters.tip_type
matches = star.find_liquid_classes("water", tip_type=tip_id, volume=30.0)
```

Dispense modes (Jet / Surface, Empty / Part) and how to choose them are in the optimization guide. A class that doesn't exist, or one for another tip, fails the step; a class made for another liquid runs but gives inaccurate volumes. Ask the user what the liquid is if it isn't stated. To adapt a class, copy it and edit the copy (predefined classes are write-protected). If TADM is in use, read the mode first with `instrument_get_tadm_mode` (no instrument connection needed): in Monitoring mode pick a TADM-enabled class that has bands for the volume (see the optimization guide, section 9).

---

## Rule 12: Plate Transport

On-deck moves use the CO-RE grips when the instrument has them; the iSWAP (IPG on a Vantage) is for off-deck moves, rotations, extended reach, or when no CO-RE grips are fitted. The full guidance and command list is in the gripper transport guide. The points that matter for pipetting scripts:

- **Eject tips first.** CO-RE grips and the QCG use the 1 mL channels, so tips must be ejected before a CO-RE / QCG move and the grips must be ejected (`core_eject_grips()`) before pipetting again.
- **Park the iSWAP before pipetting** (`iswap_park()`); pipetting with the iSWAP unparked gives a C0 error 24.
- Commands: `core_transport(...)`, `core_transport_return_plate(...)`, `core_hold_lid(...)`, `core_eject_grips()`; `iswap_transport(...)`, `iswap_get_labware(...)` / `iswap_put_labware(...)`, `iswap_park()`. Add the CO-RE grip tool to the layout first (`add_1ml_core_grip()`, or `add_qcg()` for Fluid Motion channels and Vantage).

---

## Rule 13: Mix With the Step's Settings, Not Extra Calls

A mix is part of an aspirate or dispense, set with `mix_cycles` and `mix_volume` (and `mix_position`, a relative move from the aspirate / dispense position; 0 mixes where the channel already is) in `AspirateSettings` / `DispenseSettings`, or the MPH96 / MPH384 settings.

- **Mix on aspirate runs before the aspirate** (pre-mix).
- **Mix on dispense runs after the dispense** (post-mix). The dispense must end in the liquid: use a Surface Empty liquid class.
- The channels don't move to the transport height between the mix and the aspirate / dispense, so there are no extra movements.
- **A mix on its own** is one aspirate of 0 µL with mix settings.

```python
# INVALID: a mix written as extra calls (two more trips to the well)
star.dispense(positions="Dst@col:1", volumes=200.0)
star.aspirate(positions="Dst@col:1", volumes=150.0, liquid_class=WATER_SURFACE)
star.dispense(positions="Dst@col:1", volumes=150.0)

# VALID: the dispense mixes after dispensing
star.dispense(positions="Dst@col:1", volumes=200.0,
              settings=DispenseSettings(mix_cycles=3, mix_volume=150.0))

# VALID: pre-mix the source, then aspirate, in one call
star.aspirate(positions="Src@col:1", volumes=200.0, liquid_class=WATER_SURFACE,
              settings=AspirateSettings(mix_cycles=3, mix_volume=150.0))

# VALID: a mix on its own
star.aspirate(positions="Dst@col:1", volumes=0.0, liquid_class=WATER_SURFACE,
              settings=AspirateSettings(mix_cycles=3, mix_volume=150.0))
```

---

## Errors You Will Actually See

| Message | Cause | Fix |
|---|---|---|
| Cannot dispense before aspiration (0x28-0x2-0x80a) | Dispense with nothing aspirated | Aspirate first (Rule 2) |
| Tip type mismatch (0x28-0x1-0x827) | Liquid class made for another tip | Pick the class for the loaded tip (Rule 11) |
| Volume is not in the range of the correction curve (0x6f-0x2-0x55) | Volume outside what the class covers | Use a class / tip for that volume (Rule 4) |
| Rack transport is not possible | Tip counter not initialized | Rule 10 |
| Labware not found | Id not in the layout | Rule 9 |
| `AspirateError`, `DispenseError`, `TipPickupError`, `GripperError` | Enums naming the kind of instrument error, used by error profiles and callbacks. A failed command raises a `VenusError` subclass such as `VenusCommandFailedError` | Read the error text; abort and report to the operator on a real run |
| `VenusCommandAbortedError` | Operator aborted in the VENUS dialog; the SDK has already stopped the client | Don't send more commands |

---

## Robust Scripts

1. Check `tip_check()` before pickup when a script may be re-run.
2. Validate volume against `get_registered_tip_types()` before issuing commands.
3. Say in a comment what state you assume (tips on, liquid in the channel).
4. Validate generated scripts (`validate_script`) before running them.

---

## Checklist for Generated Code

1. Every aspirate / dispense follows a pickup in the same tip lifecycle.
2. Every dispense follows an aspirate with enough volume.
3. Volumes fit the tip; no hardcoded tip ids.
4. Eject only when tips are loaded.
5. Labware is in the layout; tip counters are reset or confirmed.
6. `liquid_class` on every aspirate, chosen with `find_liquid_classes`; settings chosen for the liquid.
7. Position count equals channel count.
8. MPH96 patterns are consistent.
9. Transport: CO-RE grips on-deck, iSWAP only where needed, tips ejected first, iSWAP parked.
10. Mixing uses the aspirate / dispense `mix_cycles` / `mix_volume` (pre-mix on aspirate, post-mix on dispense, 0 µL aspirate for a mix on its own), never extra aspirate + dispense calls.

---

## Summary

| Rule | Constraint | If violated |
|---|---|---|
| 1 | Pickup before aspirate / dispense | No tip loaded |
| 2 | Aspirate before dispense | Cannot dispense before aspiration |
| 3 | Eject only loaded tips | No tip to eject |
| 4 | Volume fits the tip | Tip type / volume error |
| 5 | Liquid class on every aspirate; settings chosen | Missing parameter; poor accuracy |
| 6 | One channel type per command | Invalid channel configuration |
| 7 | Positions match channels | Position mismatch |
| 8 | Consistent MPH96 pattern | Wrong wells |
| 9 | Labware in the layout first | Labware not found |
| 10 | Tip pool counter initialized | Rack transport is not possible |
| 11 | Liquid class matches tip, mode and liquid | Tip type mismatch; inaccurate volumes |
| 12 | Right transport hardware, tips ejected, iSWAP parked | Collision or hardware error |
| 13 | Mix with the step's settings, not extra calls | Extra moves and time |

---

## Document Version

- **Version:** 1.3
- **Last Updated:** 2026-12-09
- **Applies To:** Hamilton STAR and Vantage via the Python SDK
- **Changelog:**
  - v1.3: Added Rule 13 (mixing with the aspirate / dispense settings)
  - v1.2: Examples use the SDK's call names and position selectors; tip capacities come from the installed tip types; liquid class naming and error messages match VENUS; plate transport moved to the gripper transport guide; MAD / ADC / LLD notes.
  - v1.1: Added Rule 12 (plate transport)
  - v1.0: Initial release with Rules 1-11
