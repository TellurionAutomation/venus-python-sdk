"""Channel access planning: which channel reaches which position, and in how many steps.

``plan_channel_access`` reads the channel count, raster and Y limits from the instrument
configuration. It does not move anything; the last part pipettes with the channels a plan names. See ``docs/examples/channel_access.md``.

Deck:
* Track 1:       TIP_CAR_480BC, 300 uL filter tips in site 1
* Track 7:       PLT_CAR_L5AC, deep well plate "plate" in site 2
* Tracks 13, 14: SMP_CAR_32_12x100 tube carriers "tubes_1" and "tubes_2"
"""

from hamilton_venus import VantageClient, VenusError
from hamilton_venus.models import AspirateSettings, DispenseSettings

SIMULATE = True
SAMPLES = 24
VOLUME_UL = 100.0


def show(title: str, plan) -> None:
    print(f"{title}: {len(plan.steps)} step(s)")
    for number, step in enumerate(plan.steps[:3], start=1):
        reach = ", ".join(
            f"{a.channel_type} ch{a.channel}={a.position.labware}:{a.position.well}" for a in step.assignments
        )
        print(f"  step {number}: {reach}")


try:
    with VantageClient(simulate=SIMULATE) as vantage:
        config = vantage.instrument_get_configuration().return_parameters
        has_5ml = any(arm.channels_5_ml for arm in (config.left_arm, config.right_arm) if arm is not None)

        with vantage.section("Deck layout"):
            vantage.add_carrier(labware_definition="TIP_CAR_480BC", left_track=1, labware_id="tip_car")
            vantage.add_tip_rack(labware_definition="Tip_Rack_300uL_Filter", carrier_id="tip_car", site="1",
                             tip_pool="tips", labware_id="tips_rack")
            vantage.add_carrier(labware_definition="PLT_CAR_L5AC", left_track=7, labware_id="plate_car")
            vantage.add_plate(labware_definition="Cos_96_DW_1mL", carrier_id="plate_car", site="2", plate_id="plate")
            for name, track in (("tubes_1", 13), ("tubes_2", 14)):
                vantage.add_tube_carrier(labware_definition="SMP_CAR_32_12x100", left_track=track, labware_id=name)

        with vantage.section("Tip counters"):
            if vantage.simulate:
                vantage.tip_pool_reset_tip_counter(tip_pool="tips")
            elif vantage.tip_pool_show_tip_counters(tip_pools=["tips"]).return_parameters.cancel_selected:
                raise SystemExit("Tip counter dialog cancelled.")

        with vantage.section("Plans"):
            show("One plate column", vantage.plan_channel_access("plate@col:1"))
            show("One plate row (one X per well)", vantage.plan_channel_access("plate@row:A"))
            show("Two plate columns", vantage.plan_channel_access("plate@col:1,2"))
            # The frontmost tube positions are out of reach for some channels, so stop at 31.
            tubes = [f"tubes_{c}@{n}" for c in (1, 2) for n in range(1, 32)]
            show("Two tube carriers", vantage.plan_channel_access(tubes))
            show("Two tube carriers, not grouped by carrier",
                 vantage.plan_channel_access(tubes, group_by_labware=False))
            show("Positions in the order given",
                 vantage.plan_channel_access(["plate@C1", "plate@A1", "plate@B1"], sort_by_xy=False))
            if has_5ml:
                # The rearmost two tube positions are out of reach for the 5 mL channels.
                show("5 mL channels", vantage.plan_channel_access_5ml([f"tubes_1@{n}" for n in range(3, 33)]))

        # Pipette with a plan: each step names the channel for every position.
        with vantage.section("Tubes to plate", samples=SAMPLES, volume_ul=VOLUME_UL):
            liquid_class = vantage.find_liquid_classes("Water", dispense_mode="surface_empty", volume=VOLUME_UL,
                                                   tip_pool="tips").candidates[0].name
            tubes = [f"tubes_1@{n}" for n in range(1, SAMPLES + 1)]
            wells = [f"plate@{row}{column}" for column in range(1, 13) for row in "ABCDEFGH"][:SAMPLES]

            # With target_positions, a channel only takes a tube if it can also reach its well.
            plan = vantage.plan_channel_access(tubes, target_positions=wells)
            for step in plan.steps:
                channels = [a.channel for a in step.assignments]
                sources = [a.position for a in step.assignments]
                targets = [a.target for a in step.assignments]

                vantage.tip_pickup(channels=channels, tip_pool="tips")
                vantage.aspirate(sources, channels=channels, volumes=VOLUME_UL, liquid_class=liquid_class,
                             settings=AspirateSettings(fixed_height=1.0))
                vantage.dispense(targets, channels=channels, volumes=VOLUME_UL,
                             settings=DispenseSettings(fixed_height=5.0))
                vantage.tip_eject(channels=channels)
except VenusError as e:
    print(f"SDK error: {type(e).__name__}: {e}")
    raise SystemExit(1) from e

print("Done")
