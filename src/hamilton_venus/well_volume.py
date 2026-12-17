"""Volume <-> height conversion for a container, from its labware volume model.

Heights are in mm above the container's lowest point, volumes in uL (1 uL = 1 mm^3).
VENUS's own tools prefer measured Volume Lookup Tool tables where they exist; only the
geometric ``volumeModel`` is used here.
"""

from __future__ import annotations

import math

from hamilton_venus.models.labware_definition import V1ContainerDefinition, VolumeSegment


def _area(segment: VolumeSegment, z: float) -> float:
    """Cross-section area (mm^2) of *segment* at height *z* above its own bottom."""
    fraction = 0.0 if segment.height <= 0 else z / segment.height
    kind = segment.type
    if kind == "cylinder":
        return math.pi * ((segment.diameter or 0.0) / 2.0) ** 2
    if kind == "rectangular_prism":
        return (segment.width or 0.0) * (segment.depth or 0.0)
    if kind == "conical_frustum":
        bottom = segment.diameter_bottom or 0.0
        top = segment.diameter_top or 0.0
        return math.pi * ((bottom + (top - bottom) * fraction) / 2.0) ** 2
    if kind == "rectangular_frustum":
        width_bottom = segment.width_bottom or 0.0
        depth_bottom = segment.depth_bottom or 0.0
        width = width_bottom + ((segment.width_top or 0.0) - width_bottom) * fraction
        depth = depth_bottom + ((segment.depth_top or 0.0) - depth_bottom) * fraction
        return width * depth
    if kind == "spherical_cap":
        base = (segment.diameter or 0.0) / 2.0
        height = segment.height
        if base <= 0 or height <= 0:
            return 0.0
        sphere = (base**2 + height**2) / (2.0 * height)
        return math.pi * z * max(0.0, 2.0 * sphere - z)
    raise ValueError(f"unsupported volume segment type {kind!r}")


def _segments(container: V1ContainerDefinition) -> list[VolumeSegment]:
    segments = list(container.volume_model.segments)
    if segments:
        return segments
    opening = container.opening_dimensions
    if container.total_depth <= 0:
        raise ValueError("the container has no volume model and no depth")
    if opening.shape == "rectangle" and opening.width and opening.depth:
        return [
            VolumeSegment(
                type="rectangular_prism", height=container.total_depth, width=opening.width, depth=opening.depth
            )
        ]
    if opening.diameter:
        return [VolumeSegment(type="cylinder", height=container.total_depth, diameter=opening.diameter)]
    raise ValueError("the container has no volume model and no opening dimensions")


def volume_for_height(container: V1ContainerDefinition, height: float) -> float:
    """Volume (uL) held up to *height* mm; heights above the model give the full volume."""
    remaining = max(0.0, height)
    total = 0.0
    for segment in _segments(container):
        part = min(remaining, segment.height)
        if part <= 0:
            break
        # Simpson's rule is exact here: every segment's area is at most quadratic in z.
        total += part / 6.0 * (_area(segment, 0.0) + 4.0 * _area(segment, part / 2.0) + _area(segment, part))
        remaining -= part
    return total


def capacity(container: V1ContainerDefinition) -> float:
    """Volume (uL) of the whole volume model."""
    return volume_for_height(container, sum(segment.height for segment in _segments(container)))


def height_for_volume(container: V1ContainerDefinition, volume: float) -> float:
    """Liquid height (mm) of *volume* uL in the container.

    Raises:
        ValueError: If *volume* is negative or more than the container holds.
    """
    if volume < 0:
        raise ValueError("volume must be 0 or more")
    full = capacity(container)
    if volume > full * 1.001 + 0.001:
        raise ValueError(f"{volume} uL is more than the container holds ({full:.1f} uL)")
    low, high = 0.0, sum(segment.height for segment in _segments(container))
    for _ in range(50):
        middle = (low + high) / 2.0
        if volume_for_height(container, middle) < volume:
            low = middle
        else:
            high = middle
    return 0.0 if volume == 0 else (low + high) / 2.0
