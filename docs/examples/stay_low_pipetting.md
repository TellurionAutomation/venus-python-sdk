# Stay-Low Pipetting

Aspirate, dispense and mix at fixed heights and choose where the tips stop in Z, so the channels do not lift to the top between steps on the same wells.

> **Warning:** these commands move the instrument with firmware commands. VENUS does not check the movement for collisions, does not record what is in the tips and shows no error recovery dialog. Do not use them while CO-RE grips are picked up. Run in simulation first.

Runnable scripts: [`example_scripts/star/stay_low_pipetting.py`](../../example_scripts/star/stay_low_pipetting.py) and [`example_scripts/vantage/stay_low_pipetting.py`](../../example_scripts/vantage/stay_low_pipetting.py).

## Commands

| Command | Device | Instruments |
|---|---|---|
| `aspirate_stay_low`, `dispense_stay_low`, `mix` | 1 mL channels | STAR, Vantage |
| `aspirate_stay_low_5ml`, `dispense_stay_low_5ml`, `mix_5ml` | 5 mL channels | STAR |
| `aspirate_stay_low_mph96`, `dispense_stay_low_mph96` | 96 head | STAR |
| `tip_pickup_set_air_volume` | 1 mL channels | STAR, Vantage |

## Transfer and mix

Tips must already be on the channels.

```python
liquid = "StandardVolumeFilter_Water_DispenseSurface_Empty"

star.tip_pickup(channels=[1, 2, 3, 4, 5, 6, 7, 8], tip_pool="tips")
star.aspirate_stay_low("source@col:1", 100, 1.0, liquid, end_position="above_labware")
star.dispense_stay_low("target@col:1", 100, 5.0, liquid, end_position="pipetting_height")
star.mix("target@col:1", 100, 3, 1.0, liquid)   # 100 uL, 3 cycles, 1 mm above the bottom
star.tip_eject(channels=[1, 2, 3, 4, 5, 6, 7, 8])
```

The arguments are positions, volume, height, liquid class. `mix` also takes the number of cycles after the volume.

- **Volume:** uL. Every position in one call gets the same volume; call once for each volume.
- **Height:** mm above the well bottom. One value, or a list with one value per position.
- **Liquid class:** supplies flow rates, air volumes, swap speed, settling time, the dispense mode and the correction curve. LLD and TADM are not used. A volume outside the correction curve is refused.
- **Pairing:** what `aspirate_stay_low` picks up, put down with `dispense_stay_low`.

## Where the tips end up

`end_position` takes a `FixedHeightEndPosition` or its string.

| Value | Tips stop |
|---|---|
| `"traverse"` (default) | at the top, as VENUS steps do |
| `"above_labware"` | just above the labware |
| `"container_top"` | at the top of the well |
| `"pipetting_height"` | in the well, at the height used |

The next step starts without lifting when the channels are already over its wells. Moving to other wells of the same labware happens at clearance height; moving to other labware lifts to the top.

> **In simulation the channels always travel at the top.** VENUS reports fixed channel positions there, so the commands cannot see that the channels are already over the wells.

## Liquid following

With `liquid_following=True` the tip moves with the liquid surface. The height you pass must be the real liquid height, or the tip can leave the liquid or reach the bottom.

```python
height = star.labware_height_for_volume("source", 400)   # or detect_liquid_level(...)
star.aspirate_stay_low("source@col:2", 100, height, liquid,
                       pull_out_distance=10, liquid_following=True)
```

`pull_out_distance` is how far the tip rises out of the liquid to take in transport air.

## More wells than channels

Positions are split into as many steps as channel access needs (see [Channel Access](channel_access.md)). `group_by_labware` and `sort_by_xy` control the order. This suits `mix`:

```python
star.mix("target@all", 50, 3, 1.0, liquid)
```

For a transfer, plan the sources and targets together and pass each step's `channels`, so that the liquid leaves each channel where it belongs:

```python
plan = star.plan_channel_access("source@col:1:3", target_positions="target@col:1:3")
for step in plan.steps:
    channels = [a.channel for a in step.assignments]
    star.tip_pickup(channels=channels, tip_pool="tips")
    star.aspirate_stay_low([a.position for a in step.assignments], 100, 1.0, liquid,
                           channels=channels, end_position="above_labware")
    star.dispense_stay_low([a.target for a in step.assignments], 100, 5.0, liquid, channels=channels)
    star.tip_eject(channels=channels)
```

With `channels`, one channel is named for each position and they must all fit in one step.

## 5 mL channels (STAR)

```python
troughs = [f"trough_{n}@all" for n in range(2, 6)]
star.tip_pickup_5ml(channels=[1, 2, 3, 4], tip_pool="tips_5ml")
star.aspirate_stay_low_5ml(troughs, 2000, 3.0, liquid, end_position="above_labware")
star.dispense_stay_low_5ml(troughs, 2000, 20.0, liquid)
```

## 96 head (STAR)

```python
star.tip_pick_up_mph96(tip_pool="head_tips")
star.aspirate_stay_low_mph96("source", 100, 1.0, head_liquid, end_position="above_labware")
star.dispense_stay_low_mph96("target", 100, 5.0, head_liquid)
```

These take a labware ID and an optional `mph_pattern`, like `aspirate_mph96`:

| Labware | `mph_pattern` |
|---|---|
| 96-well plate, 96 head trough | leave out |
| 384-well plate | the 96 wells of one quadrant |

```python
quadrant = [f"{row}{column}" for column in range(1, 25, 2) for row in "ACEGIKMO"]   # quadrant at A1
star.aspirate_stay_low_mph96("plate384", 20, 1.0, head_liquid, mph_pattern=quadrant)
```

## Extra air at tip pickup

```python
star.tip_pickup_set_air_volume(50)    # uL taken in at the next tip pickups
try:
    star.tip_pickup(channels=[1, 2, 3, 4], tip_pool="tips")
finally:
    star.tip_pickup_set_air_volume(0)  # it stays set, also for VENUS steps
```

## Checks and errors

Before moving, the commands check tips on the channels (not in simulation), X reach, lids or stacked plates, and labware held by a gripper. On a two-arm system the other arm is parked first. A firmware error raises `FirmwareError`. The result lists every firmware command sent:

```python
result = star.aspirate_stay_low("source@col:1", 50, 1.0, liquid)
for step in result.steps:
    print(step.command, step.channels, step.reply)
```
