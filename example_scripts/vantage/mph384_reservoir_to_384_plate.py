"""Stamp a reagent from a 384-channel trough into every well of a 384-well plate with the MPH384 head.

One tip pickup, one aspirate and one dispense move the whole plate: the head holds 384 tips, the
trough has 384 channels, and each tip dispenses into its own well.

Deck (Vantage):
* Tracks 10-15:  TIP_CAR_NTR384, one stack of 384-tip 50 uL nested tip racks for the 384 head in
                 site 1 (tip pool "Tips384")
* Tracks 16-21:  PLT_CAR_L5_DWP, Nunc 300 mL 384-channel trough "Buffer" in site 1,
                 Costar 384 square-well plate "DestPlate" in site 2

The MPH384 needs its own 50 uL conductive tips, in 384-head nested racks (NTR) on the 384 NTR carrier:
the standard 50 uL NTR (TIP_NESTED_50UL on TIP_CAR_NTR) holds tips the 384 head cannot use, and
find_liquid_classes refuses them. Its trough must be an SBS 384-channel one on a plate carrier. The
head always uses all 384 tips: there is no partial pickup or well selection.

Needs an instrument whose configuration reports an MPH384 head; without one the mph384 commands are
refused. Runs headless (no dialogs), so the MCP spoke's run_script can start it. run_script forces
its own simulate setting into VantageClient, whatever SIMULATE says here.
"""

from hamilton_venus import VantageClient
from hamilton_venus.catalog import LABWARE
from hamilton_venus.models import MPH384AspirateSettings, MPH384DispenseSettings
from hamilton_venus.models.enums import CapacitiveLLD, DispenseMode, EjectMode

SIMULATE = True
# Labware names for the 384 head's tips, as files in the SDK labware folder. Use "Tip_Nested_50uL_Filter_384Head" for the filter tips.
NTR_CARRIER = "TIP_CAR_NTR384"
TIP_RACK_384 = "Tip_Nested_50ul_384Head"
VOLUME_UL = 20.0  # per well; 384 x 20 uL = 7.7 mL from the trough
LIQUID = "Water"  # an aqueous buffer: change it for a viscous, foaming or volatile liquid
TIP_POOL = "Tips384"
NTR_STACK = 4  # racks nested in the stack on site 1 (1 for a single rack); each rack is 384 tips
DISPENSE_HEIGHT_MM = 3.0  # fixed height above the well bottom for the jet dispense

# The trough level is not known exactly: find it with cLLD and follow the liquid down while aspirating.
aspirate_settings = MPH384AspirateSettings(
    capacitive_lld=CapacitiveLLD.MAX,
    submerge_depth=2.0,
    liquid_following=True,
)
# Jet into empty wells from just above the bottom, as the liquid class defines it.
dispense_settings = MPH384DispenseSettings(
    dispense_mode=DispenseMode.FROM_LIQUID_CLASS,
    fixed_height=DISPENSE_HEIGHT_MM,
    liquid_following=False,
)

with VantageClient(simulate=SIMULATE) as vantage:
    # 1. Deck: carriers first, then the labware on them.
    vantage.add_carrier(labware_definition=NTR_CARRIER, left_track=10, labware_id="TipCarrier")
    vantage.add_carrier(labware_definition=LABWARE.CARRIER.PLT_CAR_L5_DWP, left_track=16, labware_id="PlateCarrier")
    vantage.add_ntr(
        labware_definition=TIP_RACK_384,
        carrier_id="TipCarrier",
        site="1",
        stack=NTR_STACK,
        tip_pool=TIP_POOL,
    )
    vantage.add_reservoir(
        labware_definition=LABWARE.RESERVOIR.NUN_300ML_384C_RGT,
        carrier_id="PlateCarrier",
        site="1",
        labware_id="Buffer",
    )
    vantage.add_plate(
        labware_definition=LABWARE.PLATE.COS_384_SQ,
        carrier_id="PlateCarrier",
        site="2",
        plate_id="DestPlate",
    )

    # 2. Tip counters: reset in simulation; on the instrument let the operator mark the tips present.
    if vantage.simulate:
        vantage.tip_pool_reset_tip_counter(tip_pool=TIP_POOL)
    else:
        vantage.tip_pool_show_tip_counters(tip_pools=[TIP_POOL])

    # 3. Liquid class for the 384 head, this tip and volume (best candidate first). The device is named
    #    because the default would pick the 1 mL channels.
    found = vantage.find_liquid_classes(
        LIQUID, dispense_mode="jet_empty", volume=VOLUME_UL, tip_pool=TIP_POOL, device="MPH384"
    )
    liquid_class = found.candidates[0].name
    print(f"Liquid class: {liquid_class} ({found.candidates[0].liquid_match} match)")

    # 4. Stamp the whole plate, then eject the tips.
    vantage.tip_pick_up_mph384(tip_pool=TIP_POOL)
    vantage.aspirate_mph384(
        labware_id="Buffer",
        volume=VOLUME_UL,
        liquid_class=liquid_class,
        settings=aspirate_settings,
    )
    vantage.dispense_mph384(labware_id="DestPlate", volume=VOLUME_UL, settings=dispense_settings)
    vantage.tip_eject_mph384(eject_mode=EjectMode.WASTE)
    print(f"Stamped {VOLUME_UL} uL into all 384 wells of DestPlate")

print("Done")
