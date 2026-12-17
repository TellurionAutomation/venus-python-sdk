"""Unit tests for MPH384CommandsMixin."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from hamilton_venus.config import SdkConfig
from hamilton_venus.models import CommandResponse, MPH384AspirateSettings, MPH384DispenseSettings
from hamilton_venus.models.enums import (
    AspirateMode,
    Axis,
    CapacitiveLLD,
    CoordinateMode,
    DispenseMode,
    EjectMode,
)
from hamilton_venus.star_client import StarClient
from hamilton_venus.vantage_client import VantageClient


@pytest.fixture
def config():
    return SdkConfig(base_url="http://test:42400")


@pytest.fixture
def mock_async_star_class():
    with patch("hamilton_venus._internal._base_instrument_client._AsyncInstrumentClient") as cls:
        star = MagicMock()
        star.start = AsyncMock()
        star.stop = AsyncMock()

        venus_mock = MagicMock()
        venus_mock.send_command = AsyncMock(
            return_value=CommandResponse(return_status="Success", return_code=0, return_parameters={}),
        )
        star.venus = venus_mock

        cls.return_value = star
        yield cls


class TestMPH384Commands:
    def test_clients_expose_mph384(self):
        for client_cls in (StarClient, VantageClient):
            for name in (
                "tip_pick_up_mph384",
                "tip_eject_mph384",
                "aspirate_mph384",
                "dispense_mph384",
                "mph384_park_back",
                "mph384_park_front",
                "mph384_move_axis",
                "mph384_detect_liquid_level",
                "get_status_mph384",
            ):
                assert hasattr(client_cls, name), f"{client_cls.__name__}.{name}"
        # Not supported on the 384 head.
        assert not hasattr(StarClient, "tip_pick_up_mph384_partial")
        assert not hasattr(StarClient, "mph384_clear_tip_support")

    def test_tip_pick_up_manual(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        with StarClient(config) as client:
            result = client.tip_pick_up_mph384(labware_id="TipRack_1")
        assert result.success is True
        star.venus.send_command.assert_awaited_once_with(
            category="Instrument",
            action_name="mph384.tipPickup",
            parameters={"labwareName": "TipRack_1"},
        )

    def test_tip_pick_up_tip_pool(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        with StarClient(config) as client:
            client.tip_pick_up_mph384(tip_pool="tips384box")
        star.venus.send_command.assert_awaited_once_with(
            category="Instrument",
            action_name="mph384.tipPickup",
            parameters={"tipPool": "tips384box"},
        )

    @pytest.mark.parametrize(
        ("kwargs", "expected"),
        [
            ({}, {"ejectMode": "waste"}),
            ({"eject_mode": EjectMode.RETURN}, {"ejectMode": "return"}),
            (
                {"eject_mode": EjectMode.TIP_POOL, "tip_pool": "300 uL Tips"},
                {"ejectMode": "tipPool", "tipPool": "300 uL Tips"},
            ),
            (
                {"eject_mode": EjectMode.POSITIONS, "labware_id": "TipRack_1"},
                {"ejectMode": "positions", "labwareName": "TipRack_1"},
            ),
        ],
    )
    def test_tip_eject(self, config, mock_async_star_class, kwargs, expected):
        star = mock_async_star_class.return_value
        with StarClient(config) as client:
            client.tip_eject_mph384(**kwargs)
        star.venus.send_command.assert_awaited_once_with(
            category="Instrument",
            action_name="mph384.tipEject",
            parameters=expected,
        )

    def test_aspirate_defaults(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        with StarClient(config) as client:
            client.aspirate_mph384("Plate 1", volume=100.0, liquid_class="Water")
        star.venus.send_command.assert_awaited_once_with(
            category="Instrument",
            action_name="mph384.aspirate",
            parameters={
                "labwareName": "Plate 1",
                "volume": 100.0,
                "liquidClass": "Water",
                "aspirateMode": AspirateMode.NORMAL.value,
                "capacitiveLLD": CapacitiveLLD.OFF.value,
                "liquidFollowing": False,
                "tipTrackingFactor": 1.0,
                "submergeDepth": 2.0,
                "fixedHeight": 5.0,
                "mixCycles": 0,
                "mixPosition": 0.0,
                "mixVolume": 0.0,
                "airTransportRetractDist": 5.0,
            },
        )

    def test_aspirate_has_no_selection_parameter(self, config, mock_async_star_class):
        with StarClient(config) as client, pytest.raises(TypeError):
            client.aspirate_mph384("Plate 1", volume=1.0, liquid_class="Water", mph_pattern=["A1"])  # type: ignore[call-arg]

    def test_aspirate_custom_settings(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        settings = MPH384AspirateSettings(
            aspirate_mode=AspirateMode.CONSECUTIVE,
            capacitive_lld=CapacitiveLLD.HIGH,
            liquid_following=True,
            fixed_height=1.0,
        )
        with StarClient(config) as client:
            client.aspirate_mph384("Plate 1", volume=50.0, liquid_class="Water", settings=settings)
        params = star.venus.send_command.await_args.kwargs["parameters"]
        assert params["aspirateMode"] == AspirateMode.CONSECUTIVE.value
        assert params["capacitiveLLD"] == CapacitiveLLD.HIGH.value
        assert params["liquidFollowing"] is True
        assert params["fixedHeight"] == 1.0

    def test_dispense_defaults(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        with StarClient(config) as client:
            client.dispense_mph384("Plate 1", volume=100.0)
        star.venus.send_command.assert_awaited_once_with(
            category="Instrument",
            action_name="mph384.dispense",
            parameters={
                "labwareName": "Plate 1",
                "volume": 100.0,
                "dispenseMode": DispenseMode.FROM_LIQUID_CLASS.value,
                "capacitiveLLD": CapacitiveLLD.OFF.value,
                "liquidFollowing": False,
                "tipTrackingFactor": 1.0,
                "submergeDepth": 2.0,
                "fixedHeight": 5.0,
                "mixCycles": 0,
                "mixPosition": 0.0,
                "mixVolume": 0.0,
                "airTransportRetractDist": 5.0,
                "useSideTouch": False,
                "minimizeZMove": False,
            },
        )

    def test_dispense_custom_settings(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        settings = MPH384DispenseSettings(dispense_mode=DispenseMode.JET_EMPTY_TIP, use_side_touch=True)
        with StarClient(config) as client:
            client.dispense_mph384("Plate 1", volume=10.0, settings=settings)
        params = star.venus.send_command.await_args.kwargs["parameters"]
        assert params["dispenseMode"] == DispenseMode.JET_EMPTY_TIP.value
        assert params["useSideTouch"] is True
        assert "mphSelection" not in params
        assert params["minimizeZMove"] is False

    @pytest.mark.parametrize(
        ("method", "action"), [("mph384_park_back", "parkBack"), ("mph384_park_front", "parkFront")]
    )
    def test_park(self, config, mock_async_star_class, method, action):
        star = mock_async_star_class.return_value
        with StarClient(config) as client:
            getattr(client, method)()
        star.venus.send_command.assert_awaited_once_with(category="Instrument", action_name=f"mph384.{action}")

    def test_move_axis(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        with StarClient(config) as client:
            client.mph384_move_axis(Axis.Z, 50.0, CoordinateMode.RELATIVE)
        star.venus.send_command.assert_awaited_once_with(
            category="Instrument",
            action_name="mph384.moveAxis",
            parameters={"axis": Axis.Z.value, "value": 50.0, "mode": CoordinateMode.RELATIVE.value},
        )

    def test_detect_liquid_level(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        with StarClient(config) as client:
            client.mph384_detect_liquid_level("Plate 1")
        star.venus.send_command.assert_awaited_once_with(
            category="Instrument",
            action_name="mph384.detectLiquidLevel",
            parameters={"labwareName": "Plate 1", "capacitiveLLD": CapacitiveLLD.MAX.value},
        )

    @pytest.mark.parametrize("key", ["mph384Status", "mph96Status"])
    def test_get_status(self, config, mock_async_star_class, key):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(
            return_value=CommandResponse(
                return_status="Success",
                return_code=0,
                return_parameters={key: {"x": 100.0, "y": 200.0, "z": 50.0, "tipLoaded": 1}},
            )
        )
        with StarClient(config) as client:
            result = client.get_status_mph384()
        star.venus.send_command.assert_awaited_once_with(category="Instrument", action_name="mph384.getStatus")
        status = result.return_parameters.mph384_status
        assert (status.x, status.y, status.z, status.tip_loaded) == (100.0, 200.0, 50.0, 1)


class TestHeadAspirationDefinition:
    @pytest.mark.parametrize(
        ("key", "value"),
        [("definition", {"id": "Water"}), ("definition", [{"id": "Water"}]), ("definitions", [{"id": "Water"}])],
    )
    def test_aspirate_mph384_gives_the_liquid_class_definition(self, config, mock_async_star_class, key, value):
        from hamilton_venus.models import CommandResponse

        star = mock_async_star_class.return_value
        returned = {"detectedLiquidHeight": 1.5, key: value}
        star.venus.send_command.return_value = CommandResponse(
            return_status="Success", return_code=0, return_parameters=returned
        )

        with StarClient(config) as client:
            result = client.aspirate_mph384("Plate1", volume=5.0, liquid_class="Water")

        assert result.definition == {"id": "Water"}
        assert result.return_parameters["detectedLiquidHeight"] == 1.5

    def test_aspirate_mph384_without_a_definition(self, config, mock_async_star_class):
        with StarClient(config) as client:
            result = client.aspirate_mph384("Plate1", volume=5.0, liquid_class="Water")

        assert result.definition is None
        assert result.definitions == []
