"""Deck and configuration lookups shared by the channel tools and fixed-height commands."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from hamilton_venus.channel_access import AccessBatch, ChannelSpec, TargetPoint, plan_channel_access
from hamilton_venus.deck_geometry import coordinates_from_layout
from hamilton_venus.models.labware_definition import V1ContainerDefinition
from hamilton_venus.models.position import Position, PositionInput, normalize_positions

#: SDK method suffix for each channel type.
SUFFIX = {"1ml": "", "5ml": "_5ml"}
_DEFAULT_RASTER = {"1ml": 9.0, "5ml": 18.0}
_DEFAULT_CLEARANCE = 5.0


@dataclass(frozen=True)
class Target:
    """A resolved well: deck coordinates of its bottom plus its container geometry."""

    position: Position
    x: float
    y: float
    bottom: float
    container: V1ContainerDefinition

    @property
    def top(self) -> float:
        return self.bottom + self.container.total_depth

    @property
    def clearance(self) -> float:
        """Z at which a tip can safely pass over this labware's containers."""
        clearance = self.container.custom_attributes.get("hamilton:clearance") or {}
        height = float(clearance.get("clearanceMm") or 0.0)
        return self.bottom + max(height, self.container.total_depth + _DEFAULT_CLEARANCE)


@dataclass(frozen=True)
class ToolArm:
    """The arm a command works with."""

    arm_id: int
    side: str
    arm: Any
    other: Any | None
    other_side: str | None


def _channel_info(arm: Any, channel_type: str) -> Any:
    if channel_type == "mph96":
        return arm.mph96 or None
    info = arm.channels_1_ml if channel_type == "1ml" else arm.channels_5_ml
    return info if info is not None and info.total else None


def _arm_present(arm: Any) -> bool:
    """A single-arm instrument still reports the other side, with nothing on it."""
    if arm is None:
        return False
    fitted = ("arm_id", "gripper", "mph96", "mph384", "channels_1_ml", "channels_5_ml", "channels_mag_pip")
    return any(getattr(arm, name, None) for name in fitted)


def instrument_family(client: Any) -> str:
    """``"STAR"`` or ``"Vantage"``, from the client class."""
    return "Vantage" if any("vantage" in c.__name__.casefold() for c in type(client).__mro__) else "STAR"


def cached(client: Any, key: tuple[str, ...], fetch: Callable[[], Any], counter: str = "deck_revision") -> Any:
    """*fetch()*, reused until the client's *counter* changes.

    ``deck_revision`` counts actions that could move labware, ``liquid_revision`` actions that
    change liquid classes.
    """
    venus = getattr(getattr(client, "_connected_instrument", None), "venus", None)
    revision = getattr(venus, counter, None)
    if not isinstance(revision, int):
        return fetch()
    state = (id(venus), revision)
    stores = client.__dict__.setdefault("_tool_cache", {})
    store = stores.get(counter)
    if store is None or store[0] != state:
        store = stores[counter] = (state, {})
    if key not in store[1]:
        store[1][key] = fetch()
    return store[1][key]


def deck_layout(client: Any) -> Any:
    return cached(client, ("layout",), client.deck_get_current_layout)


def liquid_definition(client: Any, liquid_class: str) -> Any:
    return cached(
        client,
        ("liquid class", liquid_class),
        lambda: client.get_liquid_class(liquid_class).return_parameters.definition,
        "liquid_revision",
    )


def configuration(client: Any) -> Any:
    return cached(client, ("configuration",), lambda: client.instrument_get_configuration().return_parameters)


def labware_coordinates(client: Any, labware: str) -> Any:
    """Origin and wells of *labware*: from the deck layout when possible, else asked from VENUS."""

    def fetch() -> Any:
        if hasattr(client, "deck_get_current_layout"):
            layout = deck_layout(client)
            geometry = coordinates_from_layout(layout, labware)
            if geometry is not None:
                return geometry
        return client.get_labware_coordinates(labware).return_parameters

    return cached(client, ("coordinates", labware.casefold()), fetch)


def labware_definition(client: Any, labware: str) -> Any:
    return cached(
        client,
        ("definition", labware.casefold()),
        lambda: client.labware_get_params_from_id(labware).return_parameters.to_labware_definition(),
    )


def tool_arm(config: Any, channel_type: str) -> ToolArm:
    """The arm carrying *channel_type* (``"1ml"``, ``"5ml"`` or ``"mph96"``); only one arm can."""
    arms = [(side, arm) for side, arm in (("left", config.left_arm), ("right", config.right_arm)) if _arm_present(arm)]
    fitted = [(side, arm) for side, arm in arms if _channel_info(arm, channel_type) is not None]
    if not fitted:
        raise ValueError(f"the instrument has no {channel_type} channels")
    side, arm = fitted[0]
    other = next(((s, a) for s, a in arms if s != side), None)
    return ToolArm(
        arm_id=arm.arm_id or (1 if side == "left" else 2),
        side=side,
        arm=arm,
        other=other[1] if other else None,
        other_side=other[0] if other else None,
    )


def channel_specs(arm: Any, channel_type: str) -> list[ChannelSpec]:
    """The channels of one type on *arm*, back to front, with their Y limits."""
    info = _channel_info(arm, channel_type)
    if info is None:
        return []
    if not info.max_y or not info.min_y:
        raise ValueError(f"the configuration reports no Y limits for the {channel_type} channels")
    raster = float(info.raster or _DEFAULT_RASTER[channel_type])
    return [
        ChannelSpec(number=index + 1, kind=channel_type, raster=raster, y_min=low, y_max=high)
        for index, (low, high) in enumerate(zip(info.min_y, info.max_y, strict=False))
        if index < info.total
    ]


def resolve_targets(client: Any, positions: PositionInput) -> list[Target]:
    """Coordinates and geometry for *positions*, in the order given."""
    def spec(labware: str) -> Any:
        return cached(client, ("spec", labware.casefold()), lambda: client.get_labware_spec(labware))

    resolved = normalize_positions(positions, get_spec=spec)
    coordinates: dict[str, dict[str, Any]] = {}
    containers: dict[str, V1ContainerDefinition] = {}
    targets = []
    for position in resolved:
        labware = position.labware
        if labware not in coordinates:
            wells = labware_coordinates(client, labware).wells or []
            coordinates[labware] = {well.well.casefold(): well for well in wells}
            definition = labware_definition(client, labware)
            if not definition.container_grids:
                raise ValueError(f"{labware!r} has no containers")
            containers[labware] = next(iter(definition.container_grids.values())).container_definition
        well = coordinates[labware].get(position.well.casefold())
        if well is None:
            raise ValueError(f"no coordinates for well {position.well!r} of {labware!r}")
        targets.append(Target(position, well.x, well.y, well.z, containers[labware]))
    return targets


def check_x_reach(arm: Any, targets: Sequence[Target]) -> None:
    for target in targets:
        if (arm.x_min is not None and target.x < arm.x_min) or (arm.x_max is not None and target.x > arm.x_max):
            raise ValueError(
                f"{target.position} is at x={target.x:.1f}, outside the arm's range {arm.x_min}..{arm.x_max}"
            )


def plan(
    targets: Sequence[Target],
    channels: Sequence[ChannelSpec],
    *,
    group_by_labware: bool = True,
    sort_by_xy: bool = True,
    paired: Sequence[Target] | None = None,
) -> list[AccessBatch]:
    def points(items: Sequence[Target]) -> list[TargetPoint]:
        return [TargetPoint(t.x, t.y, t.position.labware) for t in items]

    return plan_channel_access(
        points(targets),
        channels,
        group_by_labware=group_by_labware,
        sort_by_xy=sort_by_xy,
        paired=None if paired is None else points(paired),
    )


def per_position(value: float | Sequence[float], count: int, name: str) -> list[float]:
    """*value* as one entry per position."""
    if isinstance(value, int | float):
        return [float(value)] * count
    values = [float(v) for v in value]
    if len(values) != count:
        raise ValueError(f"{name} has {len(values)} values for {count} positions")
    return values
