"""Stay-low pipetting: aspirate, dispense and mix at fixed heights.

The ``*_stay_low`` and ``mix`` commands let you choose where the tips end up in Z after a step, so
the channels do not travel back to the top between steps on the same wells.

WARNING: these commands move the instrument with firmware commands. VENUS does not check the
movement for collisions and does not record what is in the tips. Run in simulation first.
See ``docs/examples/stay_low_pipetting.md``.

Deck:
* Track 1:  TIP_CAR_480BC, 300 uL filter tips in sites 1 ("tips") and 2 ("head_tips"), 5 mL tips in site 3
* Track 7:  PLT_CAR_L5AC, deep well plates "source" (site 2) and "target" (site 3)
* Track 13: RGT_CAR_5R60, 60 mL troughs "trough_2" to "trough_5"

The 5 mL and 96 head parts run only when the instrument has them.
"""

from hamilton_venus import StarClient, VenusError
from hamilton_venus.models import FixedHeightEndPosition

SIMULATE = True
VOLUME_UL = 100.0
FIVE_ML_UL = 2000.0
CHANNELS = [1, 2, 3, 4, 5, 6, 7, 8]

try:
    with StarClient(simulate=SIMULATE) as star:
        config = star.instrument_get_configuration().return_parameters
        arms = [arm for arm in (config.left_arm, config.right_arm) if arm is not None]
        has_5ml = any(arm.channels_5_ml for arm in arms)
        has_mph96 = any(arm.mph96 for arm in arms)

        with star.section("Deck layout"):
            star.add_carrier(labware_definition="TIP_CAR_480BC", left_track=1, labware_id="tip_car")
            star.add_carrier(labware_definition="PLT_CAR_L5AC", left_track=7, labware_id="plate_car")
            star.add_carrier(labware_definition="RGT_CAR_5R60", left_track=13, labware_id="reagent_car")
            for site, pool in (("1", "tips"), ("2", "head_tips")):
                star.add_tip_rack(labware_definition="Tip_Rack_300uL_Filter", carrier_id="tip_car", site=site,
                                  tip_pool=pool, labware_id=f"{pool}_rack")
            star.add_tip_rack(labware_definition="Tip_Rack_5mL", carrier_id="tip_car", site="3",
                              tip_pool="tips_5ml", labware_id="tips_5ml_rack")
            for site, name in (("2", "source"), ("3", "target")):
                star.add_plate(labware_definition="Cos_96_DW_1mL", carrier_id="plate_car", site=site, plate_id=name)
            for n in range(2, 6):
                star.add_reservoir(labware_definition="RGT_CONT_60ml", carrier_id="reagent_car",
                                   site=str(n), labware_id=f"trough_{n}")

        with star.section("Tip counters"):
            pools = ["tips", "head_tips", "tips_5ml"]
            if star.simulate:
                for pool in pools:
                    star.tip_pool_reset_tip_counter(tip_pool=pool)
            elif star.tip_pool_show_tip_counters(tip_pools=pools).return_parameters.cancel_selected:
                raise SystemExit("Tip counter dialog cancelled.")

        liquid_class = star.find_liquid_classes("Water", dispense_mode="surface_empty", volume=VOLUME_UL,
                                                tip_pool="tips").candidates[0].name
        print(f"1 mL channel liquid class: {liquid_class}")

        # Simplest form: a height above the well bottom, then end where the next step needs you.
        with star.section("Transfer and stay low", volume_ul=VOLUME_UL):
            star.tip_pickup(channels=CHANNELS, tip_pool="tips")
            star.aspirate_stay_low("source@col:1", VOLUME_UL, 1.0, liquid_class,
                                   end_position=FixedHeightEndPosition.ABOVE_LABWARE)
            star.dispense_stay_low("target@col:1", VOLUME_UL, 5.0, liquid_class,
                                   end_position=FixedHeightEndPosition.PIPETTING_HEIGHT)
            # The channels are still in the wells, so mixing starts without lifting.
            star.mix("target@col:1", VOLUME_UL, 3, 1.0, liquid_class,
                     end_position=FixedHeightEndPosition.TRAVERSE)
            star.tip_eject(channels=CHANNELS)

        # Liquid following: the height given must be the real liquid height.
        with star.section("Follow the liquid"):
            height = star.labware_height_for_volume("source", 400.0)
            print(f"  400 uL in a source well is {height:.1f} mm high")
            star.tip_pickup(channels=CHANNELS, tip_pool="tips")
            star.aspirate_stay_low("source@col:2", VOLUME_UL, height, liquid_class,
                                   end_position="pipetting_height", pull_out_distance=10.0, liquid_following=True)
            star.dispense_stay_low("source@col:2", VOLUME_UL, height, liquid_class, liquid_following=True)
            star.tip_eject(channels=CHANNELS)

        # One height per well. The volume is the same for every well in a call.
        with star.section("Different height in each well"):
            heights = [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5]
            star.tip_pickup(channels=CHANNELS, tip_pool="tips")
            star.aspirate_stay_low("source@col:3", VOLUME_UL, 1.0, liquid_class, end_position="above_labware")
            star.dispense_stay_low("target@col:3", VOLUME_UL, heights, liquid_class)
            star.tip_eject(channels=CHANNELS)

        # Extra air taken in at tip pickup. Always set it back to 0.
        with star.section("Tip pickup air volume"):
            star.tip_pickup_set_air_volume(50.0)
            try:
                star.tip_pickup(channels=CHANNELS, tip_pool="tips")
            finally:
                star.tip_pickup_set_air_volume(0)
            star.tip_eject(channels=CHANNELS)

        if has_5ml:
            with star.section("5 mL channels", volume_ul=FIVE_ML_UL):
                five_ml_class = star.find_liquid_classes("Water", dispense_mode="surface_empty", volume=FIVE_ML_UL,
                                                         tip_pool="tips_5ml").candidates[0].name
                troughs = [f"trough_{n}@all" for n in range(2, 6)]
                star.tip_pickup_5ml(channels=[1, 2, 3, 4], tip_pool="tips_5ml")
                star.aspirate_stay_low_5ml(troughs, FIVE_ML_UL, 3.0, five_ml_class, end_position="above_labware")
                star.dispense_stay_low_5ml(troughs, FIVE_ML_UL, 20.0, five_ml_class)
                star.tip_eject_5ml(channels=[1, 2, 3, 4])

        if has_mph96:
            with star.section("96 head"):
                head_class = star.find_liquid_classes("Water", dispense_mode="surface_empty", volume=VOLUME_UL,
                                                      tip_pool="head_tips", device="mph96").candidates[0].name
                star.tip_pick_up_mph96(tip_pool="head_tips")
                # A 96 well plate needs no mph_pattern. On a 384 well plate pass one quadrant.
                star.aspirate_stay_low_mph96("source", VOLUME_UL, 1.0, head_class, end_position="above_labware")
                star.dispense_stay_low_mph96("target", VOLUME_UL, 5.0, head_class)
                star.tip_eject_mph96()
except VenusError as e:
    print(f"SDK error: {type(e).__name__}: {e}")
    raise SystemExit(1) from e

print("Done")
