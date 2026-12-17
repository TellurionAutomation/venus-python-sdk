"""Travel lanes: line the channels up in Y while the arm travels in X.

Lanes keep the channels away from tall items on the deck. These commands use normal channel moves,
so VENUS safety checks apply. See ``docs/examples/travel_lanes.md``.

Deck:
* Track 7:  PLT_CAR_L5AC, deep well plate "left_plate" in site 2
* Track 30: PLT_CAR_L5AC, deep well plate "right_plate" in site 2
"""

from hamilton_venus import VantageClient, VenusError
from hamilton_venus.models import TravelLaneSite

SIMULATE = True

try:
    with VantageClient(simulate=SIMULATE) as vantage:
        config = vantage.instrument_get_configuration().return_parameters
        has_5ml = any(arm.channels_5_ml for arm in (config.left_arm, config.right_arm) if arm is not None)

        with vantage.section("Deck layout"):
            for carrier, plate, track in (("car_1", "left_plate", 7), ("car_2", "right_plate", 30)):
                vantage.add_carrier(labware_definition="PLT_CAR_L5AC", left_track=track, labware_id=carrier)
                vantage.add_plate(labware_definition="Cos_96_DW_1mL", carrier_id=carrier, site="2", plate_id=plate)

        with vantage.section("Line up in the lanes"):
            vantage.move_axis_to_travel_lanes()  # MIDDLE_GAP: half the channels back, half front
            vantage.move_axis_to_travel_lanes(site=TravelLaneSite.CARRIER_SITE_3)

        with vantage.section("Travel to a plate"):
            # Moves in X in the lanes, then spreads out over the wells at traverse height.
            vantage.move_axis_in_travel_lanes("left_plate@col:1", site=TravelLaneSite.CARRIER_SITE_1)
            vantage.move_axis_in_travel_lanes("right_plate@col:1", site=TravelLaneSite.CARRIER_SITE_1)

        if has_5ml:
            with vantage.section("5 mL channels"):
                vantage.move_axis_to_travel_lanes_5ml(site=TravelLaneSite.CARRIER_SITE_3)
                vantage.move_axis_in_travel_lanes_5ml("left_plate@A1,C1,E1,G1")
                vantage.move_axis_to_back_5ml([1])

        with vantage.section("Out of the way"):
            vantage.move_axis_to_back([1, 2])
except VenusError as e:
    print(f"SDK error: {type(e).__name__}: {e}")
    raise SystemExit(1) from e

print("Done")
