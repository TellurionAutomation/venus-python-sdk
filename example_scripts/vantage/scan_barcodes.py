"""Scan barcodes off a loaded plate and a loaded tube rack.

Builds a deck with a plate carrier (plate at site 1) and a sample tube
carrier, then loads each one through the autoload (the IDL on a Vantage).
The load tray is lowered once for both loads and raised again afterwards,
and the autoload is parked to the right after the last scan. A Vantage's
load step unloads a carrier that is already pushed in by itself, so there is
no unload guard. Only the positions that actually hold labware are scanned:
site 1 for the plate, and the first ``TUBES_TO_SCAN`` positions for the tube
rack.
"""

from __future__ import annotations

from hamilton_venus import VantageClient
from hamilton_venus.catalog import LABWARE

PLATE_CARRIER = LABWARE.CARRIER.PLT_CAR_L5MD
PLATE = LABWARE.PLATE.COS_96_DW_1ML
SAMPLE_CARRIER = LABWARE.TUBE_RACK.SMP_CAR_32_12X100

PLATE_CARRIER_TRACK = 10
SAMPLE_CARRIER_TRACK = 17
PLATE_SITE = "1"
TUBES_TO_SCAN = 8


with VantageClient(simulate=True) as vantage:
    vantage.add_carrier(labware_definition=PLATE_CARRIER, left_track=PLATE_CARRIER_TRACK, labware_id="PlateCarrier")
    vantage.add_plate(labware_definition=PLATE, carrier_id="PlateCarrier", site=PLATE_SITE, plate_id="Plate1")

    vantage.add_tube_carrier(labware_definition=SAMPLE_CARRIER, left_track=SAMPLE_CARRIER_TRACK, labware_id="TubeRack1")

    vantage.instrument_init()

    vantage.load_tray_lower()
    plate_result = vantage.autoload_load_carrier_by_id(
        "PlateCarrier",
        scan_positions=[int(PLATE_SITE)],
    )
    tube_result = vantage.autoload_load_carrier_by_id(
        "TubeRack1",
        scan_positions=list(range(1, TUBES_TO_SCAN + 1)),
    )
    vantage.autoload_park_right()
    vantage.load_tray_raise()

    print(f"Plate carrier barcode: {plate_result.return_parameters.carrier_barcode or '(no read)'}")
    for entry in plate_result.return_parameters.barcode_returns:
        print(f"  site {entry.position}: {entry.barcode or '(no read)'}")

    print(f"Tube rack carrier barcode: {tube_result.return_parameters.carrier_barcode or '(no read)'}")
    for entry in tube_result.return_parameters.barcode_returns:
        print(f"  tube {entry.position}: {entry.barcode or '(no read)'}")

print("Done")
