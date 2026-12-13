"""Tests for the no-VENUS offline simulator."""

from __future__ import annotations

import pytest
from hamilton_venus import StarClient, VantageClient, VenusCommandFailedError
from hamilton_venus.models import Axis, CoordinateMode, MPH96Pattern, MphPickupMode
from pydantic import ValidationError

from venus_run_planner import OfflineVenus
from venus_run_planner.offline import OfflineRequestError


def _add_plates(client: StarClient | VantageClient, *names: str) -> None:
    client.add_carrier("PlateCarrier", 30, labware_id="DeckCarrier")
    for site, name in enumerate(names, start=1):
        client.add_plate("Nun_96_Fl", "DeckCarrier", str(site), plate_id=name)


def test_simulates_channel_liquid_transfer_and_tip_state() -> None:
    offline = OfflineVenus(
        well_volumes={"Source@A1": 100.0},
        tip_pool_counts={"Tips": 96},
    )

    with offline, StarClient(auto_connect=False) as star:
        _add_plates(star, "Source", "Destination")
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
        _add_plates(star, "Source", "Dest")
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
            {"channels": [1], "labwareName": "Dest", "volumes": 5.0, "labwareSurfaceDistance": 2.0},
        )
        move = star.move_axis(channels=[1], x=10.0, y=20.0, z=30.0)
        status = star.get_status()
        star.tip_eject(channels=[1])
        counter = star.tip_pool_get_tip_counter("Tips")
        shown = star.tip_pool_show_tip_counter("Tips")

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
    assert shown.return_parameters.total_available_tips == 95
    assert shown.return_parameters.cancel_selected is False
    assert offline.get_channel(1).tip_loaded is False


def test_rejects_underfilled_well_without_changing_tip_volume() -> None:
    with OfflineVenus(well_volumes={"Source@A1": 10.0}) as offline, StarClient(auto_connect=False) as star:
        _add_plates(star, "Source")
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
        _add_plates(star, "Source")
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
        _add_plates(star, "Reservoir")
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
        _add_plates(vantage, "Source", "Destination")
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
        star.add_carrier("PLT_CAR_L3", 5, labware_id="PlateCarrier")
        star.add_plate("Nun_96_Fl", "PlateCarrier", "1", plate_id="Source")
        star.add_plate("Nun_96_Fl", "PlateCarrier", "2", plate_id="Destination")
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
    assert arm.mph384 is True


def test_simulates_mph384_pool_search_and_transfer() -> None:
    with OfflineVenus(strict=True) as offline, StarClient(auto_connect=False) as star:
        star.add_carrier("TIP_CAR_NTR384", 1, labware_id="TipCarrier")
        rack = star.add_ntr(
            labware_definition="Tip_Nested_50ul_384Head",
            carrier_id="TipCarrier",
            site="1",
            stack=1,
            tip_pool="Tips384",
        )
        star.add_carrier("PLT_CAR_L5_DWP", 7, labware_id="PlateCarrier")
        star.add_reservoir("Nun_300ml_384C_Rgt", "PlateCarrier", "1", labware_id="Buffer")
        star.add_plate("Cos_384_Sq", "PlateCarrier", "2", plate_id="DestPlate")
        found = star.find_liquid_classes(
            "Water",
            dispense_mode="jet_empty",
            volume=20.0,
            tip_pool="Tips384",
            device="MPH384",
        )
        pickup = star.tip_pick_up_mph384(tip_pool="Tips384")
        aspirated = star.aspirate_mph384(
            "Buffer",
            volume=20.0,
            liquid_class=found.candidates[0].name,
        )
        star.dispense_mph384("DestPlate", volume=20.0)
        status = star.get_status_mph384()
        star.tip_eject_mph384()

    assert rack.return_parameters.total_tips == 384
    assert found.candidates[0].pipetting_device == "head_384"
    assert pickup.return_parameters["remainingTips"] == 0
    assert aspirated.definition is not None
    assert status.return_parameters.mph384_status.tip_loaded == 1
    assert offline.mph384.tip_count == 0
    assert offline.get_well_volume("DestPlate", "P24") == 20.0


def test_simulates_vantage_load_tray_commands() -> None:
    with OfflineVenus(strict=True), VantageClient(auto_connect=False) as vantage:
        assert vantage.load_tray_lower().success
        assert vantage.load_tray_raise().success


def test_simulates_instrument_services_state() -> None:
    from hamilton_venus import OVERRIDE_SAFETY_CHECKS
    from hamilton_venus.models import TadmRecordMode, TadmUploadMode

    with OfflineVenus(strict=True) as offline, StarClient(auto_connect=False) as star:
        tadm = star.instrument_set_tadm_mode(
            True,
            mode=TadmRecordMode.MONITORING,
            upload=TadmUploadMode.ALL_CURVES,
        )
        star.front_cover_lock()
        closed = star.front_cover_is_closed()
        star.pip_arm_move(100.0)
        x = star.pip_arm_get_x_position()
        star.instrument_disable_cleanup()
        maintenance = star.instrument_get_daily_maintenance_data()
        star.firmware_debug_mode(True)
        firmware = star.firmware_command(
            "C0AS",
            parameters="",
            safety_bypass_token=OVERRIDE_SAFETY_CHECKS,
        )
        star.tip_pool_start_logging()
        star.instrument_terminate()

    assert tadm.return_parameters.enabled is True
    assert tadm.return_parameters.mode == "monitoring"
    assert tadm.return_parameters.upload == "all curves"
    assert closed.return_parameters.is_closed is True
    assert offline.front_cover_locked is True
    assert x.return_parameters == {"x": 100.0}
    assert maintenance.return_parameters.status == "Not Required"
    assert firmware.return_parameters.return_value == ""
    assert offline.cleanup_disabled is True
    assert offline.firmware_debug is True
    assert offline.tip_pool_logging is True
    assert offline.terminated is True


def test_simulates_expanded_deck_status_and_layout_state() -> None:
    with OfflineVenus(strict=True) as offline, StarClient(auto_connect=False) as star:
        carrier = star.add_carrier(
            labware_definition="PlateCarrier",
            left_track=20,
            labware_id="Carrier",
        ).return_parameters.labware_name
        star.add_plate(
            labware_definition="Nun_96_Fl",
            carrier_id=carrier,
            site="1",
            plate_id="Plate",
        )
        tool = star.add_1ml_core_grip()
        current = star.deck_get_current_layout()
        star.deck_set_saved_layout("Saved", current, overwrite=False)
        saved = star.deck_get_saved_layout("Saved")
        available_tracks = star.get_available_tracks()
        occupied_tracks = star.get_occupied_tracks()
        occupied_sites = star.get_occupied_carrier_sites(carrier)
        available_sites = star.get_available_carrier_sites(carrier)
        positions = star.get_labware_positions("Plate")
        top = star.get_top_labware(carrier, "1")
        tool_result = star.get_transport_tool(tool_id=tool.return_parameters.transport_id)
        tool_ids = star.get_transport_tool_ids()
        racks = star.deck_get_rack_ids_from_deck("offline.lay")
        imported_site = star.deck_import_rack_as_site(
            "offline.lay",
            "sealer",
            site_name="PlateSealer",
        )
        star.tip_pool_stop_logging()

    assert saved["CarrierTracking"][carrier]["1"]["labware"][0]["ID"] == "Plate"
    assert 20 in occupied_tracks.return_parameters.tracks_occupied
    assert 20 not in available_tracks.return_parameters.tracks_available
    assert occupied_sites.return_parameters.used_sites[0].site == "1"
    assert "2" in available_sites.return_parameters.available_sites
    assert positions.return_parameters.model_extra["Plate"]["count"] == 96
    assert top.return_parameters.labware_id == "Plate"
    assert tool_result.return_parameters.transport_tool_id == tool.return_parameters.transport_id
    assert tool_ids.return_parameters.transport_tools
    assert "Plate" in racks.return_parameters.racks_found
    assert imported_site.return_parameters.site_added == "PlateSealer"
    assert offline.tip_pool_logging is False


def test_simulates_catalog_imports_and_deletes() -> None:
    definition = {
        "id": "Offline_User_Water",
        "isUserDefined": True,
        "appliesTo": {
            "pipettingDevice": "channels_1000ul",
            "tipType": "0",
            "liquid": "Water",
            "dispenseMode": "jet_empty",
            "volumeRange": {"min": 0.1, "max": 300.0},
        },
        "_internal": {"tipTypeId": 0, "dispenseMode": 1},
    }
    with OfflineVenus(strict=True) as offline, StarClient(auto_connect=False) as star:
        imported = star.import_liquid_class_definitions([definition])
        definitions = star.get_liquid_class_definitions()
        labware = star.labware_definition_import_definition(
            "offline.rck",
            "OfflinePlate",
        )
        deleted = star.delete_liquid_class("Offline_User_Water")

    assert imported.return_parameters.imported_classes == ["Offline_User_Water"]
    assert any(item["id"] == "Offline_User_Water" for item in definitions.return_parameters.definitions)
    assert labware.return_parameters.labware_name == "OfflinePlate"
    assert deleted.return_parameters.deleted_class == "Offline_User_Water"
    assert "Offline_User_Water" not in offline.liquid_definitions


def test_simulates_hhs_and_wxs_device_state() -> None:
    with OfflineVenus(strict=True) as offline, StarClient(auto_connect=False) as star:
        created = star.hhs_create_star_device(node=1)
        device_id = created.return_parameters.device_id
        ids = star.hhs_get_device_ids()
        star.hhs_set_plate_lock(True, device_id=device_id)
        star.hhs_start_shaker(1000, device_id=device_id)
        shaking = star.hhs_get_status()
        star.hhs_wait_for_shaker(device_id=device_id)
        star.hhs_start_temp_control(37.0, device_id=device_id)
        heated = star.hhs_get_status()
        star.hhs_wait_for_temp_control(device_id=device_id)

        star.wxs_initialize_balance(port=3)
        offline.wxs.gross_weight = 5.0
        tare = star.wxs_tare()
        weight = star.wxs_get_weight()
        star.wxs_set_scale_parameters(weight_unit=3, auto_zero=False)
        star.wxs_set_zero()

    assert ids.return_parameters.device_ids[0].device_id == device_id
    assert shaking.return_parameters.device_ids[0].shaking_speed == 1000
    assert heated.return_parameters.device_ids[0].temperature == 37.0
    assert tare.return_parameters.tare_weight == 5.0
    assert weight.return_parameters.weight_gramm == 0.0
    assert offline.wxs.weight_unit == 3
    assert offline.wxs.auto_zero is False


def test_simulates_core_and_iswap_transport_state() -> None:
    with OfflineVenus(
        labware_locations={"Plate": ("SourceCarrier", "1")},
        barcodes={"Plate": "ABC123"},
    ) as offline, StarClient(auto_connect=False) as star:
        star.add_carrier("PlateCarrier", left_track=10, labware_id="Stage")
        star.add_carrier("PlateCarrier", left_track=20, labware_id="Destination")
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
    assert offline.deck.require("Plate").definition["containerGrids"]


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
    with OfflineVenus(strict=False) as offline, StarClient(auto_connect=False) as star:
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


def test_strict_mode_shift_labware_returns_the_coordinates_after_the_shift() -> None:
    with OfflineVenus(strict=True), StarClient(auto_connect=False) as star:
        star.add_carrier("PlateCarrier", left_track=1, labware_id="Carrier")
        star.add_plate("Nun_96_Fl", "Carrier", "1", plate_id="Plate")

        shifted = star.shift_labware("Plate", relative_x=1.5, relative_y=-2.0, relative_z=3.0, relative_angle=0.5)

    assert shifted.return_parameters.x == 1.5
    assert shifted.return_parameters.y == -2.0
    assert shifted.return_parameters.z == 203.0
    assert shifted.return_parameters.angle == 0.5


def test_strict_mode_shift_and_tilt_of_unknown_labware_fail() -> None:
    with OfflineVenus(strict=True), StarClient(auto_connect=False) as star:
        with pytest.raises(VenusCommandFailedError, match="shiftLabware"):
            star.shift_labware("Missing", relative_x=1.0)
        with pytest.raises(VenusCommandFailedError) as tilt_error:
            star.tilt_labware("Missing", 5.0)
    assert tilt_error.value.response.return_code == 6101


def test_strict_mode_tilt_labware_returns_the_tilted_well_coordinates() -> None:
    with OfflineVenus(strict=True), StarClient(auto_connect=False) as star:
        star.add_carrier("PlateCarrier", left_track=1, labware_id="Carrier")
        star.add_plate("Nun_96_Fl", "Carrier", "1", plate_id="Plate")

        response = star.send_command(
            "Deck Layout",
            "labware.tiltLabware",
            {
                "labwareName": "Plate",
                "tiltDegrees": 5.0,
                "wells": [
                    {"well": "A1", "deltaX": 1.0, "deltaY": 0.5, "deltaZ": 2.0},
                    {"well": "B2", "deltaX": -1.0, "deltaY": 1.5, "deltaZ": 3.0},
                ],
            },
        )

    returned = response.return_parameters
    assert returned["labwareName"] == "Plate"
    assert returned["tiltDegrees"] == 5.0
    assert returned["wells"] == [
        {"well": "A1", "x": 10.0, "y": 9.5, "z": 202.0, "angle": 0.0},
        {"well": "B2", "x": 17.0, "y": 19.5, "z": 203.0, "angle": 0.0},
    ]


def test_strict_mode_autoload_by_track_and_labware_definition_calls_succeed() -> None:
    with OfflineVenus(strict=True), StarClient(auto_connect=False) as star:
        star.add_carrier("PlateCarrier", left_track=20, labware_id="Carrier")
        star.add_plate("Nun_96_Fl", "Carrier", "1", plate_id="Plate")

        star.autoload_load_carrier_by_track(20)
        star.autoload_unload_carrier_by_track(20)
        on_carrier = star.get_labware_on_carrier("Carrier")
        star.labware_get_definitions()
        star.labware_definition_get_definitions()
        imported = star.labware_definition_import_definition("C:\\labware\\MyPlate.rck")

    assert [item.labware_name for item in on_carrier.return_parameters.labware] == ["Plate"]
    assert imported.return_parameters.labware_name == "MyPlate"


def test_strict_mode_rejects_unmodeled_actions() -> None:
    with (
        OfflineVenus(strict=True) as _offline,
        StarClient(auto_connect=False) as star,
        pytest.raises(OfflineRequestError, match=r"unknown\.action"),
    ):
        star.send_command("System", "unknown.action")
