"""Load a DWP carrier on track 10, then load it again.

Builds a deck with a plate carrier on track 10 holding a deep-well plate
(DWP), then loads the carrier through the autoload (the IDL on a Vantage) by
carrier id, twice.

A Vantage cannot safely unload a carrier: it has no locking mechanism that
keeps carriers on the load tray. Its load step unloads a carrier that is
already pushed in by itself, so reloading is just calling the load again --
there is no unload call and no sensor check first. The load tray is lowered
once for the loading and raised afterwards, and the autoload is parked to the
right at the end.
"""

from __future__ import annotations

from hamilton_venus import VantageClient
from hamilton_venus.catalog import LABWARE

DWP_CARRIER = LABWARE.CARRIER.PLT_CAR_L5_DWP
DWP_PLATE = LABWARE.PLATE.COS_96_DW_1ML

CARRIER_TRACK = 10
CARRIER_ID = "DwpCarrier"
PLATE_SITE = "1"


def load_by_id(vantage: VantageClient, carrier_id: str) -> None:
    """Load *carrier_id*; if it is already pushed in, the load unloads it first."""
    result = vantage.autoload_load_carrier_by_id(carrier_id)
    print(f"Loaded {carrier_id!r} (barcode: {result.return_parameters.carrier_barcode or '(no read)'})")


with VantageClient(simulate=False) as vantage:
    vantage.add_carrier(labware_definition=DWP_CARRIER, left_track=CARRIER_TRACK, labware_id=CARRIER_ID)
    vantage.add_plate(labware_definition=DWP_PLATE, carrier_id=CARRIER_ID, site=PLATE_SITE, plate_id="DwpPlate1")

    vantage.instrument_init()

    vantage.load_tray_lower()

    # Load
    load_by_id(vantage, CARRIER_ID)

    # Load again: the carrier is already in, so the load unloads it and loads it again.
    load_by_id(vantage, CARRIER_ID)

    vantage.autoload_park_right()
    vantage.load_tray_raise()

print("Done")
