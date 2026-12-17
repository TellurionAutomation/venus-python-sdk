"""Well coordinates worked out from the deck layout, so one read of the layout serves every labware.

``get_labware_coordinates`` takes seconds per labware; ``deck_get_current_layout`` returns every
labware at once. Only the cases compared against ``get_labware_coordinates`` are calculated. For
anything else :func:`coordinates_from_layout` returns ``None`` and the caller asks VENUS.

The layout's origin (``TForm`` row 3) is the first position of a rack. The others are either
``Dx`` / ``Dy`` steps from it, filled column by column, or listed one by one as offsets.
"""

from __future__ import annotations

from typing import Any, NamedTuple

_ROW_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_IDENTITY = ((1.0, 0.0), (0.0, 1.0))


class WellPoint(NamedTuple):
    well: str
    x: float
    y: float
    z: float
    """Container bottom."""


class Origin(NamedTuple):
    x: float
    """Left edge of the rack."""


class LabwareGeometry(NamedTuple):
    origin: Origin
    wells: list[WellPoint]


def _fields(definition: Any) -> dict[str, Any]:
    fields: dict[str, Any] = definition["dataDefs"][0]["fields"]
    return fields


def _lookup(section: Any, name: str) -> Any:
    wanted = name.casefold()
    return next((value for key, value in (section or {}).items() if key.casefold() == wanted), None)


def _positions(rack: dict[str, Any]) -> list[tuple[str, float, float]] | None:
    """``(well, x offset, y offset)`` from the first position, in VENUS's order."""
    if "_items" in rack:  # positions listed one by one (troughs)
        if rack.get("IX.Index") != 0:
            return None
        return [(str(item["ID"]), float(item["X"]), float(item["Y"])) for item in rack["_items"]]
    rows, columns = int(rack["Rows"]), int(rack["Columns"])
    lettered = rack.get("IX.Index") == 1
    if rows < 1 or columns < 1 or rack.get("IX.Index") not in (0, 1) or (lettered and rows > len(_ROW_LETTERS)):
        return None
    dx, dy = float(rack["Dx"]), float(rack["Dy"])
    return [
        (f"{_ROW_LETTERS[row]}{column + 1}" if lettered else str(column * rows + row + 1), column * dx, -row * dy)
        for column in range(columns)
        for row in range(rows)
    ]


def coordinates_from_layout(layout: dict[str, Any], labware: str) -> LabwareGeometry | None:
    """Origin and well coordinates of *labware*, or ``None`` when VENUS has to be asked."""
    try:
        placed = next(
            (e for e in _fields(layout["Layout"])["Labware"] if str(e["Id"]).casefold() == labware.casefold()), None
        )
        definition = _lookup(layout.get("Racks"), labware)
        if placed is None or definition is None:
            return None
        rack = _fields(definition)
        x_axis, y_axis, origin = placed["TForm"][:3]
        rotated = ((float(x_axis["X"]), float(x_axis["Y"])), (float(y_axis["X"]), float(y_axis["Y"]))) != _IDENTITY
        if rotated or float(placed.get("Angle") or 0) != 0:
            return None
        if rack.get("Options") != 0 or rack.get("IX.Start") != 0 or len(rack["Cntr"]) != 1:
            return None
        holder = rack["Cntr"][0]
        if float(holder.get("offsetx") or 0) or float(holder.get("offsety") or 0):
            return None
        stem = str(holder["file"]).replace("/", "\\").rsplit("\\", 1)[-1].rsplit(".", 1)[0]
        container = _fields(_lookup(layout.get("Containers"), stem))
        base, z = float(holder["base"]), float(placed["ZTrans"])
        kind, bottom_mm = placed.get("ZTransValue"), float(container["BaseMM"])
        if kind == 1:  # ZTrans is the rack's own origin
            origin_z = z
        elif kind == 0:  # ZTrans already includes the container base
            origin_z = z - base
        elif kind == 2:  # ZTrans is the container bottom (labware that has been moved)
            origin_z = z - base - bottom_mm
        else:
            return None
        positions = _positions(rack)
        if not positions:
            return None
        x0, y0 = float(origin["X"]), float(origin["Y"])
        bottom = origin_z + base + bottom_mm
        corner = Origin(x0 - float(rack["BndryX"]))
        return LabwareGeometry(
            corner,
            [WellPoint(well, round(x0 + dx, 4), round(y0 + dy, 4), round(bottom, 4)) for well, dx, dy in positions],
        )
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return None


def covering_labware(layout: dict[str, Any], labware: str) -> str | None:
    """What is on top of *labware*: a lid or stacked labware, ``""`` for nothing.

    ``None`` when the layout does not track it on a carrier site, so VENUS has to be asked.
    """
    wanted = labware.casefold()
    for carrier, sites in (layout.get("CarrierTracking") or {}).items():
        if carrier.casefold() == wanted:
            return ""  # a tube carrier: its tubes are part of the rack
        for site in sites.values():
            stack: list[Any] = (site.get("labware") if isinstance(site, dict) else None) or []
            for level, entry in enumerate(stack):
                if str(entry.get("ID", "")).casefold() != wanted:
                    continue
                if level + 1 < len(stack):
                    return str(stack[-1]["ID"])
                lid = entry.get("lid")
                return str(lid.get("ID") or "a lid") if lid else ""
    return None
