"""Will the iSWAP / IPG hit anything when it moves a plate? Worked out from the deck layout
(deck_get_current_layout) alone: footprints and heights, not a collision simulation.

The iSWAP has a bulky **wrist** on the side opposite the way it faces, and two **fingers**
on opposite faces of the plate:

- facing left / right: wrist on the right / left, reaching up to 3 tracks beside the
  carrier; fingers on the front and back faces;
- facing rear / front: wrist in front / behind, over the neighbouring site; fingers on the
  left and right faces.

A narrow grip faces left (right with grip_inverse) and a wide grip faces the back (the front)
**as seen from the plate**: the grip turns with the plate's rotation. On a plate turned 180
degrees, "left" is the instrument's right; portrait carriers turn it by 90 degrees.

CO-RE grips stay inside the plate's footprint, so there is nothing to check for them.

Deck coordinates: x grows to the right, y grows to the back, z up (mm).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

TRACK_MM = 22.5
WRIST_REACH_X_MM = 3 * TRACK_MM  # beside the carrier
WRIST_REACH_Y_MM = 100.0  # over the neighbouring site, in front or behind
WRIST_UNDERSIDE_MM = 10.0  # the wrist clears anything lower than this above the grip height
FINGER_REACH_MM = 8.0  # outward from the gripped face
FINGER_DEPTH_MM = 5.0  # below the grip height
WIDE_GRIP_MIN_MM = 100.0
_NARROW_CLEAR_MM = 6.0  # recommended grip width = side of the plate less this / that
_WIDE_CLEAR_MM = 3.0
_CARRIER_FRONT_Y = 63.0

# Facings as a clockwise turn (seen from above) from facing the back of the instrument.
_FACINGS = ("rear", "right", "front", "left")
_OPPOSITE = {"rear": "front", "front": "rear", "left": "right", "right": "left"}


@dataclass(frozen=True)
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float

    def overlaps(self, other: Rect) -> bool:
        return self.x0 < other.x1 and other.x0 < self.x1 and self.y0 < other.y1 and other.y0 < self.y1


@dataclass(frozen=True)
class Item:
    name: str
    rect: Rect
    bottom: float
    top: float
    carrier: str
    site: str | None  # None for a carrier itself or a tube carrier
    angle: int  # the labware's own rotation (a carrier or empty site: 90 when portrait)


@dataclass(frozen=True)
class Deck:
    items: list[Item]
    sites: dict[tuple[str, str], Item]  # (carrier, site) -> the empty site (top = its surface)
    carriers: dict[str, Rect]


def _fields(definition: Any) -> dict[str, Any]:
    try:
        return definition["dataDefs"][0]["fields"]
    except (KeyError, IndexError, TypeError):
        return {}


def read_deck(layout: dict[str, Any]) -> Deck:
    """The labware, carriers and carrier sites of a deck layout, with footprints and heights."""
    placed: dict[str, tuple[float, float, float]] = {}
    rotations: dict[str, int] = {}
    for entry in _fields(layout.get("Layout")).get("Labware") or []:
        try:
            origin = entry["TForm"][2]
            placed[str(entry["Id"]).lower()] = (float(origin["X"]), float(origin["Y"]), float(entry["ZTrans"]))
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        if entry.get("Angle") is not None:
            rotations[str(entry["Id"]).lower()] = round(float(entry["Angle"]) / 90) * 90 % 360
    tracking = {str(k).lower(): v for k, v in (layout.get("CarrierTracking") or {}).items()}
    carriers = {str(k).lower(): _fields(v) for k, v in (layout.get("Carriers") or {}).items()}
    racks = {str(k).lower(): _fields(v) for k, v in (layout.get("Racks") or {}).items()}

    items: list[Item] = []
    sites: dict[tuple[str, str], Item] = {}
    carrier_rects: dict[str, Rect] = {}
    for carrier_id, status in tracking.items():
        if carrier_id not in placed:
            continue
        x, y, z = placed[carrier_id]
        angle = 90 if status.get("portrait") else 0
        definition = carriers.get(carrier_id)
        if definition is None:
            # A sample / tube carrier is a rack standing on the deck itself.
            rack = racks.get(carrier_id)
            if rack and "Dim.Dz" in rack:
                left = x - float(rack.get("BndryX", 0.0))
                rect = Rect(left, _CARRIER_FRONT_Y, left + float(rack["Dim.Dx"]), _CARRIER_FRONT_Y + float(rack["Dim.Dy"]))
                carrier_rects[carrier_id] = rect
                items.append(Item(carrier_id, rect, z, z + float(rack["Dim.Dz"]), carrier_id, None, angle))
            continue
        rect = Rect(x, y, x + float(definition.get("Dim.Dx", 0.0)), y + float(definition.get("Dim.Dy", 0.0)))
        carrier_rects[carrier_id] = rect
        items.append(Item(carrier_id, rect, z, z + float(definition.get("Dim.Dz", 0.0)), carrier_id, None, angle))
        for site in definition.get("Site") or []:
            number = str(site.get("Id"))
            left, front = x + float(site["X"]), y + float(site["Y"])
            footprint = Rect(left, front, left + float(site["Dx"]), front + float(site["Dy"]))
            surface = z + float(site.get("Z", 0.0))
            sites[carrier_id, number] = Item(f"{carrier_id} site {number}", footprint, surface, surface,
                                             carrier_id, number, angle)
            on_site = status.get(number)
            level = surface
            for labware in (on_site.get("labware") or []) if isinstance(on_site, dict) else []:
                name = str(labware.get("ID", "")).lower()
                bottom = placed[name][2] if name in placed else level
                top = bottom + float(labware.get("height") or 0.0)
                level = top
                items.append(Item(name, footprint, bottom, top, carrier_id, number, rotations.get(name, angle)))
    return Deck(items, sites, carrier_rects)


def grip_facing(wide: bool, inverse: bool, angle: int) -> str:
    """Which way the iSWAP faces, as seen on the deck, for labware rotated *angle* degrees."""
    base = "rear" if wide else "left"
    return _FACINGS[(_FACINGS.index(base) + (180 if inverse else 0) // 90 + angle // 90) % 4]


def _zones(plate: Rect, carrier: Rect, facing: str) -> list[tuple[str, str, Rect]]:
    """(part, side, area) the gripper takes up around *plate*."""
    side = _OPPOSITE[facing]
    area = {
        "right": Rect(plate.x1, plate.y0, carrier.x1 + WRIST_REACH_X_MM, plate.y1),
        "left": Rect(carrier.x0 - WRIST_REACH_X_MM, plate.y0, plate.x0, plate.y1),
        "rear": Rect(plate.x0, plate.y1, plate.x1, plate.y1 + WRIST_REACH_Y_MM),
        "front": Rect(plate.x0, plate.y0 - WRIST_REACH_Y_MM, plate.x1, plate.y0),
    }[side]
    zones = [("wrist", side, area)]
    if facing in ("left", "right"):
        zones.append(("fingers", "front", Rect(plate.x0, plate.y0 - FINGER_REACH_MM, plate.x1, plate.y0)))
        zones.append(("fingers", "rear", Rect(plate.x0, plate.y1, plate.x1, plate.y1 + FINGER_REACH_MM)))
    else:
        zones.append(("fingers", "left", Rect(plate.x0 - FINGER_REACH_MM, plate.y0, plate.x0, plate.y1)))
        zones.append(("fingers", "right", Rect(plate.x1, plate.y0, plate.x1 + FINGER_REACH_MM, plate.y1)))
    return zones


def _conflicts(
    deck: Deck, at: str, plate: Rect, carrier_id: str, site: str, grip_z: float, facing: str,
    moving: str,
) -> list[dict[str, Any]]:
    carrier = deck.carriers.get(carrier_id, plate)
    found: list[dict[str, Any]] = []
    for part, side, area in _zones(plate, carrier, facing):
        limit = grip_z + WRIST_UNDERSIDE_MM if part == "wrist" else grip_z - FINGER_DEPTH_MM
        for item in deck.items:
            # The plate itself, what shares its site (under it) and its own carrier are not obstacles.
            if item.name == moving or (item.carrier == carrier_id and item.site in (None, site)):
                continue
            if item.top > limit and item.rect.overlaps(area):
                found.append({"at": at, "item": item.name, "side": "back" if side == "rear" else side, "part": part,
                              "item_top_z": round(item.top, 1), "grip_z": round(grip_z, 1),
                              "above_grip_mm": round(item.top - grip_z, 1)})
    # A carrier and the labware on it are one obstacle to a person: name the tallest.
    tallest: dict[tuple[str, str, str], dict[str, Any]] = {}
    carrier_of = {item.name: item.carrier for item in deck.items}
    for conflict in found:
        key = (carrier_of[conflict["item"]], conflict["side"], conflict["part"])
        if key not in tallest or conflict["item_top_z"] > tallest[key]["item_top_z"]:
            tallest[key] = conflict
    return list(tallest.values())


def check(
    layout: dict[str, Any],
    labware_name: str,
    grip_height_above_bottom: float,
    *,
    carrier: str | None = None,
    site: str | None = None,
    grip_width: float | None = None,
    grip_inverse: bool = False,
    place_rotation: int | None = None,
    orientation: str | None = None,
    pick_up: bool = True,
) -> dict[str, Any]:
    """Check picking *labware_name* up (*pick_up*) and, with *carrier* and *site*, putting it
    down there.

    *grip_width* None means VENUS chooses, so a narrow and a wide grip are both checked.
    *grip_inverse* is True for GRIP_FROM_LEFT; *place_rotation* is in degrees; *orientation*
    (front / right / rear / left) is a complex movement's facing.
    """
    deck = read_deck(layout)
    name = labware_name.lower()
    moving = next((i for i in deck.items if i.name == name and i.site is not None), None)
    if moving is None:
        return {"checked": False, "safe": True, "conflicts": [], "safe_options": [],
                "message": f"Clearance not checked: {labware_name} is not on a carrier site in the layout."}
    destination = deck.sites.get((str(carrier).lower(), str(site))) if carrier and site is not None else None
    source = deck.sites[moving.carrier, moving.site or ""]

    def run(wide: bool, inverse: bool) -> list[dict[str, Any]]:
        facing = orientation or grip_facing(wide, inverse, moving.angle)
        found: list[dict[str, Any]] = []
        if pick_up:
            found += _conflicts(deck, "pick-up", moving.rect, moving.carrier, moving.site or "",
                                moving.bottom + grip_height_above_bottom, facing, name)
        if destination is not None:
            under = [i.top for i in deck.items
                     if (i.carrier, i.site) == (destination.carrier, destination.site) and i.name != name]
            bottom = max(under, default=destination.bottom)
            # Without a place rotation the gripper only turns when the carriers' orientations differ.
            turn = place_rotation if place_rotation is not None else destination.angle - source.angle
            placing = _FACINGS[(_FACINGS.index(facing) + turn // 90) % 4]
            found += _conflicts(deck, "destination", destination.rect, destination.carrier, destination.site or "",
                                bottom + grip_height_above_bottom, placing, name)
        return found

    if orientation is not None:
        widths = [False]
    else:
        widths = [False, True] if grip_width is None else [grip_width >= WIDE_GRIP_MIN_MM]
    conflicts = [c for wide in widths for c in run(wide, grip_inverse)]
    conflicts = [c for i, c in enumerate(conflicts) if c not in conflicts[:i]]

    options: list[dict[str, Any]] = []
    if orientation is None:
        sides = sorted((moving.rect.x1 - moving.rect.x0, moving.rect.y1 - moving.rect.y0))
        for wide in (False, True):
            for inverse in (False, True):
                if not run(wide, inverse):
                    options.append({
                        "grip": "wide" if wide else "narrow",
                        "facing": grip_facing(wide, inverse, moving.angle),
                        "grip_width": round(sides[1] - _WIDE_CLEAR_MM if wide else sides[0] - _NARROW_CLEAR_MM, 1),
                        "grip_inverse": inverse,
                    })
    return {"checked": True, "safe": not conflicts, "conflicts": conflicts, "safe_options": options,
            "message": _describe(conflicts, options)}


def _describe(conflicts: list[dict[str, Any]], options: list[dict[str, Any]]) -> str:
    if not conflicts:
        return "No labware in the way of this grip."
    where = "; ".join(
        f"{c['item']} on the {c['side']} at the {c['at']} (gripper {c['part']}, "
        f"{c['above_grip_mm']:+.1f} mm from the grip height)" for c in conflicts)
    if options:
        best = options[0]
        advice = (f"Use a {best['grip']} grip with the gripper facing the deck's {best['facing']}: "
                  f"grip_width={best['grip_width']}, grip_inverse={str(best['grip_inverse']).lower()}.")
    else:
        advice = "No grip direction is clear: use CO-RE grips, or move the labware in the way first."
    return f"The gripper would hit: {where}. {advice}"
