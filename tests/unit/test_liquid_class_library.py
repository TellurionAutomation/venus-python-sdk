"""Choosing liquid classes from what they apply to (hamilton_venus.liquid_class_library),
read from the connected VENUS; find_liquid_classes; and the device check before pipetting
commands."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from hamilton_venus._internal._async_instrument_client import _AsyncInstrumentClient
from hamilton_venus.exceptions import LiquidClassMismatchError, VenusCommandFailedError
from hamilton_venus.liquid_class_library import (
    LiquidClassLibrary,
    device_for_action,
    fitted_devices,
    normalize_device,
    normalize_dispense_mode,
    parse_tip_types,
    rank_candidates,
)
from hamilton_venus.mixins.liquid_class_commands import LiquidClassCommandsMixin
from hamilton_venus.models import CommandResponse, ConfigurationResponse, TipTypesResponse
from hamilton_venus.models.enums import DispenseMode

# Trimmed from a real get_tip_types reply.
TIP_TYPES = {
    "0": {"Max Liquid Volume": 300, "Max Tip Volume": 400, "Tip Length": 59.9, "Stop Disk Immersion Depth": 8,
          "Filter": False, "Conductivity": True,
          "Liquid Device List": ["1mL Channels", "96 head", "96 wash station", "1mL X1 Channels"],
          "Tip View Name": "300ul Standard Volume Tip (Ham org. name)", "Tip Class": "tip"},
    "4": {"Max Liquid Volume": 1000, "Max Tip Volume": 1250, "Tip Length": 95.1, "Filter": False,
          "Liquid Device List": ["1mL Channels", "96 head", "96 wash station", "1mL X1 Channels"],
          "Tip View Name": "1000ul High Volume Tip (Ham org. name)", "Tip Class": "tip"},
    "25": {"Max Liquid Volume": 5000, "Max Tip Volume": 5420, "Tip Length": 118, "Filter": False,
           "Liquid Device List": ["5mL channels", "5mL X5 Channels"], "Tip View Name": "5ml Tip (Ham org. name)",
           "Tip Class": "tip"},
}


def _definition(name: str, *, user: bool = False, **applies: Any) -> dict[str, Any]:
    """A liquid class definition as VENUS's getLiquidClass returns it."""
    body: dict[str, Any] = {
        "id": name, "isUserDefined": user, "validated": True,
        "appliesTo": {"instrument": "ML_STAR", "liquid": applies.get("liquid", "Water"),
                      "volumeRange": {"min": 0, "max": applies.get("vmax", 300)},
                      "tipType": applies.get("tip", "tip_300ul"), "dispenseMode": applies.get("mode", "jet_empty"),
                      "pipettingDevice": applies.get("device", "channels_1000ul")},
        "_internal": {"tipTypeId": applies.get("tip_id", 0)},
    }
    if "properties" in applies:
        body["pipettingProperties"] = applies["properties"]
    return body


class FakeVenus:
    """VENUS's liquid class database, as the library reads it through the SDK method."""

    def __init__(self, definitions: dict[str, dict[str, Any]]) -> None:
        self.definitions = definitions
        self.list_calls: list[dict[str, int]] = []
        self.fetched: list[str] = []
        self.unreadable: set[str] = set()

    async def list_names(self, filters: dict[str, int]) -> list[str]:
        self.list_calls.append(filters)
        tip, original = filters.get("tipType", -1), filters.get("isOriginal", -1)
        return [
            name for name, d in self.definitions.items()
            if (tip == -1 or d["_internal"]["tipTypeId"] == tip)
            and (original == -1 or bool(original) != d["isUserDefined"])
        ]

    async def fetch(self, names: list[str]) -> dict[str, dict[str, Any] | None]:
        self.fetched.extend(names)
        return {n: self.definitions.get(n) for n in names if n not in self.unreadable}

    def library(self) -> LiquidClassLibrary:
        return LiquidClassLibrary("VANTAGE", self.list_names, self.fetch)


@pytest.fixture
def venus() -> FakeVenus:
    return FakeVenus({d["id"]: d for d in (
        _definition("StandardVolume_Water_DispenseJet_Empty"),
        _definition("StandardVolume_EtOH_DispenseJet_Empty", liquid="Ethanol"),
        _definition("StandardVolume_Water_DispenseSurface_Empty", mode="surface_empty"),
        _definition("MyWater", user=True),
        _definition("HighVolume_Water_DispenseJet_Empty", tip="tip_1000ul", tip_id=4, vmax=1000),
        _definition("MagPip_Water_JetEmpty", device="channels_magpip"),
        _definition("Core96_Water_JetEmpty", device="head_96"),
    )})


def _classes(venus: FakeVenus, tip_type_id: int) -> list:
    return asyncio.run(venus.library().classes_for_tip(tip_type_id))


def _config(**arm: Any) -> ConfigurationResponse:
    return ConfigurationResponse.model_validate({"returnStatus": "Success", "returnParameters": {"LeftArm": arm}})


class TestVocabulary:
    def test_tip_types_parse_with_their_devices(self):
        tips = parse_tip_types(TIP_TYPES)
        assert tips[0].max_liquid_volume == 300 and tips[0].tip_length == 59.9
        # The collar (8 mm up to the stop disk) sits on the channel: 51.9 mm reaches below it.
        assert tips[0].length_below_channel == 51.9
        assert tips[0].model_dump()["length_below_channel"] == 51.9
        assert tips[4].length_below_channel == 95.1  # no stop disk depth given: whole length
        assert tips[0].usable_on("channels_1000ul") and tips[0].usable_on("head_96")
        assert not tips[0].usable_on("channels_magpip")
        assert tips[25].devices() == ["channels_5ml"]
        assert tips[0].name == "300ul Standard Volume Tip"  # "(Ham org. name)" is dropped

    def test_fitted_devices_come_from_the_configuration(self):
        devices = fitted_devices(_config(channels1mL={"total": 8}, MPH96={"total": 96}))
        assert devices == {"channels_1000ul", "head_96"}
        assert "channels_magpip" not in devices

    def test_names_and_actions(self):
        assert normalize_device("1mL") == "channels_1000ul"
        assert normalize_device("MagPip") == "channels_magpip"
        assert normalize_device("MPH96") == "head_96"
        assert normalize_dispense_mode(DispenseMode.JET_EMPTY_TIP) == "jet_empty"
        assert normalize_dispense_mode("Surface Part") == "surface_part"
        assert device_for_action("channels.1mL.aspirate") == "channels_1000ul"
        assert device_for_action("channels.MagPip.dispense") == "channels_magpip"
        assert device_for_action("mph96.aspirate") == "head_96"
        assert device_for_action("status.getStatus") is None
        with pytest.raises(ValueError):
            normalize_device("8-channel thing")


class TestRanking:
    def test_only_this_device_tip_and_mode(self, venus):
        found, _ = rank_candidates(_classes(venus, 0), liquid="Water", device="channels_1000ul", tip_type_id=0,
                                   dispense_mode="jet_empty", volume=100)
        names = [c.name for c in found]
        assert names[0] == "StandardVolume_Water_DispenseJet_Empty"  # exact liquid, original first
        assert "MyWater" in names
        assert "MagPip_Water_JetEmpty" not in names and "Core96_Water_JetEmpty" not in names
        assert "HighVolume_Water_DispenseJet_Empty" not in names  # another tip type
        assert "StandardVolume_Water_DispenseSurface_Empty" not in names  # another mode

    def test_custom_classes_can_be_left_out(self, venus):
        found, _ = rank_candidates(_classes(venus, 0), liquid="Water", device="channels_1000ul", tip_type_id=0,
                                   dispense_mode="jet_empty", volume=100, include_custom=False)
        assert "MyWater" not in [c.name for c in found]

    def test_a_class_is_judged_by_its_definition_not_its_name(self, venus):
        # Real library: the 96 CORE head classes carry "1000ul" in their names (the head), but
        # this one is for the 300 uL tip.
        name = "StandardVolume_96COREHead1000ul_Water_DispenseJet_Empty"
        venus.definitions = {name: _definition(name, device="head_96", properties={
            "aspirate": {"flowRate": 100, "blowOutVolume": 30}, "dispense": {"flowRate": 180, "stopBackVolume": 0}})}

        found, notes = rank_candidates(_classes(venus, 0), liquid="Buffer", device="head_96", tip_type_id=0,
                                       dispense_mode="jet_empty", volume=250)
        assert [c.name for c in found] == [name]
        top = found[0]
        assert top.liquid_match == "fallback"  # about the liquid ("Buffer" vs Water), not the tip
        assert top.summary == "96-channel head (MPH96), tip_300ul tip, 0-300 µL, Water, jet_empty"
        assert top.aspirate == {"flowRate": 100.0, "blowOutVolume": 30.0}
        assert top.dispense["flowRate"] == 180.0
        assert any("not by its name" in n for n in notes)
        # For the 1000 uL tip the same name is not a candidate.
        other, _ = rank_candidates(_classes(venus, 4), liquid="Water", device="head_96", tip_type_id=4,
                                   dispense_mode="jet_empty", volume=250)
        assert other == []

    def test_closest_liquid_when_none_is_exact(self, venus):
        found, notes = rank_candidates(_classes(venus, 0), liquid="70% ethanol", device="channels_1000ul",
                                       tip_type_id=0, dispense_mode="jet_empty", volume=50)
        assert found[0].name == "StandardVolume_EtOH_DispenseJet_Empty"
        assert found[0].liquid_match == "close"
        assert notes


class TestLibraryReadsVenus:
    def test_a_definition_is_read_once_per_session(self, venus):
        lib = venus.library()
        first = asyncio.run(lib.get("MyWater"))
        again = asyncio.run(lib.get("MyWater"))
        assert first is again and first is not None
        assert first.original is False and first.tip_type_id == 0
        assert venus.fetched == ["MyWater"]

    def test_is_user_defined_decides_original(self, venus):
        info = asyncio.run(venus.library().get("StandardVolume_Water_DispenseJet_Empty"))
        assert info is not None and info.original is True

    def test_a_class_venus_does_not_have_is_none_and_not_asked_again(self, venus):
        lib = venus.library()
        assert asyncio.run(lib.get("NotOnThisVenus")) is None
        assert asyncio.run(lib.get("NotOnThisVenus")) is None
        assert venus.fetched == ["NotOnThisVenus"]

    def test_a_class_that_could_not_be_read_is_asked_again(self, venus):
        lib = venus.library()
        venus.unreadable = {"MyWater"}
        assert asyncio.run(lib.get("MyWater")) is None
        venus.unreadable = set()
        assert asyncio.run(lib.get("MyWater")) is not None
        assert venus.fetched == ["MyWater", "MyWater"]

    def test_a_tip_search_reads_only_that_tips_classes(self, venus):
        asyncio.run(venus.library().classes_for_tip(4))
        assert venus.list_calls == [{"tipType": 4}]
        assert venus.fetched == ["HighVolume_Water_DispenseJet_Empty"]

    def test_names_are_listed_once_per_filter(self, venus):
        lib = venus.library()
        asyncio.run(lib.names(tipType=0))
        asyncio.run(lib.names(tipType=0))
        asyncio.run(lib.names())
        assert venus.list_calls == [{"tipType": 0}, {}]

    def test_a_tip_search_reads_all_its_classes_in_one_call(self, venus):
        calls: list[dict[str, int]] = []

        async def list_definitions(filters):
            calls.append(filters)
            return [d for d in venus.definitions.values() if d["_internal"]["tipTypeId"] == filters["tipType"]]

        lib = LiquidClassLibrary("VANTAGE", venus.list_names, venus.fetch, list_definitions)
        classes = asyncio.run(lib.classes_for_tip(0))
        assert calls == [{"tipType": 0}]
        assert "MyWater" in {c.name for c in classes}
        assert venus.fetched == []  # no per-class reads
        assert asyncio.run(lib.get("MyWater")) is not None  # already known, not fetched again
        assert venus.fetched == []


class _Client(LiquidClassCommandsMixin):
    def __init__(self, venus: FakeVenus, *, config: ConfigurationResponse | None, pool_tip: int = 0) -> None:
        self._library = venus.library()
        self._config = config
        self._pool_tip = pool_tip

    @property
    def _connected_instrument(self):
        return SimpleNamespace(liquid_class_library=self._library)

    def _run(self, coro):
        return asyncio.run(coro)

    def get_tip_types(self):
        return TipTypesResponse.model_validate({"returnStatus": "Success", "returnParameters": {"tipTypes": TIP_TYPES}})

    def tip_pool_get_tip_counter(self, tip_pool):
        return SimpleNamespace(return_parameters=SimpleNamespace(tip_type=self._pool_tip))

    def instrument_get_configuration(self):
        if self._config is None:
            raise RuntimeError("not connected")
        return self._config


class TestFindLiquidClasses:
    def test_uses_the_pools_tip_and_a_fitted_device(self, venus):
        client = _Client(venus, config=_config(channels1mL={"total": 8}))
        result = client.find_liquid_classes("water", dispense_mode="jet_empty", volume=100, tip_pool="Tips300")
        assert result.device == "channels_1000ul"
        assert result.instrument == "VANTAGE"
        assert result.tip.max_liquid_volume == 300
        assert result.candidates[0].name == "StandardVolume_Water_DispenseJet_Empty"

    def test_a_device_that_is_not_fitted_is_refused(self, venus):
        client = _Client(venus, config=_config(channels1mL={"total": 8}))
        with pytest.raises(ValueError, match="no MagPip channels"):
            client.find_liquid_classes("water", tip_type=0, device="MagPip")

    def test_unregistered_tip_unusable_tip_and_too_much_volume(self, venus):
        client = _Client(venus, config=_config(channels1mL={"total": 8}, channels5mL={"total": 4}))
        with pytest.raises(ValueError, match="not registered"):
            client.find_liquid_classes("water", tip_type=99)
        with pytest.raises(ValueError, match="cannot be used on the 1 mL channels"):
            client.find_liquid_classes("water", tip_type=25, device="1mL")
        with pytest.raises(ValueError, match="more than"):
            client.find_liquid_classes("water", tip_type=0, volume=500)

    def test_without_a_connection_the_device_is_not_checked_but_noted(self, venus):
        client = _Client(venus, config=None)
        result = client.find_liquid_classes("water", tip_type=0, dispense_mode="jet_empty")
        assert result.device == "channels_1000ul"
        assert any("not checked" in n for n in result.notes)


class TestDeviceGuard:
    @staticmethod
    def _client(venus: FakeVenus) -> _AsyncInstrumentClient:
        client = object.__new__(_AsyncInstrumentClient)
        client._liquid_class_library = venus.library()
        return client

    def test_a_magpip_class_on_the_1ml_channels_is_refused(self, venus):
        with pytest.raises(LiquidClassMismatchError, match="MagPip channels"):
            asyncio.run(self._client(venus)._check_liquid_class_devices(
                "channels.1mL.aspirate", ["MagPip_Water_JetEmpty"]))

    def test_matching_and_unknown_classes_pass(self, venus):
        client = self._client(venus)
        asyncio.run(client._check_liquid_class_devices(
            "channels.1mL.aspirate", ["StandardVolume_Water_DispenseJet_Empty", "NotOnThisVenus"]))
        asyncio.run(client._check_liquid_class_devices("mph96.dispense", ["Core96_Water_JetEmpty"]))

    def test_a_command_that_is_not_pipetting_reads_nothing(self, venus):
        asyncio.run(self._client(venus)._check_liquid_class_devices(
            "liquidClass.pushLiquidClasses", ["MagPip_Water_JetEmpty"]))
        assert venus.fetched == []


class TestClientReadsVenus:
    """_AsyncInstrumentClient's liquid class calls to the SDK method."""

    @staticmethod
    def _client(replies: dict[str, Any], order: list[str]) -> _AsyncInstrumentClient:
        client = object.__new__(_AsyncInstrumentClient)

        async def send_command(*, category, action_name, parameters=None):
            order.append(f"{action_name} {parameters}")
            reply = replies[action_name]
            if isinstance(reply, Exception):
                raise reply
            return CommandResponse(return_status="Success", return_parameters=reply(parameters))

        client._venus = SimpleNamespace(send_command=send_command)
        return client

    def test_listing_sends_every_filter(self):
        order: list[str] = []
        client = self._client({"liquidClass.getLiquidClasses": lambda p: {"liquidClassNames": ["A", "B"]}}, order)
        assert asyncio.run(client._list_liquid_class_names({"isOriginal": 0})) == ["A", "B"]
        assert order == ["liquidClass.getLiquidClasses {'tipType': -1, 'device': -1, 'dispenseMode': -1, "
                         "'isOriginal': 0, 'hasTadmEnabled': -1}"]

    def test_classes_are_read_one_by_one_without_pushing(self):
        # The executor imports a custom class itself when a command first uses it.
        order: list[str] = []
        client = self._client({"liquidClass.getLiquidClass": lambda p: {"definition": {"id": p["name"]}}}, order)
        found = asyncio.run(client._fetch_liquid_classes(["MyWater", "Other"]))
        assert found == {"MyWater": {"id": "MyWater"}, "Other": {"id": "Other"}}
        assert order == [
            "liquidClass.getLiquidClass {'name': 'MyWater'}",
            "liquidClass.getLiquidClass {'name': 'Other'}",
        ]

    def test_definitions_are_listed_with_every_filter(self):
        order: list[str] = []
        client = self._client(
            {"liquidClass.getLiquidClassDefinitions": lambda p: {"count": 1, "definitions": [{"id": "A"}]}}, order
        )
        assert asyncio.run(client._list_liquid_class_definitions({"tipType": 4})) == [{"id": "A"}]
        assert order == ["liquidClass.getLiquidClassDefinitions {'tipType': 4, 'device': -1, 'dispenseMode': -1, "
                         "'isOriginal': -1, 'hasTadmEnabled': -1}"]

    def test_an_unknown_class_is_none_and_a_failed_read_is_left_out(self):
        order: list[str] = []
        client = self._client({"liquidClass.getLiquidClass": lambda p: {}}, order)
        assert asyncio.run(client._fetch_liquid_classes(["Unknown"])) == {"Unknown": None}

        failed = self._client(
            {"liquidClass.getLiquidClass": VenusCommandFailedError(CommandResponse(return_status="Error"))}, order)
        assert asyncio.run(failed._fetch_liquid_classes(["Broken"])) == {}


def test_forget_drops_a_cached_class_and_the_name_lists():
    import asyncio

    from hamilton_venus.liquid_class_library import LiquidClassLibrary

    calls = {"names": 0, "fetch": 0}

    async def list_names(filters):
        calls["names"] += 1
        return ["A"]

    async def fetch(names):
        calls["fetch"] += 1
        return {n: None for n in names}

    library = LiquidClassLibrary("STAR", list_names, fetch)

    async def run():
        await library.names()
        await library.get("A")
        await library.names()
        await library.get("A")
        assert calls == {"names": 1, "fetch": 1}  # both cached
        library.forget("A")
        await library.names()
        await library.get("A")

    asyncio.run(run())
    assert calls == {"names": 2, "fetch": 2}
