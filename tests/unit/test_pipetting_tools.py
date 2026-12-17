"""Fixed-height firmware commands, well volumes and channel tools against a fake instrument."""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

import pytest

from hamilton_venus import FirmwareError, well_volume
from hamilton_venus.firmware import commands as fw
from hamilton_venus.firmware.encoding import units
from hamilton_venus.firmware.reply import error_code
from hamilton_venus.mixins.channel_tools_commands import ChannelToolsCommandsMixin, travel_lanes
from hamilton_venus.mixins.pipetting_tools_commands import PipettingToolsCommandsMixin, _head_target, correct_volume
from hamilton_venus.models.labware_definition import LabwareDefinition, V1ContainerDefinition
from hamilton_venus.models.position import LabwareLayoutSpec

_CONTAINER = {
    "openingDimensions": {"shape": "circle", "diameter": 6.9},
    "totalDepth": 11.0,
    "volumeModel": {"segments": [{"type": "cylinder", "height": 11.0, "diameter": 6.9}]},
}
_DEFINITION = LabwareDefinition.model_validate(
    {"containerGrids": {"g": {"rows": 8, "columns": 12, "containerDefinition": _CONTAINER}}}
)


def _ns(**values: Any) -> SimpleNamespace:
    return SimpleNamespace(**values)


def _reply(**values: Any) -> SimpleNamespace:
    return _ns(return_parameters=_ns(**values))


def _channel_info(count: int, channel_type: str) -> SimpleNamespace:
    return _ns(
        total=count,
        raster=9,
        type=channel_type,
        max_y=[600.0 - 9 * i for i in range(count)],
        min_y=[6.0 + 9 * (count - 1 - i) for i in range(count)],
    )


def _arm(arm_id: int, channel_type: str = "Legacy") -> SimpleNamespace:
    return _ns(
        arm_id=arm_id,
        channels_1_ml=_channel_info(8, channel_type),
        channels_5_ml=None,
        mph96=None,
        x_min=0.0,
        x_max=1000.0,
    )


class _Star(PipettingToolsCommandsMixin, ChannelToolsCommandsMixin):
    def __init__(self, *, channel_type: str = "Legacy", second_arm: bool = False, fw_reply: str = "C0ASid1er00/00"):
        self.left = _arm(1, channel_type)
        self.right = _arm(2, channel_type) if second_arm else None
        self.fw_reply = fw_reply
        self.calls: list[tuple[str, Any]] = []
        self.tips = True
        self.covered_by = ""
        self.right_x = 1200.0

    def instrument_get_configuration(self):
        return _ns(return_parameters=_ns(left_arm=self.left, right_arm=self.right))

    def get_labware_spec(self, labware_id):
        return LabwareLayoutSpec.from_definition(_DEFINITION)

    def get_labware_coordinates(self, labware_name):
        wells = [
            _ns(well=f"{row}{col}", x=100.0 + 9 * (col - 1), y=400.0 - 9 * r, z=186.0)
            for col in (1, 2)
            for r, row in enumerate("ABCDEFGH")
        ]
        return _reply(wells=wells, origin=_ns(x=90.0))

    def labware_get_params_from_id(self, labware_name):
        return _reply(to_labware_definition=lambda: _DEFINITION)

    def get_liquid_class(self, name):
        step = _ns(
            flow_rate=100.0, mix_flow_rate=120.0, air_transport_volume=5.0, blow_out_volume=30.0,
            swap_speed=4.0, settling_time=0.5, stop_flow_rate=50.0, stop_back_volume=0.0,
        )  # fmt: skip
        curve = [_ns(targeted_volume=v, corrected_volume=v * 1.1) for v in (0.0, 1000.0)]
        properties = _ns(aspirate=step, dispense=step, correction=curve)
        return _reply(definition=_ns(pipetting_properties=properties, internal=_ns(dispense_mode=3)))

    def get_status(self):
        status = [_ns(channel=n, x=0.0, y=0.0, z=245.0, tip_loaded=int(self.tips)) for n in range(1, 9)]
        return _reply(channel_status=status)

    def get_labware_location(self, labware_name):
        return _reply(carrier="car", site="1")

    def get_top_labware(self, carrier, site):
        return _reply(labware_id=self.covered_by or "Plate")

    def core_transport_is_holding_labware(self):
        return _reply(is_holding_labware=False)

    iswap_is_holding_labware = core_transport_is_holding_labware

    def pip_arm_park_right(self, arm_id):
        self.calls.append(("park_right", arm_id))

    def pip_arm_get_x_position(self, arm_id):
        return _ns(return_parameters={"x": self.right_x})

    def firmware_command(self, command, parameters="", *, safety_bypass_token):
        self.calls.append((command, parameters))
        return _reply(return_value=self.fw_reply)

    def move_axis(self, channels, *, x=None, y=None, z=None):
        self.calls.append(("move", (list(channels), x, y, z)))

    def get_labware_details(self, labware):
        return _reply(labware=[])


def _sent(client: _Star) -> list[tuple[str, str]]:
    return [call for call in client.calls if call[0] not in ("park_right", "move")]


def test_star_aspirate_parameters():
    star = _Star()
    result = star.aspirate_stay_low("Plate@A1:B1", 100.0, 2.0, "water", end_position="pipetting_height")

    ((command, parameters),) = _sent(star)
    assert command == "C0AS"
    assert result.steps[0].channels == [1, 2]
    assert parameters == (
        "at2&tm1 1 0 0 0 0 0 0"
        "xp01000 01000 00000 00000 00000 00000 00000 00000"
        "yp4000 3910 0000 0000 0000 0000 0000 0000"
        "th2450te1880lp2450&"
        "zl1880 1880 0000 0000 0000 0000 0000 0000"
        "po0050 0050 0000 0000 0000 0000 0000 0000"
        "zx1860&ip0000&"
        "fp0000 0000 0000 0000 0000 0000 0000 0000"
        "av01100&as1000&ta050&ba0300&oa000&lm0&ll1&de0040&wt05&mv00000&mc00&mp000&ms1200&mh0000&"
        "gi000&gj0gk0"
    )


def test_vantage_uses_arm_and_vantage_precision():
    class VantageLike(_Star):
        pass

    client = VantageLike()
    client.aspirate_stay_low("Plate@A1", 100.0, 2.0, "water")
    ((command, parameters),) = _sent(client)
    assert command == "A1PMDA"
    assert "th2450&te2450&" in parameters
    assert "av011000&" in parameters
    assert "ba003000&" in parameters
    assert "la0&lb0&lc0&" in parameters


def test_vantage_fluid_motion_uses_nm():
    class VantageLike(_Star):
        pass

    client = VantageLike(channel_type="Fluid Motion")
    client.dispense_stay_low("Plate@A1", 100.0, 2.0, "water")
    assert _sent(client)[0][0] == "A1NMDD"


@pytest.mark.parametrize(
    ("instrument", "channel_type", "node", "expected"),
    [
        ("STAR", "Fluid Motion", "PM", "C0"),
        ("STAR", "Legacy", "PX", "PX"),
        ("Vantage", "Legacy", "PM", "A2PM"),
        ("Vantage", "Fluid Motion", "PM", "A2NM"),
        ("Vantage", "Fluid Motion", "PX", "A2NX"),
        ("Vantage", "Fluid Motion", "P1", "A2N1"),
    ],
)
def test_channel_module(instrument, channel_type, node, expected):
    assert fw.channel_module(instrument, 2, channel_type, node) == expected


def test_mix_aspirates_nothing():
    star = _Star()
    star.mix("Plate@A1", 50.0, 5, 2.0, "water")
    parameters = _sent(star)[0][1]
    assert "av00000&" in parameters
    assert "mv00550&mc05&" in parameters


def test_columns_are_separate_steps():
    star = _Star()
    assert len(star.aspirate_stay_low("Plate@col:1,2", 10.0, 2.0, "water").steps) == 2


def test_second_arm_is_parked_before_firmware_movement():
    star = _Star(second_arm=True)
    star.aspirate_stay_low("Plate@A1", 10.0, 2.0, "water")
    assert star.calls[0] == ("park_right", 2)


def test_second_arm_in_the_way_stops_the_command():
    star = _Star(second_arm=True)
    star.right_x = 50.0
    with pytest.raises(RuntimeError, match="in the path"):
        star.aspirate_stay_low("Plate@A1", 10.0, 2.0, "water")
    assert not _sent(star)


def test_firmware_error_raises_and_resets_after_31():
    star = _Star(fw_reply="C0ASid1er31/00")
    with pytest.raises(FirmwareError, match="31"):
        star.aspirate_stay_low("Plate@A1", 10.0, 2.0, "water")
    assert [command for command, _ in _sent(star)] == ["C0AS", "C0VP"]


@pytest.mark.parametrize(
    ("attribute", "value", "match"), [("tips", False, "no tips"), ("covered_by", "lid", "covered")]
)
def test_refuses_to_move(attribute, value, match):
    star = _Star()
    setattr(star, attribute, value)
    with pytest.raises(ValueError, match=match):
        star.aspirate_stay_low("Plate@A1", 10.0, 2.0, "water")
    assert not _sent(star)


def test_volume_outside_correction_curve():
    curve = [_ns(targeted_volume=10.0, corrected_volume=12.0), _ns(targeted_volume=20.0, corrected_volume=23.0)]
    assert correct_volume(curve, 15.0) == pytest.approx(17.5)
    with pytest.raises(ValueError, match="outside"):
        correct_volume(curve, 5.0)


def test_error_code():
    assert error_code("C0ASid1er00/00") == 0
    assert error_code("C0ASid1er99/00 P1") == 99
    assert error_code('A1PMDAid1er4es"00"') == 4


def test_units_rounds_and_checks_width():
    assert units(245.0, 0.1, 4) == "2450"
    with pytest.raises(ValueError, match="does not fit"):
        units(100000.0, 0.1, 5)


def test_well_volume_round_trip():
    container = V1ContainerDefinition.model_validate(
        {
            "totalDepth": 11.0,
            "volumeModel": {
                "segments": [
                    {"type": "spherical_cap", "height": 1.0, "diameter": 6.0},
                    {"type": "conical_frustum", "height": 10.0, "diameterBottom": 6.0, "diameterTop": 7.0},
                ]
            },
        }
    )
    cap = math.pi * 1.0 * (3 * 5.0 - 1.0) / 3
    cone = math.pi * 10.0 / 3 * (9.0 + 3.0 * 3.5 + 3.5**2)
    assert well_volume.capacity(container) == pytest.approx(cap + cone)
    height = well_volume.height_for_volume(container, 100.0)
    assert well_volume.volume_for_height(container, height) == pytest.approx(100.0, abs=0.01)


def test_pierce_foil_moves():
    star = _Star()
    star.move_axis_pierce_seal("Plate@A1", 198.0, 5.0)
    moves = [call[1] for call in star.calls if call[0] == "move"]
    assert [move[3] for move in moves] == [245.0, None, 200.0, [193.0], 203.0, 245.0]
    assert moves[1][1:3] == (100.0, [400.0])


def test_travel_lanes():
    max_y = [600.0 - 9 * i for i in range(8)]
    min_y = [6.0 + 9 * (7 - i) for i in range(8)]
    lanes = travel_lanes(max_y, min_y, 9.0)
    assert lanes[3] == max_y[3] - 3 and lanes[4] == min_y[4] + 2
    assert travel_lanes(max_y, min_y, 9.0, site=2)[:2] == [434.0, 425.0]


class _HeadDeck:
    """Coordinates and geometry of a grid plate or a one-container trough, for the 96 head."""

    def __init__(self, rows: int, columns: int, pitch: float, opening: float = 3.0):
        self.shape = (rows, columns, pitch)
        container = {**_CONTAINER, "openingDimensions": {"shape": "rectangle", "width": opening, "depth": opening}}
        grid = {"rows": rows, "columns": columns, "containerDefinition": container}
        self.definition = LabwareDefinition.model_validate({"containerGrids": {"g": grid}})

    def get_labware_spec(self, labware_id):
        return LabwareLayoutSpec.from_definition(self.definition)

    def get_labware_coordinates(self, labware_name):
        rows, columns, pitch = self.shape
        wells = [
            _ns(well=f"{chr(65 + r)}{c + 1}", x=100.0 + pitch * c, y=400.0 - pitch * r, z=186.0)
            for c in range(columns)
            for r in range(rows)
        ]
        return _reply(wells=wells)

    def labware_get_params_from_id(self, labware_name):
        return _reply(to_labware_definition=lambda: self.definition)


def test_head_goes_to_the_back_left_of_the_96_wells():
    target, sharing = _head_target(_HeadDeck(8, 12, 9.0), "Plate", None)
    assert (target.x, target.y, sharing) == (100.0, 400.0, 1)

    quadrant = [f"{row}{column}" for column in range(2, 25, 2) for row in "BDFHJLNP"]
    target, sharing = _head_target(_HeadDeck(16, 24, 4.5), "Plate", quadrant)
    assert (target.position.well, target.x, target.y, sharing) == ("B2", 104.5, 395.5, 1)


def test_head_is_centred_over_a_one_container_trough():
    target, sharing = _head_target(_HeadDeck(1, 1, 0.0, opening=110.0), "Trough", None)
    assert (target.x, target.y, sharing) == (50.5, 431.5, 96)


@pytest.mark.parametrize(
    "deck, pattern",
    [
        (_HeadDeck(16, 24, 4.5), None),
        (_HeadDeck(8, 12, 9.0), ["A1", "B1"]),
        (_HeadDeck(1, 1, 0.0), None),
    ],
)
def test_head_refuses_wells_that_are_not_a_96_set(deck, pattern):
    with pytest.raises(ValueError, match="96 wells"):
        _head_target(deck, "Plate", pattern)


def test_given_channels_are_the_ones_used():
    star = _Star()
    result = star.aspirate_stay_low("Plate@A1:B1", 50.0, 2.0, "water", channels=[3, 4])

    ((_, parameters),) = _sent(star)
    assert result.steps[0].channels == [3, 4]
    assert "tm0 0 1 1 0 0 0 0" in parameters


def test_labware_heights():
    heights = ChannelToolsCommandsMixin.labware_heights(_HeadDeck(8, 12, 9.0), "Plate")

    assert (heights.bottom_z, heights.well_depth, heights.seal_z) == (186.0, 11.0, 197.0)
    assert heights.opening_x == heights.opening_y == 3.0
    assert heights.clearance_z > heights.seal_z


def test_mix_with_liquid_following_ends_at_its_start_height():
    star = _Star()
    star.mix("Plate@A1", 50.0, 3, 5.0, "water", end_position="pipetting_height", liquid_following=True)

    ((_, parameters),) = _sent(star)
    assert f"te{units(186.0 + 5.0, 0.1, 4)}" in parameters


def test_tips_are_ejected_when_liquid_detection_fails():
    class _FailingDetect(_Star):
        def _channel_call(self, name, channel_type):
            def call(*args, **kwargs):
                self.calls.append((name, kwargs.get("channels")))
                if name == "detect_liquid_level":
                    raise RuntimeError("no liquid found")

            return call

    star = _FailingDetect()
    with pytest.raises(RuntimeError, match="no liquid found"):
        star.detect_liquid_level_volume("Plate@A1:B1", "tips")

    assert [name for name, _ in star.calls] == ["tip_pickup", "detect_liquid_level", "tip_eject"]
