"""Arguments and results of the channel tools and fixed-height pipetting commands."""

from __future__ import annotations

from pydantic import BaseModel, Field

from hamilton_venus.models.enums import FixedHeightEndPosition as FixedHeightEndPosition  # re-exported
from hamilton_venus.models.position import Position


class ChannelAssignment(BaseModel):
    channel: int
    channel_type: str
    position: Position
    target: Position | None = None
    """The paired position, when the plan was made with ``target_positions``."""


class ChannelAccessStep(BaseModel):
    """Positions the channels reach at the same time."""

    assignments: list[ChannelAssignment] = Field(default_factory=list)


class ChannelAccessPlan(BaseModel):
    steps: list[ChannelAccessStep] = Field(default_factory=list)


class LabwareHeights(BaseModel):
    """Heights and well size of a labware on the deck. ``*_z`` values are absolute deck Z in mm."""

    bottom_z: float
    """Bottom of the wells."""
    seal_z: float
    """Top of the wells, where a seal or foil lies."""
    clearance_z: float
    """Height at which a tip can pass over the wells."""
    well_depth: float
    """``seal_z - bottom_z``; also the deepest a foil can be pierced."""
    well_capacity_ul: float
    opening_x: float | None = None
    """Well opening in X (mm); the diameter for a round well."""
    opening_y: float | None = None


class MeasuredLiquid(BaseModel):
    position: Position
    channel: int
    height_mm: float
    volume_ul: float


class LiquidMeasurement(BaseModel):
    measurements: list[MeasuredLiquid] = Field(default_factory=list)


class FirmwareStep(BaseModel):
    """One firmware command that was sent."""

    command: str
    parameters: str
    reply: str = ""
    positions: list[Position] = Field(default_factory=list)
    channels: list[int] = Field(default_factory=list)


class FixedHeightResult(BaseModel):
    steps: list[FirmwareStep] = Field(default_factory=list)
