"""Unit tests for reading deck positions out of a .lay layout's bytes."""

from __future__ import annotations

import struct

import pytest

from hamilton_venus.exceptions import DeckPositionError
from hamilton_venus.layout_positions import DeckPosition, parse_layout_positions, positions_from_entries

Sections = dict[tuple[str, str], dict[str, str]]

_FOOTER = b"\r\n* $$author=test$$valid=0$$time=2026-11-18 10:00$$checksum=00000000$$length=098$$\r\n"


def labware(*entries: tuple[str, str, str]) -> dict[str, str]:
    """``Labware.N.Id / Template / SiteId`` variables for each (id, template, site), from 1."""
    variables: dict[str, str] = {}
    for index, (name, template, site) in enumerate(entries, start=1):
        variables[f"Labware.{index}.Id"] = name
        variables[f"Labware.{index}.Template"] = template
        variables[f"Labware.{index}.SiteId"] = site
    return variables


DECK = labware(
    ("PLT_CAR_L5MD_A00_0001", "default", "6T-29"),
    ("IN_96", "PLT_CAR_L5MD_A00_0001", "1"),
    ("FRAG_96_1", "PLT_CAR_L5MD_A00_0001", "4"),
    ("COREGripTool_OnWaste_1000ul_0001", "default", ""),
    ("SOURCE_384", "PLT_CAR_L5MD_A00_0002", "2"),
)


#: ML_STAR_COVER: the lid on DECK's ``FRAG_96_1`` (index 3), plus one at index 9, which places nothing.
COVER = {
    "Labware.3.Id": "COLD_lid",
    "Labware.3.File": "GREINER\\Gre_384_Sq.lid",
    "Labware.3.Clsid": "{6C7C9DC8-0000-0000-0000-000000000000}",
    "Labware.3.TForm.3.X": "0.0",
    "Labware.3.ZTrans": "12.5",
    "Labware.9.Id": "ORPHAN_lid",
    "Labware.9.File": "GREINER\\orphan.lid",
}


def cstring(value: str) -> bytes:
    """An MFC CArchive CString: u8 length, 0xFF + u16 length, or 0xFF 0xFFFF + u32 length."""
    raw = value.encode("cp1252")
    if len(raw) < 0xFF:
        return bytes([len(raw)]) + raw
    if len(raw) < 0xFFFF:
        return b"\xff" + struct.pack("<H", len(raw)) + raw
    return b"\xff\xff\xff" + struct.pack("<I", len(raw)) + raw


def binary_layout(sections: Sections, lists: dict[tuple[str, str], list[str]] | None = None) -> bytes:
    """A binary HxCfgFile holding *sections* (and list sections), with a footer."""
    out = struct.pack("<HHI", 3, 1, len(sections))
    for (name, instance), values in sections.items():
        out += cstring(f"{name},{instance}") + struct.pack("<HI", 4, len(values))
        for key, value in values.items():
            out += cstring(key) + cstring(value)
    lists = lists or {}
    out += struct.pack("<I", len(lists))
    for (name, instance), items in lists.items():
        out += cstring(f"{name},{instance}") + struct.pack("<HI", 1, len(items))
        out += b"".join(cstring(item) for item in items)
    return out + _FOOTER


def text_layout(sections: Sections) -> bytes:
    """A text HxCfgFile holding *sections*."""
    lines = ["HxCfgFile,3;", "", "ConfigIsValid,Y;", ""]
    for (name, instance), values in sections.items():
        lines += [f"DataDef,{name},4,{instance},", "{"]
        for key, value in values.items():
            escaped = value.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'{key}, "{escaped}",')
        lines += ["};", ""]
    return ("\r\n".join(lines)).encode("cp1252") + _FOOTER


class TestPositionsFromEntries:
    def test_labware_on_a_carrier_site_is_a_position_keyed_case_insensitively(self):
        positions = positions_from_entries(DECK.get)

        assert positions["frag_96_1"] == DeckPosition(name="FRAG_96_1", carrier="plt_car_l5md_a00_0001", site="4")
        assert positions["in_96"].site == "1"
        assert positions["source_384"].carrier == "plt_car_l5md_a00_0002"

    def test_carriers_and_labware_on_the_deck_are_not_positions(self):
        positions = positions_from_entries(DECK.get)

        assert "plt_car_l5md_a00_0001" not in positions
        assert "coregriptool_onwaste_1000ul_0001" not in positions
        assert len(positions) == 3

    def test_entries_end_at_the_first_missing_id(self):
        variables = labware(("A", "CAR", "1"), ("B", "CAR", "2"))
        variables["Labware.4.Id"] = "D"
        variables["Labware.4.Template"] = "CAR"
        variables["Labware.4.SiteId"] = "4"

        assert set(positions_from_entries(variables.get)) == {"a", "b"}


    def test_a_position_takes_the_cover_entry_at_its_index(self):
        covered = dict(DECK, **{"Labware.3.IsCovered": "1"})

        positions = positions_from_entries(covered.get, COVER.get)

        assert positions["frag_96_1"].lid_name == "COLD_lid"
        assert positions["frag_96_1"].lid_file == "GREINER\\Gre_384_Sq.lid"
        assert positions["in_96"].lid_name is None
        assert positions["in_96"].lid_file is None

    def test_without_a_cover_lookup_no_position_has_a_lid(self):
        positions = positions_from_entries(DECK.get)

        assert all(p.lid_name is None and p.lid_file is None for p in positions.values())

    def test_a_position_constructed_positionally_has_no_lid(self):
        position = DeckPosition("A", "car", "1")

        assert (position.lid_name, position.lid_file, position.file) == (None, None, None)

    def test_a_position_carries_its_labware_file(self):
        variables = dict(DECK, **{"Labware.3.File": " CORNING-COSTAR\\Cos_96_PCR.rck ", "Labware.5.File": ""})

        positions = positions_from_entries(variables.get)

        assert positions["frag_96_1"].file == "CORNING-COSTAR\\Cos_96_PCR.rck"
        assert positions["source_384"].file is None
        assert positions["in_96"].file is None


@pytest.mark.parametrize("encode", [binary_layout, text_layout], ids=["binary", "text"])
class TestParseLayoutPositions:
    def test_reads_the_deck_layout_definition(self, encode):
        data = encode({("DEVICE", "ML_STAR"): {"Name": "x"}, ("DECKLAY", "ML_STAR"): DECK})

        positions = parse_layout_positions(data)

        assert positions["frag_96_1"] == DeckPosition(name="FRAG_96_1", carrier="plt_car_l5md_a00_0001", site="4")
        assert set(positions) == {"in_96", "frag_96_1", "source_384"}

    def test_skips_a_layout_definition_that_places_no_labware(self, encode):
        data = encode({("DECKLAY", "ML_STAR_COVER"): {"Deck": "cover.dck"}, ("DECKLAY", "ML_STAR"): DECK})

        assert "frag_96_1" in parse_layout_positions(data)

    def test_a_covered_position_reports_its_cover_lid(self, encode):
        deck = dict(DECK, **{"Labware.3.IsCovered": "1"})
        data = encode({("DECKLAY", "ML_STAR"): deck, ("DECKLAY", "ML_STAR_COVER"): COVER})

        positions = parse_layout_positions(data)

        assert positions["frag_96_1"] == DeckPosition(
            name="FRAG_96_1",
            carrier="plt_car_l5md_a00_0001",
            site="4",
            lid_name="COLD_lid",
            lid_file="GREINER\\Gre_384_Sq.lid",
        )

    def test_an_uncovered_position_has_no_lid(self, encode):
        data = encode({("DECKLAY", "ML_STAR"): DECK, ("DECKLAY", "ML_STAR_COVER"): COVER})

        positions = parse_layout_positions(data)

        assert (positions["in_96"].lid_name, positions["in_96"].lid_file) == (None, None)
        assert positions["source_384"].lid_name is None

    def test_a_cover_entry_at_an_index_with_no_position_is_ignored(self, encode):
        data = encode({("DECKLAY", "ML_STAR"): DECK, ("DECKLAY", "ML_STAR_COVER"): COVER})

        positions = parse_layout_positions(data)

        assert set(positions) == {"in_96", "frag_96_1", "source_384"}
        assert "ORPHAN_lid" not in {p.lid_name for p in positions.values()}

    def test_a_position_reports_its_labware_file(self, encode):
        deck = dict(DECK, **{"Labware.2.File": "GREINER\\Gre_384_Sq.rck"})

        positions = parse_layout_positions(encode({("DECKLAY", "ML_STAR"): deck}))

        assert positions["in_96"].file == "GREINER\\Gre_384_Sq.rck"
        assert positions["frag_96_1"].file is None

    def test_a_layout_without_a_cover_definition_has_no_lids(self, encode):
        positions = parse_layout_positions(encode({("DECKLAY", "ML_STAR"): DECK}))

        assert set(positions) == {"in_96", "frag_96_1", "source_384"}
        assert all(p.lid_name is None and p.lid_file is None for p in positions.values())

    def test_the_cover_is_matched_to_the_deck_instance_case_insensitively(self, encode):
        data = encode({("DECKLAY", "ml_star_Cover"): COVER, ("DECKLAY", "ML_STAR"): DECK})

        assert parse_layout_positions(data)["frag_96_1"].lid_name == "COLD_lid"

    def test_a_cover_definition_is_never_taken_for_the_deck(self, encode):
        cover_first = {
            ("DECKLAY", "ML_STAR_COVER"): labware(("LID_ONLY", "CAR_0001", "1")),
            ("DECKLAY", "ML_STAR"): DECK,
        }

        positions = parse_layout_positions(encode(cover_first))

        assert "lid_only" not in positions
        assert "frag_96_1" in positions

    def test_another_instruments_cover_is_not_used(self, encode):
        data = encode({("DECKLAY", "ML_STAR"): DECK, ("DECKLAY", "OTHER_COVER"): COVER})

        assert parse_layout_positions(data)["frag_96_1"].lid_name is None

    def test_a_file_without_a_deck_layout_is_refused(self, encode):
        with pytest.raises(DeckPositionError, match="not a deck layout"):
            parse_layout_positions(encode({("Simulator", "default"): {"Mode": "1"}}))

    def test_a_long_value_is_read_whole(self, encode):
        long_name = "P" * 300
        data = encode({("DECKLAY", "ML_STAR"): labware((long_name, "CAR_0001", "1"))})

        assert parse_layout_positions(data)[long_name.casefold()].name == long_name


class TestBinaryLayout:
    def test_list_sections_are_read_past_to_the_footer(self):
        data = binary_layout({("DECKLAY", "ML_STAR"): DECK}, {("Labware", "seq"): ["a", "b", "c"]})

        assert "frag_96_1" in parse_layout_positions(data)

    def test_a_long_string_uses_the_two_byte_length(self):
        assert cstring("x" * 255)[:3] == b"\xff\xff\x00"

    def test_a_truncated_layout_is_refused(self):
        data = binary_layout({("DECKLAY", "ML_STAR"): DECK})
        truncated = data[: len(data) - len(_FOOTER) - 10]

        with pytest.raises(DeckPositionError, match="could not be read"):
            parse_layout_positions(truncated)

    def test_trailing_data_instead_of_the_footer_is_refused(self):
        data = binary_layout({("DECKLAY", "ML_STAR"): DECK})
        garbage = data[: len(data) - len(_FOOTER)] + b"\x05junk!" + _FOOTER

        with pytest.raises(DeckPositionError, match="could not be read"):
            parse_layout_positions(garbage)

    def test_a_missing_footer_is_refused(self):
        data = binary_layout({("DECKLAY", "ML_STAR"): DECK})

        with pytest.raises(DeckPositionError, match="could not be read"):
            parse_layout_positions(data[: len(data) - len(_FOOTER)])


class TestTextLayout:
    def test_escaped_values_are_unescaped(self):
        data = text_layout({("DECKLAY", "ML_STAR"): labware(('A "quoted" \\ name', "CAR_0001", "1"))})

        assert [p.name for p in parse_layout_positions(data).values()] == ['A "quoted" \\ name']

    def test_an_unclosed_definition_is_refused(self):
        data = text_layout({("DECKLAY", "ML_STAR"): DECK}).split(b"};")[0]

        with pytest.raises(DeckPositionError, match="could not be read"):
            parse_layout_positions(data)


@pytest.mark.parametrize("data", [b"", b"PK\x03\x04zip", b"<?xml version='1.0'?>", b"\x03"])
def test_a_file_that_is_not_a_layout_is_refused(data):
    with pytest.raises(DeckPositionError):
        parse_layout_positions(data)


class TestPositionsFromSavedLayout:
    def test_labware_on_carrier_sites_are_positions(self):
        from hamilton_venus.layout_positions import positions_from_saved_layout

        layout = {
            "CarrierTracking": {
                "Plate_Carrier": {
                    "description": "x",
                    "track": 16,
                    "1": {"labware": [{"ID": "source_plate", "type": "plate"}]},
                    "2": {"labware": []},
                    "3": {"labware": [{"ID": "tip_a"}, {"ID": "tip_b"}]},
                }
            },
            "Lids": {"source_plate": {}},
        }

        positions = positions_from_saved_layout(layout)

        assert {k for k, p in positions.items() if p.name} == {"source_plate", "tip_a", "tip_b"}
        # the empty site 2 is a position too, with no labware name
        assert [(p.carrier, p.site) for p in positions.values() if not p.name] == [("plate_carrier", "2")]
        assert positions["source_plate"].carrier == "plate_carrier"
        assert positions["source_plate"].site == "1"
        assert positions["source_plate"].lid_name == "source_plate"
        assert positions["tip_b"].site == "3"
        assert positions["tip_b"].lid_name is None

    def test_empty_layout_has_no_positions(self):
        from hamilton_venus.layout_positions import positions_from_saved_layout

        assert positions_from_saved_layout({}) == {}
