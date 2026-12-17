"""Unit tests for DeckCommandsMixin."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from hamilton_venus.config import SdkConfig
from hamilton_venus.exceptions import DeckPositionError, MethodError
from hamilton_venus.models import CommandResponse
from hamilton_venus.models.command_types import SavedDecksResponse
from hamilton_venus.star_client import StarClient
from tests.unit.test_layout_positions import binary_layout, labware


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
            return_value=CommandResponse(
                return_status="Success",
                return_code=0,
                return_parameters={},
            ),
        )
        venus_mock.get_file_asset = AsyncMock(return_value=b"")
        star.venus = venus_mock
        cls.return_value = star
        yield cls


def _save_decks(client, *names):
    """Make *names* the layouts deck_load finds saved."""
    response = SavedDecksResponse(return_status="Success", return_parameters={"savedDecks": list(names)})
    client.deck_get_saved = lambda: response


class TestDeckCommands:
    def test_deck_get_previous(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(
            return_value=CommandResponse(
                return_status="Success",
                return_code=0,
                return_parameters={"isAvailable": True},
            )
        )

        with StarClient(config) as client:
            result = client.deck_get_previous()

        assert result.success is True
        star.venus.send_command.assert_awaited_once_with(
            category="Deck Layout",
            action_name="deck.getPreviousDeck",
        )

    def test_deck_get_saved(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(
            return_value=CommandResponse(
                return_status="Success",
                return_code=0,
                return_parameters={"savedDecks": ["deck1", "deck2"]},
            )
        )

        with StarClient(config) as client:
            result = client.deck_get_saved()

        assert result.success is True
        assert result.return_parameters.saved_decks == ["deck1", "deck2"]

    def test_deck_load(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value

        with StarClient(config) as client:
            _save_decks(client, "My_Deck")
            result = client.deck_load(deck_name="my_deck")

        assert result.success is True
        star.venus.send_command.assert_awaited_once_with(
            category="Deck Layout",
            action_name="deck.loadDeck",
            parameters={"deck": "my_deck", "previous": False},
        )

    def test_deck_load_of_an_unknown_layout_is_refused(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value

        with StarClient(config) as client:
            _save_decks(client, "deck1")
            with pytest.raises(ValueError, match=r"No saved deck called 'nope'\. Saved decks: deck1"):
                client.deck_load("nope")

        star.venus.send_command.assert_not_awaited()

    def test_deck_load_previous_true(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value

        with StarClient(config) as client:
            result = client.deck_load(previous=True)

        assert result.success is True
        star.venus.send_command.assert_awaited_once_with(
            category="Deck Layout",
            action_name="deck.loadDeck",
            parameters={"previous": True},
        )

    def test_deck_save(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value

        with StarClient(config) as client:
            result = client.deck_save(deck_name="my_deck")

        assert result.success is True
        star.venus.send_command.assert_awaited_once_with(
            category="Deck Layout",
            action_name="deck.saveDeck",
            parameters={"name": "my_deck", "overwrite": False},
        )

    def test_deck_save_overwrite_true(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value

        with StarClient(config) as client:
            result = client.deck_save(deck_name="my_deck", overwrite=True)

        assert result.success is True
        star.venus.send_command.assert_awaited_once_with(
            category="Deck Layout",
            action_name="deck.saveDeck",
            parameters={"name": "my_deck", "overwrite": True},
        )

    def test_deck_delete_saved(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value

        with StarClient(config) as client:
            result = client.deck_delete_saved(deck_name="my_deck")

        assert result.success is True
        star.venus.send_command.assert_awaited_once_with(
            category="Deck Layout",
            action_name="deck.deleteSavedDeck",
            parameters={"name": "my_deck"},
        )

    def test_deck_import(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(
            return_value=CommandResponse(
                return_status="Success",
                return_code=0,
                return_parameters={
                    "carriersAdded": [
                        {
                            "labwareName": "Carrier_1",
                            "leftTrack": 10,
                            "x": 1.0,
                            "y": 2.0,
                            "z": 3.0,
                            "angle": 4.0,
                        }
                    ]
                },
            )
        )

        with StarClient(config) as client:
            result = client.deck_import(path="C:\\Layouts\\layout.lay")

        assert result.success is True
        assert result.return_parameters.carriers_added[0].labware_name == "Carrier_1"
        assert result.return_parameters.carriers_added[0].left_track == 10
        star.venus.send_command.assert_awaited_once_with(
            category="Deck Layout",
            action_name="deck.importDeck",
            parameters={"path": "C:\\Layouts\\layout.lay"},
        )

    def test_deck_get_rack_ids_from_deck(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(
            return_value=CommandResponse(
                return_status="Success",
                return_code=0,
                return_parameters={
                    "racksFound": {
                        "LiquidWaste_0001": {
                            "file": "C:\\Users\\User\\Documents\\LiquidWaste.rck",
                            "x": 1332,
                            "y": 341,
                            "z": 187,
                            "angle": 0,
                        },
                        "Ham_ComfortLid_Waste": {
                            "file": "C:\\Users\\User\\Documents\\Ham_1_NB_Lid_ODTC_V1.0.rck",
                            "x": 1415,
                            "y": 300,
                            "z": 265,
                            "angle": 180,
                        },
                    }
                },
            )
        )

        with StarClient(config) as client:
            result = client.deck_get_rack_ids_from_deck(
                path="C:\\Layouts\\layout.lay",
                carrier_filter=["SomeCarrier"],
                only_floating_racks=True,
            )

        assert result.success is True
        assert "LiquidWaste_0001" in result.return_parameters.racks_found
        rack_file = result.return_parameters.racks_found["LiquidWaste_0001"].file
        assert rack_file == "C:\\Users\\User\\Documents\\LiquidWaste.rck"
        assert result.return_parameters.racks_found["LiquidWaste_0001"].x == 1332
        assert "Ham_ComfortLid_Waste" in result.return_parameters.racks_found
        call_args = star.venus.send_command.call_args
        assert call_args.kwargs["action_name"] == "deck.getRackIdsFromDeck"
        assert call_args.kwargs["parameters"]["path"] == "C:\\Layouts\\layout.lay"
        assert call_args.kwargs["parameters"]["carrierFilter"] == ["SomeCarrier"]
        assert call_args.kwargs["parameters"]["onlyFloatingRacks"] is True

    def test_deck_get_rack_ids_from_deck_minimal(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(
            return_value=CommandResponse(
                return_status="Success",
                return_code=0,
                return_parameters={"racksFound": {}},
            )
        )

        with StarClient(config) as client:
            result = client.deck_get_rack_ids_from_deck(path="C:\\Layouts\\layout.lay")

        assert result.success is True
        assert len(result.return_parameters.racks_found) == 0
        call_args = star.venus.send_command.call_args
        assert call_args.kwargs["action_name"] == "deck.getRackIdsFromDeck"
        assert call_args.kwargs["parameters"]["path"] == "C:\\Layouts\\layout.lay"

    def test_deck_import_rack_as_site(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(
            return_value=CommandResponse(
                return_status="Success",
                return_code=0,
                return_parameters={"siteAdded": "plate sealer"},
            )
        )

        with StarClient(config) as client:
            result = client.deck_import_rack_as_site(
                path="C:\\Layouts\\layout.lay",
                target_labware_name="sealer",
                site_name="plate sealer",
            )

        assert result.success is True
        assert result.return_parameters.site_added == "plate sealer"
        call_args = star.venus.send_command.call_args
        assert call_args.kwargs["action_name"] == "deck.importRackAsSite"
        assert call_args.kwargs["parameters"]["path"] == "C:\\Layouts\\layout.lay"
        assert call_args.kwargs["parameters"]["targetLabwareName"] == "sealer"
        assert call_args.kwargs["parameters"]["siteName"] == "plate sealer"

    def test_deck_import_rack_as_site_minimal(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(
            return_value=CommandResponse(
                return_status="Success",
                return_code=0,
                return_parameters={"siteAdded": "sealer"},
            )
        )

        with StarClient(config) as client:
            result = client.deck_import_rack_as_site(
                path="C:\\Layouts\\layout.lay",
                target_labware_name="sealer",
            )

        assert result.success is True
        assert result.return_parameters.site_added == "sealer"
        call_args = star.venus.send_command.call_args
        assert call_args.kwargs["action_name"] == "deck.importRackAsSite"
        assert call_args.kwargs["parameters"]["path"] == "C:\\Layouts\\layout.lay"
        assert call_args.kwargs["parameters"]["targetLabwareName"] == "sealer"
        assert "siteName" not in call_args.kwargs["parameters"]


def _imported(*carriers: str) -> CommandResponse:
    return CommandResponse(
        return_status="Success",
        return_code=0,
        return_parameters={"carriersAdded": [{"labwareName": name.lower(), "leftTrack": 1} for name in carriers]},
    )


_LAYOUT = binary_layout(
    {
        ("DECKLAY", "ML_STAR"): labware(
            ("PLT_CAR_L5MD_A00_0001", "default", "6T-29"),
            ("FRAG_96_1", "PLT_CAR_L5MD_A00_0001", "4"),
            ("IN_96", "PLT_CAR_L5MD_A00_0001", "1"),
            ("ELSEWHERE", "NOT_IMPORTED_0001", "1"),
        )
    }
)


class TestDeckPositions:
    """deck_import keeps the positions the layout names; get_deck_position looks them up."""

    def test_a_position_resolves_to_its_carrier_and_site(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(return_value=_imported("PLT_CAR_L5MD_A00_0001"))
        star.venus.get_file_asset = AsyncMock(return_value=_LAYOUT)

        with StarClient(config) as client:
            client.deck_import(path=r"C:\Layouts\deck.lay")
            position = client.get_deck_position("Frag_96_1")
            names = set(client.get_deck_positions())

        star.venus.get_file_asset.assert_awaited_once_with(r"C:\Layouts\deck.lay", asset_type="lay")
        assert (position.carrier, position.site) == ("plt_car_l5md_a00_0001", "4")
        assert names == {"plt_car_l5md_a00_0001_4", "plt_car_l5md_a00_0001_1"}
        assert position.name == "plt_car_l5md_a00_0001_4"
        assert position.labware == ("FRAG_96_1",)

    def test_a_stack_is_one_position_listing_its_labware_top_first(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(return_value=_imported("PLT_CAR_L5MD_A00_0001"))
        stack = binary_layout(
            {
                ("DECKLAY", "ML_STAR"): labware(
                    ("PLT_CAR_L5MD_A00_0001", "default", "6T-29"),
                    ("BOTTOM", "PLT_CAR_L5MD_A00_0001", "2"),
                    ("MIDDLE", "PLT_CAR_L5MD_A00_0001", "2"),
                    ("TOP", "PLT_CAR_L5MD_A00_0001", "2"),
                )
            }
        )
        star.venus.get_file_asset = AsyncMock(return_value=stack)

        with StarClient(config) as client:
            client.deck_import(path="deck.lay")
            positions = client.get_deck_positions()

        assert list(positions) == ["plt_car_l5md_a00_0001_2"]
        assert positions["plt_car_l5md_a00_0001_2"].labware == ("TOP", "MIDDLE", "BOTTOM")

    def test_a_position_can_be_renamed(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(return_value=_imported("PLT_CAR_L5MD_A00_0001"))
        star.venus.get_file_asset = AsyncMock(return_value=_LAYOUT)

        with StarClient(config) as client:
            client.deck_import(path="deck.lay")
            renamed = client.set_deck_position_name("FRAG_96_1", "Output")
            assert renamed.name == "Output"
            assert (client.get_deck_position("output").carrier, client.get_deck_position("OUTPUT").site) == (
                "plt_car_l5md_a00_0001",
                "4",
            )
            assert "Output" in client.get_deck_positions()
            with pytest.raises(DeckPositionError, match="no deck position"):
                client.get_deck_position("plt_car_l5md_a00_0001_4")
            # the layout's labware ID still finds it
            assert client.get_deck_position("frag_96_1").name == "Output"

    def test_a_position_name_must_be_new_and_not_empty(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(return_value=_imported("PLT_CAR_L5MD_A00_0001"))
        star.venus.get_file_asset = AsyncMock(return_value=_LAYOUT)

        with StarClient(config) as client:
            client.deck_import(path="deck.lay")
            with pytest.raises(DeckPositionError, match="already used"):
                client.set_deck_position_name("FRAG_96_1", "PLT_CAR_L5MD_A00_0001_1")
            with pytest.raises(DeckPositionError, match="empty"):
                client.set_deck_position_name("FRAG_96_1", "  ")
            with pytest.raises(DeckPositionError, match="no deck position"):
                client.set_deck_position_name("NOPE", "X")
            client.set_deck_position_name("FRAG_96_1", "frag_96_1")  # same name, other case, is fine

    def test_a_position_on_a_carrier_the_import_did_not_place_is_unknown(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(return_value=_imported("PLT_CAR_L5MD_A00_0001"))
        star.venus.get_file_asset = AsyncMock(return_value=_LAYOUT)

        with StarClient(config) as client:
            client.deck_import(path="deck.lay")
            with pytest.raises(DeckPositionError, match="it names plt_car_l5md_a00_0001_1, plt_car_l5md_a00_0001_4"):
                client.get_deck_position("ELSEWHERE")

    def test_an_unreadable_layout_still_imports_and_the_lookup_says_why(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(return_value=_imported("PLT_CAR_L5MD_A00_0001"))
        star.venus.get_file_asset = AsyncMock(return_value=_LAYOUT[:40])

        with StarClient(config) as client:
            result = client.deck_import(path="deck.lay")
            with pytest.raises(DeckPositionError, match="could not be read"):
                client.get_deck_position("FRAG_96_1")

        assert result.success is True

    def test_a_layout_that_cannot_be_fetched_still_imports_and_the_lookup_says_why(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(return_value=_imported("PLT_CAR_L5MD_A00_0001"))
        star.venus.get_file_asset = AsyncMock(side_effect=MethodError("GetFileAsset failed (HTTP 404)"))

        with StarClient(config) as client:
            result = client.deck_import(path=r"C:\Layouts\gone.lay")
            with pytest.raises(DeckPositionError, match=r"gone\.lay.*HTTP 404"):
                client.get_deck_position("FRAG_96_1")
            assert client.get_deck_positions() == {}

        assert result.success is True
        assert result.return_parameters.carriers_added[0].labware_name == "plt_car_l5md_a00_0001"

    def test_without_an_import_there_are_no_positions(self, config, mock_async_star_class):
        with StarClient(config) as client:
            with pytest.raises(DeckPositionError, match="no layout naming positions was imported"):
                client.get_deck_position("FRAG_96_1")
            assert client.get_deck_positions() == {}

    def test_deck_load_forgets_the_imported_positions(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(return_value=_imported("PLT_CAR_L5MD_A00_0001"))
        star.venus.get_file_asset = AsyncMock(return_value=_LAYOUT)

        with StarClient(config) as client:
            client.deck_import(path="deck.lay")
            _save_decks(client, "saved")
            client.deck_load(deck_name="saved")
            with pytest.raises(DeckPositionError, match="no layout naming positions"):
                client.get_deck_position("FRAG_96_1")


class TestSavedLayoutJson:
    def test_deck_get_saved_layout_sends_layout_name_and_returns_sections(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(
            return_value=CommandResponse(
                return_status="Success",
                return_code=0,
                return_parameters={"Layout": {"a": 1}, "Carriers": {"c": 2}},
            )
        )

        with StarClient(config) as client:
            layout = client.deck_get_saved_layout("my_deck")

        assert layout["Layout"] == {"a": 1}
        assert layout["Carriers"] == {"c": 2}
        star.venus.send_command.assert_awaited_once_with(
            category="Deck Layout",
            action_name="deck.getSavedDeck",
            parameters={"layoutName": "my_deck"},
        )

    def test_deck_set_saved_layout_puts_sections_beside_the_name(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value

        with StarClient(config) as client:
            result = client.deck_set_saved_layout(
                "my_deck", {"Layout": {"a": 1}, "Racks": {"r": 2}}, overwrite=True
            )

        assert result.success is True
        star.venus.send_command.assert_awaited_once_with(
            category="Deck Layout",
            action_name="deck.setSavedDeck",
            parameters={"LayoutName": "my_deck", "overwrite": True, "Layout": {"a": 1}, "Racks": {"r": 2}},
        )


class TestSetSavedLayoutNeedsALayout:
    @pytest.mark.parametrize("layout", [{}, {"Layout": {}}, {"Carriers": {"c": {}}}])
    def test_a_missing_or_empty_layout_section_is_refused_before_sending(self, config, mock_async_star_class, layout):
        star = mock_async_star_class.return_value

        with StarClient(config) as client, pytest.raises(ValueError, match="'Layout' section"):
            client.deck_set_saved_layout("my_deck", layout)

        star.venus.send_command.assert_not_awaited()


class TestPositionsAfterDeckLoad:
    def test_positions_are_read_from_the_saved_layout_after_deck_load(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(
            return_value=CommandResponse(
                return_status="Success",
                return_code=0,
                return_parameters={"CarrierTracking": {"plate_carrier": {"2": {"labware": [{"ID": "P1"}]}}}},
            )
        )

        with StarClient(config) as client:
            _save_decks(client, "my_deck")
            client.deck_load("my_deck")
            position = client.get_deck_position("p1")

        assert (position.carrier, position.site) == ("plate_carrier", "2")
        assert star.venus.send_command.await_args_list[-1].kwargs["action_name"] == "deck.getSavedDeck"


class TestCurrentLayout:
    @staticmethod
    def _current(tracking):
        return CommandResponse(return_status="Success", return_code=0, return_parameters={"CarrierTracking": tracking})

    def test_deck_get_current_layout_sends_no_parameters(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(
            return_value=CommandResponse(return_status="Success", return_code=0, return_parameters={"Layout": {"a": 1}})
        )

        with StarClient(config) as client:
            layout = client.deck_get_current_layout()

        assert layout["Layout"] == {"a": 1}
        star.venus.send_command.assert_awaited_once_with(
            category="Deck Layout", action_name="deck.getCurrentLayout", parameters={}
        )

    def test_a_deck_built_in_the_script_has_positions_from_the_current_layout(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(
            return_value=self._current({"plate_carrier": {"1": {"labware": [{"ID": "P1"}]}}})
        )

        with StarClient(config) as client:
            positions = client.get_deck_positions()

        assert list(positions) == ["plate_carrier_1"]
        assert star.venus.send_command.await_args_list[-1].kwargs["action_name"] == "deck.getCurrentLayout"

    def test_an_empty_site_is_a_position(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(
            return_value=self._current({"plate_carrier": {"1": {"labware": [{"ID": "P1"}]}, "2": {"labware": []}}})
        )

        with StarClient(config) as client:
            positions = client.get_deck_positions()

        assert list(positions) == ["plate_carrier_1", "plate_carrier_2"]
        assert positions["plate_carrier_2"].labware == ()
        assert client.get_deck_position("plate_carrier_2").site == "2"

    def test_refresh_picks_up_new_sites_and_keeps_custom_names(self, config, mock_async_star_class):
        star = mock_async_star_class.return_value
        first = self._current({"plate_carrier": {"1": {"labware": [{"ID": "P1"}]}}})
        second = self._current(
            {"plate_carrier": {"1": {"labware": [{"ID": "P1"}]}, "2": {"labware": [{"ID": "P2"}]}}}
        )
        star.venus.send_command = AsyncMock(side_effect=[first, second])

        with StarClient(config) as client:
            client.get_deck_positions()
            client.set_deck_position_name("plate_carrier_1", "Source")
            positions = client.refresh_deck_positions()

        assert list(positions) == ["Source", "plate_carrier_2"]  # P2 sits on the second site

    def test_without_a_connection_there_are_simply_no_positions(self, config, mock_async_star_class):
        from hamilton_venus.exceptions import VenusError

        star = mock_async_star_class.return_value
        star.venus.send_command = AsyncMock(side_effect=VenusError("not connected"))

        with StarClient(config) as client:
            assert client.get_deck_positions() == {}


class TestClientBaseUrlParameter:
    def test_base_url_sets_the_clients_config(self, config, mock_async_star_class):
        from hamilton_venus.vantage_client import VantageClient

        star = StarClient(config, base_url="192.168.86.35")
        vantage = VantageClient(config, base_url="http://10.0.0.5:42401")

        assert star._config.base_url == "http://192.168.86.35:42400"
        assert vantage._config.base_url == "http://10.0.0.5:42401"
        assert config.base_url != star._config.base_url  # the shared config is not changed

    def test_default_keeps_the_configured_url(self, config, mock_async_star_class):
        assert StarClient(config)._config.base_url == config.base_url
