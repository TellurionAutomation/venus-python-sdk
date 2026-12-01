"""Teach a plate's true position with the teaching needle and save it as a taught location.

The teaching needle feels the plate with the channel's Z-stall sensor. ``teach_well``
finds the four walls of one well and its bottom, and compares them with the labware
definition. With ``register=True`` the corrected plate position is saved to
``TaughtLocations.json``, and VENUS applies it the next time the plate is placed on
that carrier site.

Deck layout:
  - Tracks 10-15: PLT_CAR_L5_MTP, Nunc 96 flat-bottom plate in site 1
  - The teaching needles come from the instrument's built-in teaching needle block.

Teach a well near the middle of the plate (D6), so a small rotation of the plate averages out.
"""

from __future__ import annotations

from hamilton_venus import VantageClient, TeachingError
from hamilton_venus.catalog import LABWARE

SIMULATE = False  # teach_well needs the instrument: its searches rely on Z-stall feedback the simulator lacks

CARRIER_ID = "PlateCarrier"
SITE = 1
PLATE_ID = "NuncPlate"
WELL = "D6"

with VantageClient(simulate=SIMULATE) as vantage:
    vantage.add_carrier(labware_definition=LABWARE.CARRIER.PLT_CAR_L5_MTP, left_track=10, labware_id=CARRIER_ID)
    vantage.add_plate(labware_definition=LABWARE.PLATE.NUN_96_FL, carrier_id=CARRIER_ID, site=str(SITE), plate_id=PLATE_ID)

    dimensions = vantage.teaching_get_labware_dimensions(PLATE_ID, WELL).return_parameters
    print(f"Teaching channel: {vantage.teaching_get_channel().return_parameters.channel}")
    print(f"Definition: {WELL} center {dimensions.well.center}, bottom {dimensions.well.bottom_z} mm")

    vantage.teaching_pickup_needle()
    try:
        result = vantage.teach_well(PLATE_ID, WELL, register=True, carrier=CARRIER_ID, site=SITE)
    except TeachingError as error:
        print(f"Teach failed: {error}")
    else:
        for wall in result.walls:
            print(f"  wall {wall.wall}: {wall.coordinate:.1f} mm (wall top at Z {wall.entrance_z:.1f})")
        print(f"Taught center X {result.center.x:.1f}, Y {result.center.y:.1f}, bottom Z {result.bottom_z:.1f}")
        print(
            f"Offset from the definition: X {result.offset.x:+.1f}, Y {result.offset.y:+.1f}, Z {result.offset.z:+.1f}"
        )
        if result.taught_position is not None:
            position = result.taught_position
            print(f"Saved taught position for {position.labware} at {position.carrier}/{position.site}")
    finally:
        vantage.teaching_eject_needle()
