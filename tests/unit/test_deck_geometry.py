"""Coordinates from a deck layout, checked against values get_labware_coordinates returned."""

import pytest

from hamilton_venus.deck_geometry import coordinates_from_layout, covering_labware

PLATE = {"Rows": 8, "Columns": 12, "Dx": 9, "Dy": 9, "IX.Index": 1, "IX.Start": 0, "Options": 0, "BndryX": 14}
TROUGH = {"_items": [{"ID": 1, "X": 0, "Y": 0}, {"ID": 2, "X": 0, "Y": -9}, {"ID": 3, "X": 0, "Y": -41.5}],
          "IX.Index": 0, "IX.Start": 0, "Options": 0, "BndryX": 10}


def _layout(rack, *, x, y, z, kind, base, base_mm, angle=0, offset=0):
    holder = {"base": base, "file": ".\\lw.ctr", "offsetx": offset, "offsety": 0}
    placed = {"Id": "Lw", "Angle": angle, "ZTrans": z, "ZTransValue": kind,
              "TForm": [{"X": 1, "Y": 0}, {"X": 0, "Y": 1}, {"X": x, "Y": y}]}
    return {
        "Layout": {"dataDefs": [{"fields": {"Labware": [placed]}}]},
        "Racks": {"Lw": {"dataDefs": [{"fields": {**rack, "Cntr": [holder]}}]}},
        "Containers": {"lw": {"dataDefs": [{"fields": {"BaseMM": base_mm}}]}},
    }


@pytest.mark.parametrize(
    ("kind", "z", "base", "bottom"),
    [
        (1, 207.3, 2.2, 210.5),  # flat plate as added
        (0, 186.15, 0.6, 187.15),  # deep well plate as added
        (2, 208.9, 0.6, 208.9),  # deep well plate after a transport
    ],
)
def test_container_bottom_for_each_height_kind(kind, z, base, bottom):
    geometry = coordinates_from_layout(_layout(PLATE, x=995.5, y=434, z=z, kind=kind, base=base, base_mm=1), "lw")
    wells = {w.well: (w.x, w.y, w.z) for w in geometry.wells}
    assert wells["A1"] == (995.5, 434, bottom)
    assert wells["H12"] == (1094.5, 371, bottom)
    assert [w.well for w in geometry.wells[:2]] == ["A1", "B1"]
    assert geometry.origin.x == 981.5


def test_listed_positions():
    geometry = coordinates_from_layout(
        _layout(TROUGH, x=808.75, y=532.75, z=163.2, kind=1, base=0, base_mm=2), "LW"
    )
    assert [(w.well, w.y, w.z) for w in geometry.wells] == [
        ("1", 532.75, 165.2),
        ("2", 523.75, 165.2),
        ("3", 491.25, 165.2),
    ]


@pytest.mark.parametrize("change", [{"angle": 90}, {"offset": 1.0}, {"kind": 3}])
def test_cases_that_were_not_verified_are_left_to_venus(change):
    values = {"x": 0, "y": 0, "z": 0, "kind": 1, "base": 0, "base_mm": 0} | change
    assert coordinates_from_layout(_layout(PLATE, **values), "lw") is None


def test_labware_that_is_not_a_rack_is_left_to_venus():
    assert coordinates_from_layout(_layout(PLATE, x=0, y=0, z=0, kind=1, base=0, base_mm=0), "other") is None


TRACKING = {
    "CarrierTracking": {
        "car": {
            "description": "a plate carrier",
            "1": {"labware": [{"ID": "lidded", "lid": {"ID": "lidded_cover"}}]},
            "2": {"labware": [{"ID": "bottom"}, {"ID": "top"}]},
        },
        "tubes": {"type": "sample carrier"},
    }
}


@pytest.mark.parametrize(
    ("labware", "cover"),
    [("LIDDED", "lidded_cover"), ("bottom", "top"), ("top", ""), ("tubes", ""), ("elsewhere", None)],
)
def test_covering_labware(labware, cover):
    assert covering_labware(TRACKING, labware) == cover
