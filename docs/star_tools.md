# STAR Tools functions in the SDK

SDK counterparts of the VENUS `Library\STAR Tools` functions, for `StarClient` and `VantageClient`.
No VENUS changes are needed.

> **Status:** covered by unit tests, and the STAR examples run in VENUS simulation. Not run on
> hardware, and not run on a Vantage. Treat the firmware commands as unverified until you have.

How to use them: [Stay-Low Pipetting](examples/stay_low_pipetting.md),
[Channel Access](examples/channel_access.md), [Piercing a Foil Seal](examples/pierce_seal.md),
[Travel Lanes](examples/travel_lanes.md).

**Known problem (VENUS controller):** `detectLiquidLevel` fails in simulation, so
`detect_liquid_level_volume` cannot be tried there.

## Channel tools (normal SDK commands, VENUS safety checks apply)

| STAR Tools | SDK |
|---|---|
| `CHAN_ACCESS_Sort*` | `plan_channel_access(positions)` (and `_5ml`) |
| `TOOL_CalculateHeightForVolume` / `...VolumeForHeight` | `labware_height_for_volume`, `labware_volume_for_height` |
| `PIP_FindLiquidLevel`, `LIQUID_LEVEL_GetLiquidLevelHeight` | `detect_liquid_level(...).return_parameters.channels` |
| `LIQUID_LEVEL_MeasureLiquidSingle` / `Multi` | `detect_liquid_level_volume(positions, tip_pool)` (and `_5ml`) |
| `MOVE_ChannelsToSequencePosition` | `move_axis_to_positions(positions, z=...)` (and `_5ml`) |
| (heights for piercing and moves) | `labware_heights(labware_name)` |
| `PIERCE_PierceFoilWithChannels` | `move_axis_pierce_seal(positions, foil_height, piercing_depth)` (and `_5ml`) |
| `TRAVEL_LANES_*` | `move_axis_to_travel_lanes`, `move_axis_in_travel_lanes`, `move_axis_to_back` (each also `_5ml`) |

Travel lane sites (`TravelLaneSite`) are where the channels line up in Y while the arm travels in X:

| Constant | Where |
|---|---|
| `MIDDLE_GAP` (default) | Back half of the channels at the back limit, front half at the front limit |
| `CARRIER_SITE_1` | Rearmost plate carrier site, Y 530 mm |
| `CARRIER_SITE_2` | Y 434 mm |
| `CARRIER_SITE_3` | Middle site, Y 338 mm |
| `CARRIER_SITE_4` | Y 242 mm |
| `CARRIER_SITE_5` | Front site, Y 146 mm |

A channel that cannot reach that far back stays at its own back limit, with the others following
(the 5 mL channels on site 1, for example).

```python
plan = star.plan_channel_access("Plate@all")          # steps and channel for every well
height = star.labware_height_for_volume("Plate", 80)  # mm above the well bottom
star.move_axis_pierce_seal("Plate@col:1", foil_height=201.0, piercing_depth=6.0)
```

`foil_height` and `z` are absolute deck heights in mm.

## Fixed-height pipetting (firmware)

> **Warning:** these commands move the instrument with firmware commands. VENUS does not check the
> movement for collisions, does not learn what is in the tips and shows no error recovery dialog.

| STAR Tools | SDK | Instruments |
|---|---|---|
| `PIP_AspirateFromFixedHeight` | `aspirate_stay_low` | STAR, Vantage |
| `PIP_DispenseToFixedHeight` | `dispense_stay_low` | STAR, Vantage |
| `PIP_MixFromFixedHeight` | `mix` | STAR, Vantage |
| `XL_*` (5 mL channels) | `aspirate_stay_low_5ml`, `dispense_stay_low_5ml`, `mix_5ml` | STAR |
| `MPH_AspirateFromFixedHeight`, `MPH_DispenseToFixedHeight` | `aspirate_stay_low_mph96`, `dispense_stay_low_mph96` | STAR |
| `PIP_SetTipPickupVolume` / `Reset...` | `tip_pickup_set_air_volume(volume)` (0 resets) | STAR, Vantage |

The 96 head commands take the same `labware_id` and `mph_pattern` as `aspirate_mph96`. Leave
`mph_pattern` out for a 96-well plate or a 96 head trough; on a 384-well plate pass one quadrant.

The 5 mL and 96 head commands are STAR only because the library has no Vantage implementation of them.

```python
star.tip_pickup([1, 2, 3, 4, 5, 6, 7, 8], tip_pool="tips_300")
star.aspirate_stay_low("Source@col:1", 50, 1.0, "HighVolume_Water_DispenseJet_Empty",
                           end_position="above_labware")
star.dispense_stay_low("Target@col:1", 50, 1.0, "HighVolume_Water_DispenseJet_Empty",
                           end_position="pipetting_height")
star.mix("Target@col:1", volume=40, cycles=5, heights=1.0,
                      liquid_class="HighVolume_Water_DispenseJet_Empty")
```

- **Heights** are mm above the well bottom; one volume per call.
- **`end_position`:** `traverse` (default), `above_labware`, `container_top`, `pipetting_height`.
- **Staying low:** a step starts without lifting when the channels are already over its targets,
  and travels at clearance height inside one labware.
- **Pairing:** aspirate and dispense with the fixed-height commands together.
- **Before moving** the commands check tips, X reach, lids or stacked plates and held labware, and on
  a two-arm system park the other arm. They cannot detect CO-RE grips that are picked up but empty.
- **Not available:** LLD, TADM.
- **Errors** raise `FirmwareError`.

## Already covered by other commands

MPH park front/back (`mph96_park_front` / `mph96_park_back`), tip presence and channel position
(`get_status*`), partial 96 head pickup, split wells (`split_wells`), tip counters (`tip_pool_*`),
Z probing (`teaching_measure_z`).

## Not included

Plate stack count, plate check with two channels, tip rack defragmentation, 384 head equivalents.

## Differences from the library

- Volume/height uses the labware volume model, not measured Volume Lookup Tool tables.
- A volume outside the liquid class correction curve is refused.
