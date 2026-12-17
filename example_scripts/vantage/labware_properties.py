"""Read and set the properties of a carrier and a plate on the deck.

A labware property is a named value stored with a labware item of the deck
layout. Carriers are where they are usually found: the labware definition can
already define some, and a script can add its own.

``get_labware_properties`` returns every property of a carrier or rack.
``add_labware_property`` sets one (replacing it if it exists) and
``add_labware_properties`` sets several. Any JSON value can be given; VENUS
stores it as a string, and ``return_parameters.decoded(name)`` turns JSON text
back into a Python value.
"""

from __future__ import annotations

from hamilton_venus import VantageClient
from hamilton_venus.catalog import LABWARE

CARRIER = "PlateCarrier1"
PLATE = "Plate1"


def show(star: VantageClient, labware_name: str) -> None:
    result = star.get_labware_properties(labware_name).return_parameters
    print(f"{labware_name}: {result.property_count} properties")
    for name, value in result.properties.items():
        print(f"  {name} = {value!r}")


with VantageClient(simulate=True) as star:
    star.add_carrier(labware_definition=LABWARE.CARRIER.PLT_CAR_L5MD, left_track=10, labware_id=CARRIER)
    star.add_plate(labware_definition=LABWARE.PLATE.COS_96_DW_1ML, carrier_id=CARRIER, site="1", plate_id=PLATE)

    print("Before:")
    show(star, CARRIER)
    show(star, PLATE)

    # One property at a time. A string is stored exactly as given.
    star.add_labware_property(CARRIER, "Owner", "Assay team")

    # Several at once, with other JSON types.
    star.add_labware_properties(
        CARRIER,
        {
            "MaxPlates": 5,
            "Cooled": False,
            "Position": {"room": "B12", "bench": 3},
        },
    )

    # Setting a property that exists replaces its value.
    star.add_labware_property(CARRIER, "MaxPlates", 4)

    star.add_labware_property(PLATE, "Contents", ["buffer", "beads"])

    print("After:")
    show(star, CARRIER)
    show(star, PLATE)

    # decoded() gives the values back as Python values.
    carrier = star.get_labware_properties(CARRIER).return_parameters
    max_plates = carrier.decoded("MaxPlates", default=0)
    cooled = carrier.decoded("Cooled", default=False)
    position = carrier.decoded("Position", default={})
    print(f"{CARRIER} takes {max_plates} plates, cooled={cooled}, bench={position.get('bench')}")
