"""Pierce a foil seal, then transfer through the holes with thinner tips.

One column at a time: pierce it with 300 uL tips, discard them, then transfer with 50 uL tips. Each
tip only ever enters one well, so nothing is carried between wells.

``move_axis_pierce_seal`` uses normal channel moves, so VENUS safety checks apply.
See ``docs/examples/pierce_seal.md``.

Deck:
* Track 1: TIP_CAR_480BC, 300 uL filter tips in site 1 (piercing), 50 uL filter tips in site 2 (transfer)
* Track 7: PLT_CAR_L5AC, sealed deep well plate "sealed" in site 2, open plate "target" in site 3
"""

from hamilton_venus import VantageClient, VenusError
from hamilton_venus.models import AspirateSettings, DispenseSettings

SIMULATE = True
CHANNELS = [1, 2, 3, 4, 5, 6, 7, 8]
COLUMNS = [1, 2]
PIERCING_DEPTH_MM = 6.0  # how far below the foil the piercing tip goes
VOLUME_UL = 20.0
ASPIRATE_HEIGHT_MM = 1.0

try:
    with VantageClient(simulate=SIMULATE) as vantage:
        with vantage.section("Deck layout"):
            vantage.add_carrier(labware_definition="TIP_CAR_480BC", left_track=1, labware_id="tip_car")
            vantage.add_carrier(labware_definition="PLT_CAR_L5AC", left_track=7, labware_id="plate_car")
            for definition, site, pool in (
                ("Tip_Rack_300uL_Filter", "1", "pierce_tips"),
                ("Tip_Rack_50ul_Filter", "2", "transfer_tips"),
            ):
                vantage.add_tip_rack(labware_definition=definition, carrier_id="tip_car", site=site,
                                     tip_pool=pool, labware_id=f"{pool}_rack")
            for site, name in (("2", "sealed"), ("3", "target")):
                vantage.add_plate(labware_definition="Cos_96_DW_1mL", carrier_id="plate_car", site=site, plate_id=name)

        with vantage.section("Tip counters"):
            pools = ["pierce_tips", "transfer_tips"]
            if vantage.simulate:
                for pool in pools:
                    vantage.tip_pool_reset_tip_counter(tip_pool=pool)
            elif vantage.tip_pool_show_tip_counters(tip_pools=pools).return_parameters.cancel_selected:
                raise SystemExit("Tip counter dialog cancelled.")

        # Heights of the sealed plate on the deck. seal_z is the foil height.
        plate = vantage.labware_heights("sealed")
        print(f"Bottom {plate.bottom_z:.1f}, seal {plate.seal_z:.1f}, depth {plate.well_depth:.1f} mm")

        liquid_class = vantage.find_liquid_classes("Water", dispense_mode="surface_empty", volume=VOLUME_UL,
                                               tip_pool="transfer_tips").candidates[0].name

        for column in COLUMNS:
            with vantage.section("Column", column=column, volume_ul=VOLUME_UL):
                vantage.tip_pickup(channels=CHANNELS, tip_pool="pierce_tips")
                vantage.move_axis_pierce_seal(f"sealed@col:{column}", plate.seal_z, PIERCING_DEPTH_MM)
                vantage.tip_eject(channels=CHANNELS)

                vantage.tip_pickup(channels=CHANNELS, tip_pool="transfer_tips")
                vantage.aspirate(f"sealed@col:{column}", volumes=VOLUME_UL, liquid_class=liquid_class,
                                 settings=AspirateSettings(fixed_height=ASPIRATE_HEIGHT_MM))
                vantage.dispense(f"target@col:{column}", volumes=VOLUME_UL,
                                 settings=DispenseSettings(fixed_height=5.0))
                vantage.tip_eject(channels=CHANNELS)
except VenusError as e:
    print(f"SDK error: {type(e).__name__}: {e}")
    raise SystemExit(1) from e

print("Done")
