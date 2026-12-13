"""Pipetting targets must be wells of labware on the deck (G-05 part a; codes provisional, V-A3)."""

from __future__ import annotations

from typing import Any

import pytest
from hamilton_venus import StarClient
from hamilton_venus.exceptions import VenusCommandFailedError
from hamilton_venus.models import MphPickupMode

from venus_run_planner.offline import OfflineFidelityWarning, OfflineVenus

RACK = "Tip_Rack_300uL"
ERR_LABWARE_NOT_FOUND = 6101
ERR_POSITION_NOT_FOUND = 6116


def _setup(star: StarClient) -> None:
    star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
    star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")
    star.add_carrier("TipCarrier", 1, labware_id="Carrier")
    star.add_tip_rack(RACK, "Carrier", "1", "Tips", "RackA")
    star.send_command("Instrument", "channels.1mL.tipPickup", {"channels": [1], "tipPool": "Tips"})


def _send(star: StarClient, action: str, parameters: dict[str, Any]) -> None:
    star.send_command("Instrument", f"channels.1mL.{action}", {"channels": [1], **parameters})


def _target(labware: str, well: str, **extra: Any) -> dict[str, Any]:
    return {"positions": [{"labwareId": labware, "wellId": well}], **extra}


def _code(error: pytest.ExceptionInfo[VenusCommandFailedError]) -> int:
    return error.value.response.return_code


def test_aspirate_from_labware_not_on_deck_fails_and_changes_nothing() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        offline.set_well_volume("Plate", "A1", 50.0)
        before = dict(offline.well_volumes)
        with pytest.raises(VenusCommandFailedError, match='labware "Ghost" not found') as error:
            _send(star, "aspirate", _target("Ghost", "A1", volumes=10.0))

    assert _code(error) == ERR_LABWARE_NOT_FOUND
    assert dict(offline.well_volumes) == before
    assert offline.get_channel(1).tip_volume_ul == 0.0


def test_aspirate_from_a_well_the_labware_lacks_fails() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        _setup(star)
        with pytest.raises(VenusCommandFailedError, match='position "Z99" not found on labware "Plate"') as error:
            _send(star, "aspirate", _target("Plate", "Z99", volumes=10.0))

    assert _code(error) == ERR_POSITION_NOT_FOUND


@pytest.mark.parametrize("action", ["dispense", "detectLiquidLevel"])
def test_dispense_and_detect_liquid_level_check_the_target(action: str) -> None:
    volume = {} if action == "detectLiquidLevel" else {"volumes": 10.0}
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        _setup(star)
        _send(star, "aspirate", _target("Plate", "A1", volumes=10.0))
        with pytest.raises(VenusCommandFailedError, match="not found") as error:
            _send(star, action, _target("Plate", "Z99", **volume))

    assert _code(error) == ERR_POSITION_NOT_FOUND


def test_dispense_on_the_fly_to_missing_labware_fails() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        _setup(star)
        _send(star, "aspirate", _target("Plate", "A1", volumes=10.0))
        with pytest.raises(VenusCommandFailedError, match='labware "Ghost" not found') as error:
            _send(star, "dispenseOnTheFly", {"labwareName": "Ghost", "volumes": 5.0, "labwareSurfaceDistance": 5.0})

    assert _code(error) == ERR_LABWARE_NOT_FOUND


def test_a_bad_well_on_a_later_channel_leaves_earlier_channels_untouched() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        star.send_command("Instrument", "channels.1mL.tipPickup", {"channels": [2], "tipPool": "Tips"})
        offline.set_well_volume("Plate", "A1", 50.0)
        before = dict(offline.well_volumes)
        positions = [{"labwareId": "Plate", "wellId": "A1"}, {"labwareId": "Plate", "wellId": "Z99"}]
        with pytest.raises(VenusCommandFailedError, match="Z99") as error:
            star.send_command(
                "Instrument",
                "channels.1mL.aspirate",
                {"channels": [1, 2], "positions": positions, "volumes": 10.0},
            )

    assert _code(error) == ERR_POSITION_NOT_FOUND
    assert offline.get_channel(1).tip_volume_ul == 0.0
    assert dict(offline.well_volumes) == before


def test_single_well_reservoir_is_addressed_by_position_number_or_a1() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        star.add_reservoir("Reservoir", "Source", "2", labware_id="Trough")
        _send(star, "aspirate", _target("Trough", "1", volumes=10.0))
        _send(star, "aspirate", _target("Trough", "A1", volumes=10.0))

    assert offline.get_channel(1).tip_volume_ul == 20.0


def test_labware_name_is_case_insensitive_but_well_id_is_not() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        _setup(star)
        _send(star, "aspirate", _target("plate", "A1", volumes=10.0))
        with pytest.raises(VenusCommandFailedError, match='position "a1"') as error:
            _send(star, "aspirate", _target("Plate", "a1", volumes=10.0))

    assert _code(error) == ERR_POSITION_NOT_FOUND


def test_non_strict_warns_and_proceeds() -> None:
    with OfflineVenus(strict=False) as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        with pytest.warns(OfflineFidelityWarning, match='"Ghost" not found; allowed because strict mode is off'):
            _send(star, "aspirate", _target("Ghost", "A1", volumes=10.0))

    assert offline.get_channel(1).tip_volume_ul == 10.0


def test_non_strict_bad_well_warns_once_and_proceeds() -> None:
    with OfflineVenus(strict=False) as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        star.send_command("Instrument", "channels.1mL.tipPickup", {"channels": [2], "tipPool": "Tips"})
        positions = [{"labwareId": "Plate", "wellId": "Z99"}] * 2
        with pytest.warns(OfflineFidelityWarning, match='position "Z99" not found') as caught:
            star.send_command(
                "Instrument",
                "channels.1mL.aspirate",
                {"channels": [1, 2], "positions": positions, "volumes": 10.0},
            )

    assert len([w for w in caught if "Z99" in str(w.message)]) == 1
    assert offline.get_channel(1).tip_volume_ul == 10.0
    assert offline.well_volumes.get(("Plate", "Z99")) is None


def _mph96_setup(star: StarClient) -> None:
    star.add_carrier("PLT_CAR_L3", 5, labware_id="PlateCarrier")
    star.add_plate("Nun_96_Fl", "PlateCarrier", "1", plate_id="Plate96")
    star.add_plate("Nun_12_Fl", "PlateCarrier", "2", plate_id="Plate12")
    star.tip_pick_up_mph96_partial(mode=MphPickupMode.COLUMNS, count=1, tip_pool="MPH96Tips")


def _mph384_setup(star: StarClient) -> None:
    star.add_carrier("TIP_CAR_NTR384", 1, labware_id="TipCarrier")
    star.add_ntr("Tip_Nested_50ul_384Head", "TipCarrier", "1", 1, tip_pool="Tips384")
    star.add_carrier("PLT_CAR_L5_DWP", 7, labware_id="PlateCarrier")
    star.add_reservoir("Nun_300ml_384C_Rgt", "PlateCarrier", "1", labware_id="Trough")
    star.add_plate("Cos_384_Sq", "PlateCarrier", "2", plate_id="Plate384")
    star.tip_pick_up_mph384(tip_pool="Tips384")


def test_mph96_aspirate_from_labware_not_on_deck_fails() -> None:
    with OfflineVenus(tip_pool_counts={"MPH96Tips": 96}), StarClient(auto_connect=False) as star:
        _mph96_setup(star)
        with pytest.raises(VenusCommandFailedError, match='labware "Ghost" not found') as error:
            star.aspirate_mph96(labware_id="Ghost", mph_pattern=["A1"], volume=10.0, liquid_class="Water")

    assert _code(error) == ERR_LABWARE_NOT_FOUND


def test_mph96_dispense_to_a_well_the_labware_lacks_fails() -> None:
    with OfflineVenus(tip_pool_counts={"MPH96Tips": 96}) as offline, StarClient(auto_connect=False) as star:
        _mph96_setup(star)
        star.aspirate_mph96(labware_id="Plate96", mph_pattern=["H1"], volume=10.0, liquid_class="Water")
        with pytest.raises(VenusCommandFailedError, match='position "H1" not found on labware "Plate12"') as error:
            star.dispense_mph96(labware_id="Plate12", mph_pattern=["H1"], volume=10.0)

    assert _code(error) == ERR_POSITION_NOT_FOUND
    assert ("Plate12", "H1") not in offline.well_volumes


def test_mph384_aspirate_and_dispense_to_missing_labware_fail() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        _mph384_setup(star)
        with pytest.raises(VenusCommandFailedError, match='labware "Ghost" not found') as aspirate_error:
            star.aspirate_mph384("Ghost", volume=10.0, liquid_class="Water")
        star.aspirate_mph384("Plate384", volume=10.0, liquid_class="Water")
        with pytest.raises(VenusCommandFailedError, match='labware "Ghost" not found') as dispense_error:
            star.dispense_mph384("Ghost", volume=10.0)

    assert _code(aspirate_error) == ERR_LABWARE_NOT_FOUND
    assert _code(dispense_error) == ERR_LABWARE_NOT_FOUND


def test_mph384_aspirate_from_a_single_well_trough_is_accepted() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        _mph384_setup(star)
        result = star.aspirate_mph384("Trough", volume=10.0, liquid_class="Water")

    assert result.return_parameters["aspiratedVolume"] == 10.0


def test_mph_non_strict_missing_labware_warns_and_proceeds() -> None:
    offline_venus = OfflineVenus(strict=False, tip_pool_counts={"MPH96Tips": 96})
    with offline_venus as offline, StarClient(auto_connect=False) as star:
        _mph96_setup(star)
        with pytest.warns(OfflineFidelityWarning, match='"Ghost" not found; allowed') as record:
            star.aspirate_mph96(labware_id="Ghost", mph_pattern=["A1", "B1", "C1"], volume=10.0, liquid_class="Water")

    ghost_warnings = [warning for warning in record if '"Ghost" not found' in str(warning.message)]
    assert len(ghost_warnings) == 1
    assert offline.mph96.tip_volumes_ul["A1"] == 10.0
    assert offline.mph96.tip_volumes_ul["C1"] == 10.0


def test_whole_head_still_rejects_a_bad_well_of_a_multi_well_reservoir() -> None:
    with OfflineVenus(tip_pool_counts={"MPH96Tips": 96}) as offline, StarClient(auto_connect=False) as star:
        _mph96_setup(star)
        star.add_reservoir("Reservoir", "PlateCarrier", "3", labware_id="Trough8")
        offline.deck.get("Trough8").definition["containerGrids"]["default"].update(rows=1, columns=8)

        with pytest.raises(VenusCommandFailedError, match='position "A1" not found on labware "Trough8"') as error:
            star.aspirate_mph96(labware_id="Trough8", mph_pattern=["A1"], volume=10.0, liquid_class="Water")

    assert _code(error) == ERR_POSITION_NOT_FOUND
    assert offline.mph96.tip_volumes_ul["A1"] == 0.0


def test_mph96_detect_liquid_level_on_missing_labware_fails() -> None:
    with OfflineVenus(tip_pool_counts={"MPH96Tips": 96}), StarClient(auto_connect=False) as star:
        _mph96_setup(star)
        with pytest.raises(VenusCommandFailedError, match='labware "Ghost" not found') as error:
            star.send_command("Instrument", "mph96.detectLiquidLevel", {"labwareName": "Ghost"})

    assert _code(error) == ERR_LABWARE_NOT_FOUND


def test_mph96_dispense_to_missing_labware_fails_and_changes_nothing() -> None:
    with OfflineVenus(tip_pool_counts={"MPH96Tips": 96}) as offline, StarClient(auto_connect=False) as star:
        _mph96_setup(star)
        star.aspirate_mph96(labware_id="Plate96", mph_pattern=["A1"], volume=10.0, liquid_class="Water")
        with pytest.raises(VenusCommandFailedError, match='labware "Ghost" not found') as error:
            star.dispense_mph96(labware_id="Ghost", mph_pattern=["A1"], volume=10.0)

    assert _code(error) == ERR_LABWARE_NOT_FOUND
    assert offline.mph96.tip_volumes_ul["A1"] == 10.0
    assert ("Ghost", "A1") not in offline.well_volumes


def test_mph384_detect_liquid_level_on_missing_labware_fails() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        _mph384_setup(star)
        with pytest.raises(VenusCommandFailedError, match='labware "Ghost" not found') as error:
            star.send_command("Instrument", "mph384.detectLiquidLevel", {"labwareName": "Ghost"})

    assert _code(error) == ERR_LABWARE_NOT_FOUND


def test_mph384_aspirate_and_dispense_on_a_96_well_plate_fail_in_strict_mode() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _mph384_setup(star)
        star.add_plate("Nun_96_Fl", "PlateCarrier", "3", plate_id="Plate96")
        with pytest.raises(VenusCommandFailedError, match='not found on labware "Plate96"') as aspirate_error:
            star.aspirate_mph384("Plate96", volume=10.0, liquid_class="Water")
        star.aspirate_mph384("Plate384", volume=10.0, liquid_class="Water")
        with pytest.raises(VenusCommandFailedError, match='not found on labware "Plate96"') as dispense_error:
            star.dispense_mph384("Plate96", volume=10.0)

    assert _code(aspirate_error) == ERR_POSITION_NOT_FOUND
    assert _code(dispense_error) == ERR_POSITION_NOT_FOUND
    assert not any(labware == "Plate96" for labware, _ in offline.well_volumes)


def test_non_strict_missing_labware_with_several_wells_warns_once() -> None:
    with OfflineVenus(strict=False) as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        star.send_command("Instrument", "channels.1mL.tipPickup", {"channels": [2, 3], "tipPool": "Tips"})
        positions = [{"labwareId": "Ghost", "wellId": well} for well in ("A1", "B1", "C1")]
        with pytest.warns(OfflineFidelityWarning, match='"Ghost" not found') as caught:
            star.send_command(
                "Instrument",
                "channels.1mL.aspirate",
                {"channels": [1, 2, 3], "positions": positions, "volumes": 10.0},
            )

    assert len([w for w in caught if '"Ghost" not found' in str(w.message)]) == 1
    assert offline.get_channel(3).tip_volume_ul == 10.0
