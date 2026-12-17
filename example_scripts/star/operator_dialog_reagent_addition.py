"""Add a reagent to a deep-well plate, with the run settings entered in an operator dialog.

The dialog was built in Hamilton Dialog Designer (tools\\Hamilton Dialog Designer) and exported as
hamilton_venus.dialogs.Reagent_Addition_Setup. show() blocks until the operator presses Start or
Cancel, then returns a dict of what was entered. The Cancel button sets cancel_button in that dict;
Esc or closing the window returns None.

Returned keys (see the docstring of the exported module):
    run_name        str    free text
    volume_ul       int    volume per well
    plate_type      str    name of a LABWARE.PLATE entry (a dropdown)
    worksheet_path  str    optional file picked with the path input ("" if empty)
    fresh_tips      bool   new tip for each column
    mix_after       bool   mix after dispensing
    num_columns     int    columns of the plate to fill
    cancel_button / start_button  bool   which button was clicked

The two "dialog variables" let a script pre-fill the dialog: suggested_run sets the default text
of the run name, plate_types replaces the dropdown options (the first one is selected).

Run it simulated: python example_scripts/star/operator_dialog_reagent_addition.py
"""

from hamilton_venus import StarClient, VenusError, VenusTimeoutError
from hamilton_venus.catalog import LABWARE, LIQUID_CLASSES
from hamilton_venus.dialogs import Reagent_Addition_Setup
from hamilton_venus.models import AspirateSettings, DispenseSettings, WellOrder, normalize_positions
from hamilton_venus.models.enums import CapacitiveLLD, DispenseMode

TIP_CARRIER = LABWARE.CARRIER.TIP_CAR_480BC
PLATE_CARRIER = LABWARE.CARRIER.PLT_CAR_L5_DWP
REAGENT_CARRIER = LABWARE.CARRIER.RGT_CAR_5R60
TIP_RACK = LABWARE.TIP_RACK.TIP_RACK_300UL
RESERVOIR = LABWARE.RESERVOIR.RGT_CONT_60ML
TIP_POOL = "300uLTips"
LIQUID_CLASS = LIQUID_CLASSES.STAR.SYSTEM.CHANNELS_1000UL.TIP_300UL.WATER.SURFACE_EMPTY.STANDARDVOLUME_WATER_DISPENSESURFACE_EMPTY

MAX_VOLUME_UL = 300       # the 300 uL tip
ROWS, COLUMNS = 8, 12

# --- Ask the operator ------------------------------------------------------------------

values = Reagent_Addition_Setup.show(
    suggested_run="Reagent-2026-11-13",
    plate_types=["COS_96_DW_1ML", "COS_96_DW_2ML", "COS_96_DW_500UL"],
)
if values is None or values["cancel_button"]:
    raise SystemExit("Operator cancelled the setup.")

# Values come back as typed in the dialog, so check them before touching the instrument.
volume = float(values["volume_ul"])
num_columns = int(values["num_columns"])
if not 0 < volume <= MAX_VOLUME_UL:
    raise SystemExit(f"Volume must be 1-{MAX_VOLUME_UL} uL, got {volume:g}.")
if not 1 <= num_columns <= COLUMNS:
    raise SystemExit(f"Columns must be 1-{COLUMNS}, got {num_columns}.")
plate_definition = getattr(LABWARE.PLATE, values["plate_type"])

print(f"Run '{values['run_name']}': {volume:g} uL into {num_columns} column(s) of {values['plate_type']}")
if values["worksheet_path"]:
    print(f"Worksheet: {values['worksheet_path']}")

# --- Run -------------------------------------------------------------------------------

aspirate_settings = AspirateSettings(
    capacitive_lld=CapacitiveLLD.MAX,
    submerge_depth=2.0,
    liquid_following=True,
)
dispense_settings = DispenseSettings(
    dispense_mode=DispenseMode.FROM_LIQUID_CLASS,
    fixed_height=2.0,
    liquid_following=False,
    **({"mix_cycles": 3, "mix_volume": min(volume, 200.0)} if values["mix_after"] else {}),
)

try:
    with StarClient(simulate=True) as star:
        tip_carrier = star.add_carrier(labware_definition=TIP_CARRIER, left_track=1).return_parameters["labwareName"]
        reagent_carrier = star.add_carrier(labware_definition=REAGENT_CARRIER, left_track=7).return_parameters["labwareName"]
        plate_carrier = star.add_carrier(labware_definition=PLATE_CARRIER, left_track=12).return_parameters["labwareName"]

        for site in range(1, 6):
            star.add_tip_rack(labware_definition=TIP_RACK, carrier_id=tip_carrier, site=str(site), tip_pool=TIP_POOL)
        reagent = star.add_reservoir(
            labware_definition=RESERVOIR, carrier_id=reagent_carrier, site="5", labware_id="REAGENT",
        ).return_parameters["labwareName"]
        plate = star.add_plate(
            labware_definition=plate_definition, carrier_id=plate_carrier, site="1",
        ).return_parameters["labwareName"]

        # Simulation: reset the tip counters so the first pickup finds tips. On a real
        # instrument ask the operator instead (see the hamilton-tip-counter-setup skill).
        star.tip_pool_reset_tip_counter(TIP_POOL)

        columns = ",".join(str(c) for c in range(1, num_columns + 1))
        targets = normalize_positions(
            f"{plate}@col:{columns}", well_order=WellOrder.COL_ASC, total_wells=ROWS * num_columns,
        )
        star.add_reagent(
            reagent_source=reagent,
            dest_plate=targets,
            volume=volume,
            tip_pool=TIP_POOL,
            liquid_class=LIQUID_CLASS,
            multi_dispense=False,
            aspirate_settings=aspirate_settings,
            dispense_settings=dispense_settings,
            optimized_tip_pickup=True,
            reuse_tips=not values["fresh_tips"],
        )
        print("Reagent addition complete.")
except (VenusError, VenusTimeoutError) as exc:
    raise SystemExit(f"Instrument error: {exc}")
