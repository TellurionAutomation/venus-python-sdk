"""Unit tests for get_labware_properties / add_labware_property / add_labware_properties."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from hamilton_venus.config import SdkConfig
from hamilton_venus.models import CommandResponse
from hamilton_venus.star_client import StarClient
from hamilton_venus.vantage_client import VantageClient


@pytest.fixture
def config():
    return SdkConfig(base_url="http://test:42400")


@pytest.fixture
def venus():
    with patch("hamilton_venus._internal._base_instrument_client._AsyncInstrumentClient") as cls:
        instrument = MagicMock()
        instrument.start = AsyncMock()
        instrument.stop = AsyncMock()
        instrument.venus.send_command = AsyncMock(
            return_value=CommandResponse(return_status="Success", return_code=0, return_parameters={}),
        )
        cls.return_value = instrument
        yield instrument.venus


def answers(venus, definition: dict, placed: dict[str, list]):
    """Answer the two commands ``get_labware_properties`` sends: the VENUS get and the current layout."""
    labware = [
        {"Id": name, "LwProperties": [{"Property": key, "Value": value} for key, value in entries]}
        for name, entries in placed.items()
    ]

    async def send(*, category, action_name, parameters):
        returned = definition
        if action_name == "deck.getCurrentLayout":
            returned = {"Layout": {"dataDefs": [{"fields": {"Labware": labware}}]}}
        return CommandResponse(return_status="Success", return_code=0, return_parameters=returned)

    venus.send_command.side_effect = send


class TestAddLabwareProperty:
    @pytest.mark.parametrize(
        ("value", "sent"),
        [
            ("plain text", "plain text"),
            (5, "5"),
            (2.5, "2.5"),
            (True, "true"),
            (False, "false"),
            (None, "null"),
            ([1, "a"], '[1, "a"]'),
            ({"a": 1, "b": [True]}, '{"a": 1, "b": [true]}'),
            ("häh", "häh"),
        ],
    )
    def test_value_is_sent_as_a_string(self, config, venus, value, sent):
        with StarClient(config) as client:
            result = client.add_labware_property("Carrier1", "Barcode", value)

        assert result.success is True
        venus.send_command.assert_awaited_once_with(
            category="Deck Layout",
            action_name="labware.addLabwareProperty",
            parameters={"labwareName": "Carrier1", "propertyName": "Barcode", "propertyValue": sent},
        )

    def test_case_of_the_property_name_is_kept(self, config, venus):
        with VantageClient(config) as client:
            client.add_labware_property("Carrier1", "CamelCase", "x")

        assert venus.send_command.await_args.kwargs["parameters"]["propertyName"] == "CamelCase"

    def test_value_that_is_not_json_is_refused_before_sending(self, config, venus):
        with StarClient(config) as client:
            for bad in (float("nan"), float("inf"), {1, 2}, object()):
                with pytest.raises(ValueError, match="not a valid JSON value"):
                    client.add_labware_property("Carrier1", "Bad", bad)

        venus.send_command.assert_not_awaited()

    def test_add_several_properties(self, config, venus):
        with StarClient(config) as client:
            results = client.add_labware_properties("Carrier1", {"Lot": "A1", "Slots": 5})

        assert len(results) == 2
        sent = [call.kwargs["parameters"] for call in venus.send_command.await_args_list]
        assert sent == [
            {"labwareName": "Carrier1", "propertyName": "Lot", "propertyValue": "A1"},
            {"labwareName": "Carrier1", "propertyName": "Slots", "propertyValue": "5"},
        ]


class TestGetLabwareProperties:
    def test_properties_are_returned_and_decoded(self, config, venus):
        venus.send_command.return_value = CommandResponse(
            return_status="Success",
            return_code=0,
            return_parameters={
                "message": "Labware is a template",
                "propertyCount": 5,
                "properties": {
                    "Lot": "A1",
                    "Slots": "5",
                    "Ready": "true",
                    "Meta": '{"a": [1, 2]}',
                    "Note": "not json {",
                },
            },
        )

        with StarClient(config) as client:
            result = client.get_labware_properties("Carrier1")

        assert [call.kwargs["action_name"] for call in venus.send_command.await_args_list] == [
            "labware.getLabwareProperties",
            "deck.getCurrentLayout",
        ]
        assert venus.send_command.await_args_list[0].kwargs["parameters"] == {"labwareName": "Carrier1"}
        rp = result.return_parameters
        assert rp.property_count == 5
        assert rp.properties["Lot"] == "A1"
        assert rp.decoded("Slots") == 5
        assert rp.decoded("Ready") is True
        assert rp.decoded("ready") is None
        assert rp.decoded("Meta") == {"a": [1, 2]}
        assert rp.decoded("Note") == "not json {"
        assert rp.decoded("Lot") == "A1"
        assert rp.decoded("Missing", "fallback") == "fallback"

    def test_labware_without_properties(self, config, venus):
        venus.send_command.return_value = CommandResponse(
            return_status="Success",
            return_code=0,
            return_parameters={"message": "Labware is a rack", "propertyCount": 0},
        )

        with VantageClient(config) as client:
            rp = client.get_labware_properties("Plate1").return_parameters

        assert rp.property_count == 0
        assert rp.properties == {}

    def test_layout_properties_are_merged_over_the_definition(self, config, venus):
        answers(
            venus,
            {"message": "Labware is a template", "propertyCount": 2, "properties": {"Width": 6, "Owner": "def"}},
            {"carrier1": [("owner", "Assay team"), ("Max Plates", "4")], "other": [("Width", "99")]},
        )

        with StarClient(config) as client:
            rp = client.get_labware_properties("Carrier1").return_parameters

        assert rp.properties == {"Width": 6, "Owner": "def", "owner": "Assay team", "Max Plates": "4"}
        assert rp.property_count == 4
        assert rp.decoded("Owner") == "def"
        assert rp.decoded("owner") == "Assay team"
        assert rp.decoded("Max Plates") == 4
        assert rp.decoded("max plates", "none") == "none"

    def test_layout_only_properties(self, config, venus):
        answers(venus, {"message": "Labware is a rack", "propertyCount": 0}, {"plate1": [("Contents", '["beads"]')]})

        with VantageClient(config) as client:
            rp = client.get_labware_properties("Plate1").return_parameters

        assert rp.property_count == 1
        assert rp.decoded("Contents") == ["beads"]

    def test_non_ascii_escapes_are_decoded(self, config, venus):
        answers(
            venus,
            {"message": "Labware is a template", "propertyCount": 1, "properties": {"Gr\\0xf6\\0xdfe": "\\0xb5l"}},
            {
                "carrier1": [
                    ("N\\0xe4me", "\\0xe4bcd \\0x80 \\0xe99f"),
                    ("nested", {"k \\0xe9": ["\\0xf6", 1]}),
                    ("as_text", '{"k \\0xe9": "\\0xf6"}'),
                    ("ascii", "a\\0x41b \\0x C:\\0xz"),
                ]
            },
        )

        with StarClient(config) as client:
            rp = client.get_labware_properties("Carrier1").return_parameters

        assert rp.properties == {
            "Größe": "µl",
            "Näme": "äbcd € é9f",
            "nested": {"k é": ["ö", 1]},
            "as_text": '{"k é": "ö"}',
            "ascii": "a\\0x41b \\0x C:\\0xz",
        }
        assert rp.decoded("as_text") == {"k é": "ö"}

