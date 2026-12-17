# Travel Lanes

Line the channels up in Y while the arm travels in X, so they pass clear of tall items on the deck. These commands use normal channel moves, so VENUS safety checks apply.

Runnable scripts: [`example_scripts/star/travel_lanes.py`](../../example_scripts/star/travel_lanes.py) and [`example_scripts/vantage/travel_lanes.py`](../../example_scripts/vantage/travel_lanes.py).

## Commands

| Command | What it does |
|---|---|
| `move_axis_to_travel_lanes(site=)` | Raise the 1 mL channels and line them up |
| `move_axis_in_travel_lanes(positions, x_offset=, site=)` | Line up, move in X to the labware, then spread over the positions |
| `move_axis_to_back(channels)` | Raise all channels and move the listed ones to their back limit |

Each has a 5 mL form: `move_axis_to_travel_lanes_5ml`, `move_axis_in_travel_lanes_5ml`, and `move_axis_to_back_5ml`.
5 mL channels are 18 mm apart, so on a 96-well plate they reach every second row at once:
`move_axis_in_travel_lanes_5ml("plate@A1,C1,E1,G1")`.

## Lane sites

`TravelLaneSite` says where in Y the channels line up.

| Constant | Where |
|---|---|
| `MIDDLE_GAP` (default) | Back half of the channels at the back, front half at the front, leaving the middle free |
| `CARRIER_SITE_1` | Rearmost plate carrier site (Y 530 mm) |
| `CARRIER_SITE_2` | Y 434 mm |
| `CARRIER_SITE_3` | Middle site (Y 338 mm) |
| `CARRIER_SITE_4` | Y 242 mm |
| `CARRIER_SITE_5` | Front site (Y 146 mm) |

For a carrier site the channels line up behind one another starting at that Y. A channel that cannot reach that far back stays at its own back limit, with the others following.

Choose a site that stays clear for the whole X distance: a row of plate carriers with nothing tall at that site, or `MIDDLE_GAP` when the tall items are in the middle.

## Examples

```python
from hamilton_venus.models import TravelLaneSite

star.move_axis_to_travel_lanes()                                    # middle gap
star.move_axis_to_travel_lanes(site=TravelLaneSite.CARRIER_SITE_3)

# Travel in the lanes to right_plate, then spread over column 1.
star.move_axis_in_travel_lanes("right_plate@col:1", site=TravelLaneSite.CARRIER_SITE_1)

# After dispensing from one source, keep channels 1 and 2 out of the way.
star.move_axis_to_back([1, 2])
```

`move_axis_in_travel_lanes` ends at the top, over the positions, which must be reachable in one step (see [Channel Access](channel_access.md)). The arm travels to the X of the first well of the labware plus `x_offset`, and then moves to the positions.

The lanes only control the channels on the arm that moves. They do not move a second arm or a head out of the way.
