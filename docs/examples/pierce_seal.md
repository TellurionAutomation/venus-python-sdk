# Piercing a Foil Seal

`move_axis_pierce_seal` (1 mL channels) and `move_axis_pierce_seal_5ml` (5 mL channels) push the tips on the channels through a foil over the wells you name. They use normal channel moves, so VENUS safety checks apply.

Runnable scripts: [`example_scripts/star/pierce_seal.py`](../../example_scripts/star/pierce_seal.py) and [`example_scripts/vantage/pierce_seal.py`](../../example_scripts/vantage/pierce_seal.py).

## Get the labware heights

`labware_heights` reads the labware on the deck and its definition:

```python
plate = star.labware_heights("sealed")
print(plate.bottom_z, plate.seal_z, plate.well_depth)
```

| Value | Meaning |
|---|---|
| `bottom_z` | Deck Z of the well bottom (mm) |
| `seal_z` | Deck Z of the top of the wells, where the foil lies (mm) |
| `clearance_z` | Deck Z at which a tip can pass over the wells (mm) |
| `well_depth` | Depth of a well (mm) |
| `well_capacity_ul` | Volume of a full well, from the volume model |
| `opening_x`, `opening_y` | Well opening (mm); the diameter for a round well |

`foil_height` is an absolute deck height, so pass `seal_z`. Check it against the real plate, and add the thickness of anything between the plate and the foil, such as a mat.

## Pierce, then transfer

Pierce with one set of tips, discard them, and pipette through the holes with thinner tips. Work one column at a time, so that each tip only ever enters one well:

```python
channels = [1, 2, 3, 4, 5, 6, 7, 8]
for column in (1, 2):
    star.tip_pickup(channels=channels, tip_pool="pierce_tips")       # 300 uL tips
    star.move_axis_pierce_seal(f"sealed@col:{column}", plate.seal_z, piercing_depth=6.0)
    star.tip_eject(channels=channels)

    star.tip_pickup(channels=channels, tip_pool="transfer_tips")     # 50 uL tips
    star.aspirate(f"sealed@col:{column}", volumes=20, liquid_class=liquid)
    star.dispense(f"target@col:{column}", volumes=20)
    star.tip_eject(channels=channels)
```

> **Cross-contamination:** one `move_axis_pierce_seal` call over more wells than there are channels takes the same tips from well to well. Pierce one set of wells for each tip pickup.

| Argument | Meaning |
|---|---|
| `positions` | Wells to pierce; split into as many steps as channel access needs |
| `foil_height` | Deck Z of the foil (mm) |
| `piercing_depth` | How far below the foil to go (mm). Never below the well bottom |
| `offset_above` | Height above the foil where the approach stops (mm, at most 5, default 2) |

For each step the channels move over the wells, go down to `offset_above` over the foil, pierce, and lift to 5 mm above the foil. The channels return to the top at the end, also if a move fails, and between steps when the positions span more than one labware.

## 5 mL channels

`move_axis_pierce_seal_5ml` takes the same arguments. 5 mL channels are 18 mm apart, so on a 96-well
plate one step reaches every second row.

```python
star.tip_pickup_5ml(channels=[1, 2, 3, 4], tip_pool="tips_5ml")
star.move_axis_pierce_seal_5ml("sealed@A1,C1,E1,G1", plate.seal_z, piercing_depth=8.0)
```

## Choose the depth

- Go deep enough for the tip to open the foil, about 5 mm or more with a 300 uL tip.
- Pipette through the hole with a thinner tip than the one that pierced it, such as 50 uL after 300 uL, so that the tip passes freely and air can get out of the well.
- Check that the thinner tip reaches the aspiration height: `check_tip_reach("sealed", tip_pool="transfer_tips", height_from_bottom=1.0)`.
- A tip pushes harder than a needle. Try one column first, and use a tip and foil that are made for piercing.
