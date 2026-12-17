"""Builders for the fixed-height pipetting firmware commands.

Parameter names, order, units and field widths are those of
``STAR Tools\\Resources\\SubMethods\\Firmware Pipetting Commands.hsi``. All heights are
absolute deck Z in mm; volumes uL; flow rates uL/s; speeds mm/s; times s.

The 5 mL channel and 96 head commands exist for STAR only: the library has no Vantage
implementation of them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from hamilton_venus.firmware.encoding import all_channels, pattern, per_channel, single, units

#: Z-drive traverse height (mm).
TRAVERSE_Z = 245.0

FLUID_MOTION = "Fluid Motion"


def channel_module(instrument: str, arm: int, channel_type: str | None, node: str = "PM") -> str:
    """Firmware module for a channel command.

    STAR commands go to the master (``C0``) or the channel node unchanged. Vantage
    modules carry the arm number (``A1PM``), and Fluid Motion channels use ``N`` in
    place of ``P`` (``A1NM``).
    """
    if instrument == "STAR":
        return "C0" if node == "PM" else node
    if (channel_type or "").casefold() == FLUID_MOTION.casefold():
        node = node.replace("P", "N")
    return f"A{arm}{node}"


def dispense_mode_code(liquid_class_mode: int) -> int:
    """Firmware ``dm`` for a liquid class dispense mode."""
    return {0: 0, 1: 2, 2: 0, 3: 1, 4: 2, 5: 3, 6: 4}.get(liquid_class_mode, 1)


@dataclass(frozen=True)
class ChannelMove:
    """Where the channels go. Every list has one entry per channel of the kind used."""

    used: Sequence[int]
    x: Sequence[float]
    y: Sequence[float]
    z: Sequence[float]
    start_z: float
    end_z: float
    minimum_z: float
    pull_out: Sequence[float]
    follow: Sequence[float]


@dataclass(frozen=True)
class Liquid:
    """Liquid handling values for one step."""

    volume: float = 0.0
    flow_rate: float = 10.0
    air_transport: float = 0.0
    blowout: float = 0.0
    settling_time: float = 0.0
    swap_speed: float = 15.0
    stop_flow_rate: float = 0.0
    stop_back_volume: float = 0.0
    dispense_mode: int = 1
    mix_volume: float = 0.0
    mix_cycles: int = 0
    mix_flow_rate: float = 10.0


def _travel(vantage: bool, name: str, value: float) -> str:
    # Vantage takes the traverse heights for all channels, STAR as single values.
    return (all_channels if vantage else single)(name, value, 0.1, 4)


def aspirate_1ml(move: ChannelMove, liquid: Liquid, *, vantage: bool, mix_only: bool = False) -> str:
    """Parameters of ``C0AS`` / ``PM DA``. With *mix_only* nothing is aspirated."""
    volume_res, volume_digits = (0.01, 6) if vantage else (0.1, 5)
    speed_digits = 5 if vantage else 4
    if mix_only:
        liquid = replace(
            liquid, volume=0.0, flow_rate=10.0, air_transport=0.0, blowout=0.0, settling_time=0.0, swap_speed=15.0
        )
    parts = [
        "at2&",
        pattern("tm", move.used),
        per_channel("xp", move.x, 0.1, 5),
        per_channel("yp", move.y, 0.1, 4),
        _travel(vantage, "th", move.start_z),
        _travel(vantage, "te", move.end_z),
        all_channels("lp", TRAVERSE_Z, 0.1, 4),
        per_channel("zl", move.z, 0.1, 4),
        all_channels("po", 0.0, 0.1, 4) if mix_only else per_channel("po", move.pull_out, 0.1, 4),
        all_channels("zx", move.minimum_z, 0.1, 4),
        all_channels("ip", 0.0, 0.1, 4),
        all_channels("fp", 0.0, 0.1, 4) if mix_only else per_channel("fp", move.follow, 0.1, 4),
        all_channels("av", liquid.volume, volume_res, volume_digits),
        all_channels("as", liquid.flow_rate, 0.1, speed_digits),
        all_channels("ta", liquid.air_transport, 0.1, 3),
        all_channels("ba", liquid.blowout, volume_res, 6 if vantage else 4),
        all_channels("oa", 0.0, 0.1, 3),
        "lm0&",
        "ll1&",
        all_channels("de", liquid.swap_speed, 0.1, 4),
        all_channels("wt", liquid.settling_time, 0.1, 2),
        all_channels("mv", liquid.mix_volume, 0.1, 5),
        all_channels("mc", liquid.mix_cycles, 1, 2),
        all_channels("mp", 0.0, 0.1, 3),
        all_channels("ms", liquid.mix_flow_rate, 0.1, speed_digits),
        per_channel("mh", move.follow, 0.1, 4) if mix_only else all_channels("mh", 0.0, 0.1, 4),
    ]
    if vantage:
        parts += ["la0&", "lb0&", "lc0&"]
    parts += ["gi000&", "gj0", "gk0"]
    return "".join(parts)


def dispense_1ml(move: ChannelMove, liquid: Liquid, *, vantage: bool) -> str:
    """Parameters of ``C0DS`` / ``PM DD``."""
    volume_res, volume_digits = (0.01, 6) if vantage else (0.1, 5)
    parts = [
        all_channels("dm", liquid.dispense_mode, 1, 1),
        pattern("tm", move.used),
        per_channel("xp", move.x, 0.1, 5),
        per_channel("yp", move.y, 0.1, 4),
        all_channels("zx", move.minimum_z, 0.1, 4),
        _travel(vantage, "th", move.start_z),
        _travel(vantage, "te", move.end_z),
        all_channels("lp", TRAVERSE_Z, 0.1, 4),
        per_channel("zl", move.z, 0.1, 4),
        per_channel("po", move.pull_out, 0.1, 4),
        all_channels("ip", 0.0, 0.1, 4),
        per_channel("fp", move.follow, 0.1, 4),
        all_channels("dv", liquid.volume, volume_res, volume_digits),
        all_channels("ds", liquid.flow_rate, 0.1, 5 if vantage else 4),
        all_channels("ss", liquid.stop_flow_rate, 0.1, 4),
        all_channels("rv", liquid.stop_back_volume, 0.1, 3),
        all_channels("ta", liquid.air_transport, 0.1, 3),
        all_channels("ba", liquid.blowout, volume_res, 6 if vantage else 4),
        "lm0&",
        "ll1&",
        all_channels("de", liquid.swap_speed, 0.1, 4),
        all_channels("wt", liquid.settling_time, 0.1, 2),
        "mv00000&",
        "mc00&",
        "mp000&",
        all_channels("ms", 10.0, 0.1, 4),
        "mh0000&",
    ]
    if vantage:
        parts.append("la0&")
    parts += ["gi000&", "gj0", "gk0"]
    return "".join(parts)


def aspirate_5ml(move: ChannelMove, liquid: Liquid, *, mix_only: bool = False) -> str:
    """Parameters of the STAR 5 mL aspirate ``C0LA``."""
    if mix_only:
        liquid = replace(
            liquid, volume=0.0, flow_rate=0.0, air_transport=0.0, blowout=0.0, settling_time=0.0, swap_speed=15.0
        )
    return "".join(
        [
            "ab2&",
            pattern("tr", move.used),
            per_channel("xb", move.x, 0.1, 5),
            per_channel("yf", move.y, 0.1, 4),
            single("th", move.start_z, 0.1, 4),
            single("te", move.end_z, 0.1, 4),
            all_channels("lq", TRAVERSE_Z, 0.1, 4),
            per_channel("zn", move.z, 0.1, 4),
            all_channels("pr", 0.0, 0.1, 4) if mix_only else per_channel("pr", move.pull_out, 0.1, 4),
            all_channels("zk", move.minimum_z, 0.1, 4),
            all_channels("ie", 0.0, 0.1, 4),
            all_channels("fq", 0.0, 0.1, 4) if mix_only else per_channel("fq", move.follow, 0.1, 4),
            all_channels("ai", liquid.volume, 0.1, 5),
            all_channels("aj", liquid.flow_rate, 0.1, 5),
            all_channels("tw", liquid.air_transport, 0.1, 4),
            all_channels("be", liquid.blowout, 0.1, 5),
            all_channels("ob", 0.0, 0.1, 4),
            "ln0&",
            "li1&",
            all_channels("lb", liquid.swap_speed, 0.1, 4),
            all_channels("lc", liquid.settling_time, 0.1, 2),
            all_channels("le", liquid.mix_volume, 0.1, 5),
            all_channels("lf", liquid.mix_cycles, 1, 2),
            all_channels("lg", 0.0, 0.1, 3),
            all_channels("lo", liquid.mix_flow_rate, 0.1, 5),
            per_channel("mi", move.follow, 0.1, 4) if mix_only else all_channels("mi", 0.0, 0.1, 4),
            "is000&",
            "it0",
            "lu0",
        ]
    )


def dispense_5ml(move: ChannelMove, liquid: Liquid) -> str:
    """Parameters of the STAR 5 mL dispense ``C0LD``."""
    return "".join(
        [
            all_channels("dl", liquid.dispense_mode, 1, 1),
            pattern("tr", move.used),
            per_channel("xb", move.x, 0.1, 5),
            per_channel("yf", move.y, 0.1, 4),
            all_channels("zk", move.minimum_z, 0.1, 4),
            single("th", move.start_z, 0.1, 4),
            single("te", move.end_z, 0.1, 4),
            all_channels("lq", TRAVERSE_Z, 0.1, 4),
            per_channel("zn", move.z, 0.1, 4),
            per_channel("pr", move.pull_out, 0.1, 4),
            all_channels("ie", 0.0, 0.1, 4),
            per_channel("fq", move.follow, 0.1, 4),
            all_channels("dn", liquid.volume, 0.1, 5),
            all_channels("do", liquid.flow_rate, 0.1, 5),
            all_channels("dp", liquid.stop_flow_rate, 0.1, 5),
            all_channels("dr", liquid.stop_back_volume, 0.1, 3),
            all_channels("tw", liquid.air_transport, 0.1, 4),
            all_channels("be", liquid.blowout, 0.1, 5),
            "ln0&",
            "li1&",
            all_channels("lb", liquid.swap_speed, 0.1, 4),
            all_channels("lc", liquid.settling_time, 0.1, 2),
            "le00000&",
            "lf00&",
            "lg000&",
            all_channels("lo", 10.0, 0.1, 5),
            "mi0000&",
            "ls000&",
            "lt0",
            "lu0",
        ]
    )


@dataclass(frozen=True)
class HeadMove:
    """Where the 96 head goes; x/y are those of its A1 channel."""

    x: float
    y: float
    z: float
    start_z: float
    end_z: float
    minimum_z: float
    pull_out: float
    follow: float


def _head_x(x: float) -> str:
    return single("xs", abs(x), 0.1, 5) + ("xd0" if x > 0 else "xd1")


_HEAD_TAIL = "hv00000hc00hp000mj000hs0030cwFFFFFFFFFFFFFFFFFFFFFFFF"


def aspirate_mph96(move: HeadMove, liquid: Liquid) -> str:
    """Parameters of the STAR 96 head aspirate ``C0EA``."""
    return "".join(
        [
            "aa2",
            _head_x(move.x),
            single("yh", move.y, 0.1, 4),
            single("zh", move.start_z, 0.1, 4),
            single("ze", move.end_z, 0.1, 4),
            "lz0000",
            single("zt", move.z, 0.1, 4),
            single("pp", move.pull_out, 0.1, 4),
            single("zm", move.minimum_z, 0.1, 4),
            "iw000",
            "ix0",
            single("fh", move.follow, 0.1, 3),
            single("af", liquid.volume, 0.1, 5),
            single("ag", liquid.flow_rate, 0.1, 4),
            single("vt", liquid.air_transport, 0.1, 3),
            single("bv", liquid.blowout, 0.1, 5),
            "wv00000",
            "cm0",
            "cs1",
            single("bs", liquid.swap_speed, 0.1, 4),
            single("wh", liquid.settling_time, 0.1, 2),
            _HEAD_TAIL,
            "gj0",
            "gk0",
        ]
    )


def dispense_mph96(move: HeadMove, liquid: Liquid) -> str:
    """Parameters of the STAR 96 head dispense ``C0ED``."""
    return "".join(
        [
            "da" + units(liquid.dispense_mode, 1, 1),
            _head_x(move.x),
            single("yh", move.y, 0.1, 4),
            single("zm", move.minimum_z, 0.1, 4),
            "lz0000",
            single("zt", move.z, 0.1, 4),
            single("pp", move.pull_out, 0.1, 4),
            "iw000",
            "ix0",
            single("fh", move.follow, 0.1, 3),
            single("zh", move.start_z, 0.1, 4),
            single("ze", move.end_z, 0.1, 4),
            single("df", liquid.volume, 0.1, 5),
            single("dg", liquid.flow_rate, 0.1, 4),
            single("es", liquid.stop_flow_rate, 0.1, 4),
            single("ev", liquid.stop_back_volume, 0.1, 3),
            single("vt", liquid.air_transport, 0.1, 3),
            single("bv", liquid.blowout, 0.1, 5),
            "cm0",
            "cs1",
            single("bs", liquid.swap_speed, 0.1, 4),
            single("wh", liquid.settling_time, 0.1, 2),
            _HEAD_TAIL,
            "gj0",
            "gk0",
        ]
    )


def tip_pickup_air_volume(volume: float, *, vantage: bool, fluid_motion: bool) -> str:
    """Parameters of ``AA`` that set the air taken in at tip pickup (0 resets it)."""
    if not vantage:
        return single("dp", volume, 0.046876, 5)
    return single("dq", volume, 0.1 if fluid_motion else 0.046876, 5)
