"""Tests for the no-VENUS offline simulator."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from hamilton_venus import StarClient, VantageClient, VenusCommandFailedError
from hamilton_venus.models import Axis, CoordinateMode, MPH96Pattern, MphPickupMode
from venus_run_planner import OfflineVenus


def test_simulates_channel_liquid_transfer_and_tip_state() -> None:
    offline = OfflineVenus(
        well_volumes={"Source@A1": 100.0},
        tip_pool_counts={"Tips": 96},
    )

    with offline, StarClient(auto_connect=False) as star:
        pickup = star.tip_pickup(channels=[1], tip_pool="Tips")
        aspirate = star.aspirate(
            channels=[1],
            positions=[{"labwareId": "Source", "wellId": "A1"}],
            volumes=40.0,
            liquid_class="Water",
        )
        dispense = star.dispense(
            channels=[1],
            positions=[{"labwareId": "Destination", "wellId": "B1"}],
            volumes=25.0,
        )
        status = star.get_status()
        star.tip_eject(channels=[1])

    assert pickup.return_parameters["remainingTips"] == 95
    assert aspirate.return_parameters.channels[0].aspirated_volume == 40.0
    assert dispense.return_parameters.channels[0].dispensed_volume == 25.0
    assert offline.get_well_volume("Source", "A1") == 60.0
    assert offline.get_well_volume("Destination", "B1") == 25.0
    assert status.return_parameters.channel_status[0].tip_loaded == 1
    assert offline.get_channel(1).tip_loaded is False


def test_channel_responses_match_documented_json_shapes() -> None:
    with OfflineVenus(well_volumes={"Source@A1": 100.0}) as offline, StarClient(
        auto_connect=False
    ) as star:
        star.add_carrier("TipCarrier", 1, labware_id="Carrier")
        star.add_tip_rack("Tip_Rack_300uL", "Carrier", "1", "Tips")
        star.tip_pickup(channels=[1], tip_pool="Tips")
        tip_check = star.tip_check()
        aspirate = star.aspirate(
            channels=[1],
            positions=[{"labwareId": "Source", "wellId": "A1"}],
            volumes=40.0,
            liquid_class="Water",
        )
        on_the_fly = star.send_command(
            "Instrument",
            "channels.1mL.dispenseOnTheFly",
            {"channels": [1], "labwareName": "Dest", "volumes": 5.0},
        )
        move = star.move_axis(channels=[1], x=10.0, y=20.0, z=30.0)
        status = star.get_status()
        star.tip_eject(channels=[1])
        counter = star.tip_pool_get_tip_counter("Tips")

    assert tip_check.return_parameters.model_dump(by_alias=True) == {
        "activeChannels": [
            {
                "channel": 1,
                "tipType": 0,
                "tipName": "300ul Standard Volume Tip",
            }
        ]
    }
    aspirate_payload = aspirate.return_parameters.model_dump(by_alias=True, exclude_none=True)
    assert aspirate_payload["channels"] == [
        {
            "channel": 1,
            "aspiratedVolume": 40.0,
            "liquidLevel_mm": 0.0,
            "liquidVolume_uL": 60.0,
        }
    ]
    assert on_the_fly.return_parameters == {}
    assert len(move.return_parameters.channel_status) == 8
    assert len(status.return_parameters.channel_status) == 8
    rack = counter.return_parameters.available_tips[0]
    rack_state = next(iter(rack.values()))
    assert rack_state.count == len(rack_state.positions) == 95
    assert offline.get_channel(1).tip_loaded is False


def test_rejects_underfilled_well_without_changing_tip_volume() -> None:
    with OfflineVenus(well_volumes={"Source@A1": 10.0}) as offline, StarClient(auto_connect=False) as star:
        star.tip_pickup(channels=[1], tip_pool="Tips")

        with pytest.raises(VenusCommandFailedError, match="contains 10 uL"):
            star.aspirate(
                channels=[1],
                positions=[{"labwareId": "Source", "wellId": "A1"}],
                volumes=20.0,
                liquid_class="Water",
            )

        assert offline.get_channel(1).tip_volume_ul == 0.0
        assert offline.get_well_volume("Source", "A1") == 10.0


def test_injected_failures_raise_like_real_venus() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        offline.inject_failure("channels.1mL.tipPickup", message="No tips")

        with pytest.raises(VenusCommandFailedError, match="returnCode=1") as exc:
            star.tip_pickup(channels=[1], tip_pool="Tips")

        assert exc.value.response.return_parameters == {"message": "No tips"}
        assert offline.get_channel(1).tip_loaded is False
        star.tip_pickup(channels=[1], tip_pool="Tips")


def test_preserves_values_for_noncontiguous_channel_slots() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.tip_pickup(channels=[2, 4], tip_pool="Tips")
        star.aspirate(
            channels=[2, 4],
            positions=[
                {"labwareId": "Source", "wellId": "A1"},
                {"labwareId": "Source", "wellId": "B1"},
            ],
            volumes=[10.0, 20.0],
            liquid_class=["Water", "Buffer"],
        )

    assert offline.get_channel(2).tip_volume_ul == 10.0
    assert offline.get_channel(2).liquid_class == "Water"
    assert offline.get_channel(4).tip_volume_ul == 20.0
    assert offline.get_channel(4).liquid_class == "Buffer"


def test_simulates_five_milliliter_channel_capacity() -> None:
    with OfflineVenus(well_volumes={"Reservoir@A1": 3000.0}) as offline, StarClient(
        auto_connect=False
    ) as star:
        star.tip_pickup_5ml(channels=[1], tip_pool="Tips")
        star.aspirate_5ml(
            channels=[1],
            positions=[{"labwareId": "Reservoir", "wellId": "A1"}],
            volumes=2000.0,
            liquid_class="Water",
        )

    assert offline.get_channel(1, action_prefix="channels.5mL").tip_volume_ul == 2000.0
    assert offline.get_well_volume("Reservoir", "A1") == 1000.0


def test_simulates_magpip_transfer_and_on_the_fly_dispense() -> None:
    with OfflineVenus(well_volumes={"Source@A1": 100.0}) as offline, VantageClient(
        auto_connect=False
    ) as vantage:
        vantage.tip_pickup_magpip(channels=[2], tip_pool="MagTips")
        vantage.aspirate_magpip(
            channels=[2],
            positions=[{"labwareId": "Source", "wellId": "A1"}],
            volumes=40.0,
            liquid_class="MagneticBeads",
        )
        detected = vantage.detect_liquid_level_magpip(
            channels=[2],
            positions=[{"labwareId": "Source", "wellId": "A1"}],
        )
        vantage.dispense_on_the_fly_magpip(
            channels=[2],
            labware_name="Destination",
            volumes=25.0,
            labware_surface_distance=5.0,
        )
        status = vantage.get_status_magpip()
        vantage.tip_eject_magpip(channels=[2])

    assert detected.success
    assert status.return_parameters.channel_status[1].tip_loaded == 1
    assert offline.get_well_volume("Source", "A1") == 60.0
    assert offline.get_well_volume("Destination", "B1") == 25.0
    assert offline.get_channel(2, action_prefix="channels.MagPip").tip_loaded is False


def test_simulates_mph96_partial_pickup_and_liquid_transfer() -> None:
    with OfflineVenus(
        well_volumes={"Source@A1": 100.0},
        tip_pool_counts={"MPH96Tips": 96},
    ) as offline, StarClient(auto_connect=False) as star:
        pickup = star.tip_pick_up_mph96_partial(
            mode=MphPickupMode.COLUMNS,
            count=1,
            tip_pool="MPH96Tips",
        )
        aspirate = star.aspirate_mph96(
            labware_id="Source",
            mph_pattern=["A1"],
            volume=40.0,
            liquid_class="Water",
        )
        moved = star.mph96_move_axis(Axis.X, 25.0, CoordinateMode.ABSOLUTE)
        status = star.get_status_mph96()
        star.dispense_mph96(
            labware_id="Destination",
            mph_pattern=["A1"],
            volume=25.0,
        )
        star.tip_eject_mph96(
            mph_pattern=MPH96Pattern.CUSTOM,
            mph_selection=["A1"],
        )
        cleared = star.mph96_clear_tip_support("MPH96Tips")

    assert pickup.return_parameters["remainingTips"] == 88
    assert aspirate.return_parameters["aspiratedVolume"] == 40.0
    assert aspirate.return_parameters == {
        "aspiratedVolume": 40.0,
        "detectedLiquidHeight": 0.0,
        "detectedLiquidVolume": 0.0,
    }
    assert moved.return_parameters == {"x": 25.0, "y": 0.0, "z": 0.0}
    assert status.return_parameters.mph96_status.x == 25.0
    assert status.return_parameters.mph96_status.tip_loaded == 1
    assert offline.mph96.tip_count == 7
    assert offline.mph96.tip_volumes_ul["B1"] == 0.0
    assert offline.get_well_volume("Source", "A1") == 60.0
    assert offline.get_well_volume("Destination", "A1") == 25.0
    assert cleared.return_parameters.remaining_tips == 88


def test_configuration_matches_documented_shape() -> None:
    with OfflineVenus(strict=True) as _offline, StarClient(auto_connect=False) as star:
        configuration = star.instrument_get_configuration().return_parameters

    arm = configuration.left_arm
    assert arm is not None
    assert arm.channels_1_ml is not None
    assert arm.channels_1_ml.total == 8
    assert arm.channels_1_ml.raster == 9.0
    assert len(arm.channels_1_ml.max_y or []) == 8
    assert len(arm.channels_1_ml.min_y or []) == 8
    assert arm.mph96 is not None
    assert not isinstance(arm.mph96, bool)
    assert arm.mph96.capacity == 300.0
    assert configuration.autoload is True


def test_simulates_core_and_iswap_transport_state() -> None:
    with OfflineVenus(
        labware_locations={"Plate": ("SourceCarrier", "1")},
        barcodes={"Plate": "ABC123"},
    ) as offline, StarClient(auto_connect=False) as star:
        star.core_transport(
            labware_name="Plate",
            carrier="Stage",
            site="2",
            grip_height_above_bottom=5.0,
        )
        scan = star.iswap_present_and_scan(
            labware_name="Plate",
            carrier="Stage",
            site="2",
            track=1,
            grip_height_above_bottom=5.0,
            z_minimal_position=200.0,
        )
        holding = star.iswap_is_holding_labware()
        star.iswap_put_labware(carrier="Destination", site="3")

    assert scan.return_parameters.barcode == "ABC123"
    assert holding.return_parameters.is_holding_labware is True
    by_alias = holding.return_parameters.model_dump(by_alias=True)
    assert by_alias.get("isHoldingPlate", by_alias.get("is_holding_labware")) is True
    assert offline.get_transport("transport.iswap").held_labware is None
    assert offline.get_labware_location("Plate") == ("Destination", "3")


def test_simulates_five_ml_transport_and_rejects_park_while_holding() -> None:
    with OfflineVenus(labware_locations={"Lid": ("Carrier", "1")}) as offline, StarClient(
        auto_connect=False
    ) as star:
        star.core_5ml_hold_lid(labware_name="Lid", grip_height_from_top=5.0)
        star.core_5ml_transport_return_plate()
        star.iswap_get_labware(labware_name="Lid", grip_height_above_bottom=5.0)
        with pytest.raises(VenusCommandFailedError, match="cannot park"):
            star.iswap_park()
        star.iswap_put_labware(carrier="Carrier", site="1")

    assert offline.get_transport("transport.5mL").held_labware is None
    assert offline.get_labware_location("Lid") == ("Carrier", "1")


def test_simulates_deck_tip_pool_and_tracking_state() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        carrier = star.add_carrier(
            labware_definition="PlateCarrier",
            left_track=1,
        ).return_parameters.labware_name
        tip_rack = star.add_tip_rack(
            labware_definition="Tip_Rack_300uL",
            carrier_id=carrier,
            site="1",
            tip_pool="Tips",
        )
        star.add_plate(
            labware_definition="Nun_96_Fl",
            carrier_id=carrier,
            site="2",
            plate_id="Plate",
        )
        star.set_barcodes("Plate@A1", ["BC1"])
        star.set_labware_volume("Plate@A1", 50.0)
        location = star.get_barcode_locations(["BC1"]).return_parameters.barcodes[0]
        details = star.get_labware_details("Plate@A1").return_parameters.labware[0]
        counter = star.tip_pool_get_tip_counter("Tips")

    assert tip_rack.return_parameters.total_tips == 96
    assert counter.return_parameters.tip_type_id == "0"
    assert counter.return_parameters.total_available_tips == 96
    assert location.selector.lower() == "plate@a1"
    assert details.wells[0].barcode == "BC1"
    assert details.wells[0].volume == 50.0
    assert offline.labware["plate"].definition["containerGrids"]


def test_simulates_labware_definition_crud_and_liquid_class_discovery() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        source = star.labware_get_definition("SourcePlate")
        source_definition = source.return_parameters.definition
        with pytest.raises(VenusCommandFailedError, match="read-only"):
            star.labware_update_definition("SourcePlate", source_definition)

        cloned = dict(source_definition)
        cloned["displayName"] = "ClonePlate"
        star.labware_add_definition("ClonePlate", cloned)
        assert star.labware_get_definition("ClonePlate").return_parameters.definition

        liquid_classes = star.get_liquid_classes(device=5, dispense_mode=6)
        tip_types = star.get_tip_types().return_parameters.tip_types

    assert "Offline_300uL_MagPip_Water_WhiPip" in liquid_classes.return_parameters.liquid_class_names
    assert tip_types["0"]["Max Liquid Volume"] == 300.0
    assert offline.labware_definitions["cloneplate"][1] is True


def test_simulates_autoload_and_teaching_state() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.add_carrier(
            labware_definition="PlateCarrier",
            left_track=20,
            labware_id="Carrier",
        )
        star.add_plate(
            labware_definition="Nun_96_Fl",
            carrier_id="Carrier",
            site="1",
            plate_id="Plate",
        )
        loaded = star.autoload_load_carrier_by_id("Carrier")
        occupied = star.send_command(
            "Instrument",
            "autoload.isTrackOccupied",
            {"trackId": 20},
        )
        status = star.autoload_get_carrier_sensor_status()
        star.teaching_pickup_needle()
        needle = star.teaching_is_needle_picked_up()
        star.teaching_move_channel(z=200.0)
        dimensions = star.teaching_get_labware_dimensions("Plate", "A1")
        star.teaching_eject_needle()

    assert loaded.return_parameters.track == 20
    assert occupied.return_parameters == {"trackOccupied": True}
    assert status.return_parameters.carrier_sensor_status[0].carrier.lower() == "carrier"
    assert needle.return_parameters.is_needle_picked_up is True
    assert dimensions.return_parameters.well.position_id == "A1"
    assert offline.teaching_needle_loaded is False


def test_move_axis_relative_uses_simulated_status() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.move_axis(channels=[1], x=10.0, y=20.0, z=30.0)
        star.move_axis_relative(channels=[1], x=2.0, y=-5.0, z=7.0)

    state = offline.get_channel(1)
    assert (state.x, state.y, state.z) == (12.0, 15.0, 37.0)


def test_generic_send_command_records_positional_arguments() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        response = star.send_command("Custom", "custom.action", {"value": 3})

    assert response.success
    assert offline.commands[-1] == {
        "category": "Custom",
        "action": "custom.action",
        "parameters": {"value": 3},
    }


def test_canned_reply_can_be_dynamic() -> None:
    with OfflineVenus(
        replies={"custom.volume": lambda parameters: {"doubled": parameters["value"] * 2}}
    ) as offline, StarClient(auto_connect=False) as star:
        response = star.send_command("Custom", "custom.volume", {"value": 7})

    assert response.return_parameters == {"doubled": 14}
    assert offline.commands[-1]["action"] == "custom.volume"


def test_canned_reply_must_match_known_response_contract() -> None:
    with OfflineVenus(
        replies={
            "channels.1mL.getStatus": {
                "channelStatus": [{"channel": "not-an-integer"}]
            }
        }
    ) as _offline, StarClient(auto_connect=False) as star, pytest.raises(ValidationError):
        star.get_status()


def test_strict_mode_rejects_unmodeled_actions() -> None:
    with (
        OfflineVenus(strict=True) as _offline,
        StarClient(auto_connect=False) as star,
        pytest.raises(NotImplementedError, match=r"unknown\.action"),
    ):
        star.send_command("System", "unknown.action")
