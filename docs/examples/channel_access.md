# Channel Access

Work out which channel reaches which position, and in how many steps. This matters when there are more positions than channels, more than 8 channels, 1 mL and 5 mL channels on one arm, or a second arm.

Runnable scripts: [`example_scripts/star/channel_access.py`](../../example_scripts/star/channel_access.py) and [`example_scripts/vantage/channel_access.py`](../../example_scripts/vantage/channel_access.py).

## Plan without moving

`plan_channel_access` plans for the 1 mL channels and `plan_channel_access_5ml` for the 5 mL channels.

```python
plan = star.plan_channel_access("plate@col:1,2")
for step in plan.steps:
    for a in step.assignments:
        print(a.channel_type, a.channel, a.position.labware, a.position.well)
```

The channel count, spacing and Y limits come from the instrument configuration, and the well coordinates from the deck layout. Nothing moves.

| Argument | Meaning |
|---|---|
| `positions` | Selector strings or positions (see [Position and Well Selection](position_and_well_selection.md)) |
| `group_by_labware` | Finish one labware before the next (default `True`) |
| `sort_by_xy` | Order by X then Y (default `True`); `False` keeps the order given |

## What makes the steps

- Channels in one step share the same X, so a plate row takes one step per column.
- Channels are ordered back to front and cannot pass each other.
- Each channel has its own back and front Y limit. The frontmost positions may be out of reach for the back channels, and the rearmost for the front channels.
- A position no channel can reach raises an error that names it.

```python
tubes = [f"tubes_1@{n}" for n in range(1, 32)]
star.plan_channel_access(tubes)
star.plan_channel_access(tubes, group_by_labware=False)
star.plan_channel_access_5ml([f"tubes_1@{n}" for n in range(3, 33)])
```

## Pipette with a plan

A step is a set of positions the channels reach at the same time, with the channel for each one. Pass both to the pipetting commands.

For a transfer, give the destinations too as `target_positions`, one for each position. A channel is then only given a source if it can also reach that source's target, so every sample keeps its channel. If channel 1 cannot reach A1 of the target plate, the next channel that can reach both takes A1 to A1.

```python
tubes = [f"tubes_1@{n}" for n in range(1, 25)]
wells = [f"plate@{row}{column}" for column in range(1, 13) for row in "ABCDEFGH"][: len(tubes)]

plan = star.plan_channel_access(tubes, target_positions=wells)
for step in plan.steps:
    channels = [a.channel for a in step.assignments]
    sources = [a.position for a in step.assignments]
    targets = [a.target for a in step.assignments]

    star.tip_pickup(channels=channels, tip_pool="tips")
    star.aspirate(sources, channels=channels, volumes=100, liquid_class=liquid)
    star.dispense(targets, channels=channels, volumes=100)
    star.tip_eject(channels=channels)
```

- **Order:** the plan may reorder the pairs. Read the source and target from each assignment. For volumes that differ per sample, look them up by source.
- **Steps:** a step is valid at both ends. If the targets do not line up (a source column into a target row), the plan splits it into more steps.
- **No channel reaches both:** the plan raises an error. Transfer those through an intermediate position, or move the labware.
- **5 mL channels:** plan with `plan_channel_access_5ml` and use `tip_pickup_5ml`, `aspirate_5ml`, `dispense_5ml` and `tip_eject_5ml`.

### With stay low

The stay-low commands choose channels themselves unless you name them, and the choice for the targets could differ from the one for the sources. Pass the planned channels:

```python
star.tip_pickup(channels=channels, tip_pool="tips")
star.aspirate_stay_low(sources, 100, 1.0, liquid, channels=channels, end_position="above_labware")
star.dispense_stay_low(targets, 100, 5.0, liquid, channels=channels)
```

## Move to the positions

`move_axis_to_positions` (1 mL) and `move_axis_to_positions_5ml` (5 mL) move the channels over positions that fit in one step, at the top or down to a deck height `z` (mm).

```python
for step in star.plan_channel_access("plate@col:1:3").steps:
    star.move_axis_to_positions([a.position for a in step.assignments])
```

With `z` the channels go down to that absolute deck height, so check that it clears the labware.

`mix` and `move_axis_pierce_seal` on their own plan their steps themselves; you do not need to call `plan_channel_access` first.
