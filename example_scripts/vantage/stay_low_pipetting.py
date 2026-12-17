"""Stay-low pipetting: aspirate, dispense and mix at fixed heights.

The ``*_stay_low`` and ``mix`` commands let you choose where the tips end up in Z after a step, so
the channels do not travel back to the top between steps on the same wells.

WARNING: these commands move the instrument with firmware commands. VENUS does not check the
movement for collisions and does not record what is in the tips. Run in simulation first.
See ``docs/examples/stay_low_pipetting.md``.

Deck:
* Track 1:  TIP_CAR_480BC, 300 uL filter tips in site 1
* Track 7:  PLT_CAR_L5AC, deep well plates "source" (site 2) and "target" (site 3)

The 5 mL and 96 head stay-low commands are STAR only.
"""

from hamilton_venus import VantageClient, VenusError
from hamilton_venus.models import FixedHeightEndPosition

SIMULATE = True
VOLUME_UL = 100.0
CHANNELS = [1, 2, 3, 4, 5, 6, 7, 8]

try:
    with VantageClient(simulate=SIMULATE) as vantage:
        with vantage.section("Deck layout"):
            vantage.add_carrier(labware_definition="TIP_CAR_480BC", left_track=1, labware_id="tip_car")
            vantage.add_carrier(labware_definition="PLT_CAR_L5AC", left_track=7, labware_id="plate_car")
            vantage.add_tip_rack(labware_definition="Tip_Rack_300uL_Filter", carrier_id="tip_car", site="1",
                                 tip_pool="tips", labware_id="tips_rack")
            for site, name in (("2", "source"), ("3", "target")):
                vantage.add_plate(labware_definition="Cos_96_DW_1mL", carrier_id="plate_car", site=site, plate_id=name)

        with vantage.section("Tip counters"):
            pools = ["tips"]
            if vantage.simulate:
                for pool in pools:
                    vantage.tip_pool_reset_tip_counter(tip_pool=pool)
            elif vantage.tip_pool_show_tip_counters(tip_pools=pools).return_parameters.cancel_selected:
                raise SystemExit("Tip counter dialog cancelled.")

        liquid_class = vantage.find_liquid_classes("Water", dispense_mode="surface_empty", volume=VOLUME_UL,
                                                tip_pool="tips").candidates[0].name
        print(f"1 mL channel liquid class: {liquid_class}")

        # Simplest form: a height above the well bottom, then end where the next step needs you.
        with vantage.section("Transfer and stay low", volume_ul=VOLUME_UL):
            vantage.tip_pickup(channels=CHANNELS, tip_pool="tips")
            vantage.aspirate_stay_low("source@col:1", VOLUME_UL, 1.0, liquid_class,
                                   end_position=FixedHeightEndPosition.ABOVE_LABWARE)
            vantage.dispense_stay_low("target@col:1", VOLUME_UL, 5.0, liquid_class,
                                   end_position=FixedHeightEndPosition.PIPETTING_HEIGHT)
            # The channels are still in the wells, so mixing starts without lifting.
            vantage.mix("target@col:1", VOLUME_UL, 3, 1.0, liquid_class,
                     end_position=FixedHeightEndPosition.TRAVERSE)
            vantage.tip_eject(channels=CHANNELS)

        # Liquid following: the height given must be the real liquid height.
        with vantage.section("Follow the liquid"):
            height = vantage.labware_height_for_volume("source", 400.0)
            print(f"  400 uL in a source well is {height:.1f} mm high")
            vantage.tip_pickup(channels=CHANNELS, tip_pool="tips")
            vantage.aspirate_stay_low("source@col:2", VOLUME_UL, height, liquid_class,
                                   end_position="pipetting_height", pull_out_distance=10.0, liquid_following=True)
            vantage.dispense_stay_low("source@col:2", VOLUME_UL, height, liquid_class, liquid_following=True)
            vantage.tip_eject(channels=CHANNELS)

        # One height per well. The volume is the same for every well in a call.
        with vantage.section("Different height in each well"):
            heights = [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5]
            vantage.tip_pickup(channels=CHANNELS, tip_pool="tips")
            vantage.aspirate_stay_low("source@col:3", VOLUME_UL, 1.0, liquid_class, end_position="above_labware")
            vantage.dispense_stay_low("target@col:3", VOLUME_UL, heights, liquid_class)
            vantage.tip_eject(channels=CHANNELS)

        # Extra air taken in at tip pickup. Always set it back to 0.
        with vantage.section("Tip pickup air volume"):
            vantage.tip_pickup_set_air_volume(50.0)
            try:
                vantage.tip_pickup(channels=CHANNELS, tip_pool="tips")
            finally:
                vantage.tip_pickup_set_air_volume(0)
            vantage.tip_eject(channels=CHANNELS)
except VenusError as e:
    print(f"SDK error: {type(e).__name__}: {e}")
    raise SystemExit(1) from e

print("Done")
