"""The deck model: the single source of truth for which labware exists and where it is.

Every simulator handler that reads or writes labware placement (deck status, transport, autoload, tracking,
teaching, saved decks) goes through :class:`DeckModel`. The model knows nothing about VENUS request or response
shapes; handlers translate :class:`DeckRuleError` into VENUS-shaped failures.

Provisional policies, each pending a VENUS capture (spec section 7):

- Name case (V-A1): names are stored as given, compared case-insensitively through :func:`labware_key`, and
  returned in the stored form.
- Stacking (V-A2): see :data:`KNOWN_STACKS`. Placing at an occupied site stacks only known combinations and
  otherwise raises ``ERR_SITE_OCCUPIED`` in strict mode. An explicit :class:`On` of an unknown combination
  raises ``ERR_STACKING`` in strict mode. Outside strict mode both warn and stack.
- Return codes (V-A2, V-A3): the ``ERR_*`` constants below are placeholders until VENUS's codes are captured.
- Carrier sites and track width (V-A2, V-F1): read from the definition's ``sites`` and ``trackWidth`` keys,
  whose real VENUS schema is not captured yet.
"""

from __future__ import annotations

import warnings
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from venus_run_planner._offline_simulation._requests import OfflineFidelityWarning

ERR_LABWARE_NOT_FOUND: Final = 6101
ERR_LABWARE_EXISTS: Final = 6110
ERR_INVALID_PLACEMENT: Final = 6111
ERR_SITE_OCCUPIED: Final = 6112
ERR_STACKING: Final = 6113
ERR_TRACK_OCCUPIED: Final = 6114
ERR_TOOL_BUSY: Final = 6115
ERR_POSITION_NOT_FOUND: Final = 6116

CARRIER_KINDS: Final = frozenset({"carrier", "tube_carrier"})
TRACK_COUNT: Final = 54

KNOWN_STACKS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("plate", "lid"),
        ("reservoir", "lid"),
        ("tip_rack", "tip_rack"),
        ("tip_support", "tip_rack"),
    }
)
"""``(base kind, top kind)`` pairs known to stack. Provisional until capture V-A2."""


def labware_key(name: str) -> str:
    """Return the comparison key for a labware name (the V-A1 case policy, applied in one place)."""
    return name.casefold()


def carrier_site_ids(definition: Mapping[str, Any]) -> list[str]:
    """Return the site ids a carrier definition declares, in definition order.

    Reads ``definition["sites"]``, a list of site ids or of mappings with an ``id`` key. A definition without
    sites has none.
    """
    sites = definition.get("sites") or []
    return [str(site["id"]) if isinstance(site, Mapping) else str(site) for site in sites]


def carrier_track_width(definition: Mapping[str, Any]) -> int:
    """Return how many tracks a carrier occupies, from ``definition["trackWidth"]`` (default 1)."""
    return max(1, int(definition.get("trackWidth", 1)))


@dataclass(frozen=True)
class Track:
    """A carrier placed on the deck with its left edge on ``left_track``."""

    left_track: int


@dataclass(frozen=True)
class Site:
    """The bottom of the stack on one carrier site. ``carrier`` is a :func:`labware_key`."""

    carrier: str
    site: str


@dataclass(frozen=True)
class On:
    """Stacked directly on another labware item. ``base`` is a :func:`labware_key`."""

    base: str


@dataclass(frozen=True)
class Held:
    """Held by a transport tool, such as ``"transport.iswap"``."""

    tool: str


@dataclass(frozen=True)
class Waste:
    """Discarded to waste. The item still exists but occupies no site."""


Placement = Track | Site | On | Held | Waste


@dataclass(frozen=True)
class LabwareItem:
    """One labware item. ``name`` is stored as given. Placements are held by :class:`DeckModel`."""

    name: str
    kind: str
    definition: dict[str, Any]

    @property
    def key(self) -> str:
        """The item's comparison key."""
        return labware_key(self.name)


class DeckRuleError(Exception):
    """A deck operation broke a placement rule. Handlers turn it into a VENUS error response."""

    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass
class DeckModel:
    """Labware items and their placements, with existence, site, occupancy and stacking checks.

    A stack on a carrier site is a chain: the bottom item has a :class:`Site` placement and each item above it
    is :class:`On` the one below. Moving an item (:meth:`place`, :meth:`move`) carries everything stacked on it.
    To move a lid separately (holdLid), a handler moves the lid itself. Carriers take a :class:`Track` placement
    or none. The model holds the placements, and every change goes through validation. A transport tool's
    origin for ``returnLabware`` is the handler's state (``OfflineTransportState.origin``), not the model's.
    Items are immutable and definitions are shared, not copied, by :meth:`clone`; treat definitions as
    immutable.
    """

    strict: bool = True
    track_count: int = TRACK_COUNT
    _items: dict[str, LabwareItem] = field(default_factory=dict)
    _placements: dict[str, Placement | None] = field(default_factory=dict)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and labware_key(name) in self._items

    def items(self) -> list[LabwareItem]:
        """Return every item in insertion order."""
        return list(self._items.values())

    def get(self, name: str) -> LabwareItem | None:
        """Return the item with this name (any case), or ``None``."""
        return self._items.get(labware_key(name))

    def require(self, name: str) -> LabwareItem:
        """Return the item with this name, raising :class:`DeckRuleError` if it does not exist."""
        item = self.get(name)
        if item is None:
            raise DeckRuleError(f"labware {name!r} not found", ERR_LABWARE_NOT_FOUND)
        return item

    def of_kind(self, *kinds: str) -> list[LabwareItem]:
        """Return the items of the given kinds in insertion order."""
        return [item for item in self._items.values() if item.kind in kinds]

    def add(self, item: LabwareItem, placement: Placement | None = None) -> Placement | None:
        """Add a new item, optionally placing it. Nothing changes if validation fails.

        Returns:
            The resolved placement (a :class:`Site` on an occupied site resolves to :class:`On` its top item).
        """
        if item.key in self._items:
            raise DeckRuleError(f"labware {item.name!r} already exists", ERR_LABWARE_EXISTS)
        resolved = None if placement is None else self._resolve(item, placement)
        self._items[item.key] = item
        self._placements[item.key] = resolved
        return resolved

    def place(self, name: str, placement: Placement) -> Placement:
        """Place an existing item (placed or not) and everything stacked on it. Validates, then moves.

        Moving an item carries everything stacked on it. To move a lid separately, move the lid itself.

        Returns:
            The resolved placement.
        """
        item = self.require(name)
        resolved = self._resolve(item, placement)
        self._placements[item.key] = resolved
        return resolved

    move = place

    def unplace(self, name: str) -> None:
        """Clear an item's placement. Items on it stay attached, so a carrier keeps the labware on its sites."""
        self._placements[self.require(name).key] = None

    def placement_of(self, name: str) -> Placement | None:
        """Return an item's placement, or ``None`` if it is unplaced."""
        return self._placements[self.require(name).key]

    def remove(self, name: str) -> list[LabwareItem]:
        """Remove an item and everything on or in it (stacked items, and labware on a carrier's sites).

        Returns:
            The removed items, the named item first.
        """
        item = self.require(name)
        removed = [item, *self.descendants(item.name)]
        for each in removed:
            del self._items[each.key]
            del self._placements[each.key]
        return removed

    def children(self, name: str) -> list[LabwareItem]:
        """Return the items directly on an item: those stacked on it, or at the bottom of its sites."""
        key = labware_key(name)
        return [item for item in self._items.values() if self._parent_key(item) == key]

    def descendants(self, name: str) -> list[LabwareItem]:
        """Return every item on or in an item, depth first."""
        found: list[LabwareItem] = []
        for child in self.children(name):
            found.append(child)
            found.extend(self.descendants(child.name))
        return found

    def sites(self, carrier: str) -> list[str]:
        """Return a carrier's site ids from its definition."""
        item = self.require(carrier)
        if item.kind not in CARRIER_KINDS:
            raise DeckRuleError(f"labware {item.name!r} is not a carrier", ERR_INVALID_PLACEMENT)
        return carrier_site_ids(item.definition)

    def stack(self, carrier: str, site: str) -> list[LabwareItem]:
        """Return the items on a carrier site, bottom to top. An empty site gives an empty list."""
        key = labware_key(carrier)
        bottom = self._item_at(Site(key, site))
        chain: list[LabwareItem] = []
        while bottom is not None:
            chain.append(bottom)
            bottom = self._item_at(On(bottom.key))
        return chain

    def top(self, carrier: str, site: str) -> LabwareItem | None:
        """Return the top item on a carrier site, or ``None`` if it is empty."""
        chain = self.stack(carrier, site)
        return chain[-1] if chain else None

    def location(self, name: str) -> tuple[str, str] | None:
        """Return ``(carrier name, site)`` for an item on a carrier site, following stacks down.

        Returns ``None`` for carriers, unplaced, held and wasted items.
        """
        placement = self.placement_of(name)
        while isinstance(placement, On):
            placement = self._placements[placement.base]
        if isinstance(placement, Site):
            return self._items[placement.carrier].name, placement.site
        return None

    def held_by(self, tool: str) -> LabwareItem | None:
        """Return the item a transport tool holds, or ``None``."""
        return self._item_at(Held(tool))

    def occupied_tracks(self) -> list[int]:
        """Return the deck tracks covered by placed carriers, sorted."""
        tracks: set[int] = set()
        for item, placement in self._track_placements():
            tracks.update(self._tracks_covered(item, placement))
        return sorted(tracks)

    def carrier_at_track(self, track: int) -> LabwareItem | None:
        """Return the carrier covering a deck track (any of the tracks its width spans), or ``None``."""
        return next(
            (item for item, placement in self._track_placements() if track in self._tracks_covered(item, placement)),
            None,
        )

    def track_of(self, name: str) -> int | None:
        """Return the left track of a carrier on the deck, or ``None`` if the item is not on a track."""
        placement = self.placement_of(name)
        return placement.left_track if isinstance(placement, Track) else None

    def clone(self) -> DeckModel:
        """Return an independent copy for snapshots. Items and definitions are shared; both are immutable."""
        return DeckModel(
            strict=self.strict,
            track_count=self.track_count,
            _items=dict(self._items),
            _placements=dict(self._placements),
        )

    def restore(self, other: DeckModel) -> None:
        """Replace this model's items and placements in place with an independent copy of ``other``'s.

        Holders of a reference to this model see the restored state. Pair with :meth:`clone` for snapshots.
        ``strict`` and ``track_count`` are configuration, not state, and are left unchanged.
        """
        self._items = dict(other._items)
        self._placements = dict(other._placements)

    def _item_at(self, placement: Placement) -> LabwareItem | None:
        return next((item for item in self._items.values() if self._placements[item.key] == placement), None)

    def _parent_key(self, item: LabwareItem) -> str | None:
        placement = self._placements[item.key]
        if isinstance(placement, On):
            return placement.base
        if isinstance(placement, Site):
            return placement.carrier
        return None

    def _track_placements(self) -> list[tuple[LabwareItem, Track]]:
        return [
            (item, placement)
            for item in self._items.values()
            if isinstance(placement := self._placements[item.key], Track)
        ]

    def _resolve(self, item: LabwareItem, placement: Placement) -> Placement:
        if isinstance(placement, Track):
            return self._resolve_track(item, placement)
        if item.kind in CARRIER_KINDS:
            raise DeckRuleError(f"carrier {item.name!r} can only be placed on a track", ERR_INVALID_PLACEMENT)
        if isinstance(placement, Site):
            return self._resolve_site(item, placement)
        if isinstance(placement, On):
            return self._resolve_on(item, placement)
        if isinstance(placement, Held):
            holder = self.held_by(placement.tool)
            if holder is not None and holder.key != item.key:
                raise DeckRuleError(f"{placement.tool} is already holding {holder.name!r}", ERR_TOOL_BUSY)
        return placement

    def _resolve_track(self, item: LabwareItem, placement: Track) -> Track:
        if item.kind not in CARRIER_KINDS:
            raise DeckRuleError(f"only carriers can be placed on a track, not {item.name!r}", ERR_INVALID_PLACEMENT)
        covered = self._tracks_covered(item, placement)
        if covered[0] < 1 or covered[-1] > self.track_count:
            raise DeckRuleError(
                f"carrier {item.name!r} at track {placement.left_track} does not fit on the deck",
                ERR_INVALID_PLACEMENT,
            )
        for other, other_placement in self._track_placements():
            overlap = set(covered) & set(self._tracks_covered(other, other_placement))
            if other.key != item.key and overlap:
                raise DeckRuleError(f"track {min(overlap)} is occupied by {other.name!r}", ERR_TRACK_OCCUPIED)
        return placement

    def _resolve_site(self, item: LabwareItem, placement: Site) -> Placement:
        carrier = self.require(placement.carrier)
        if placement.site not in self.sites(carrier.name):
            raise DeckRuleError(f"carrier {carrier.name!r} has no site {placement.site!r}", ERR_INVALID_PLACEMENT)
        canonical = Site(carrier.key, placement.site)
        moving = self._moving_keys(item)
        chain = [entry for entry in self.stack(carrier.name, placement.site) if entry.key not in moving]
        if not chain:
            return canonical
        top = chain[-1]
        if (top.kind, item.kind) not in KNOWN_STACKS:
            message = f"site {placement.site!r} of {carrier.name!r} is occupied by {top.kind} {top.name!r}"
            self._reject_or_warn(message, ERR_SITE_OCCUPIED)
        return On(top.key)

    def _resolve_on(self, item: LabwareItem, placement: On) -> On:
        base = self.require(placement.base)
        moving = self._moving_keys(item)
        if base.key in moving:
            raise DeckRuleError(f"labware {item.name!r} cannot be placed on itself", ERR_STACKING)
        if base.kind in CARRIER_KINDS:
            raise DeckRuleError(f"{item.name!r} cannot be stacked on carrier {base.name!r}", ERR_INVALID_PLACEMENT)
        if self.location(base.name) is None:
            raise DeckRuleError(f"labware {base.name!r} is not on a carrier site", ERR_INVALID_PLACEMENT)
        top = [entry for entry in [base, *self._above(base)] if entry.key not in moving][-1]
        if (top.kind, item.kind) not in KNOWN_STACKS:
            message = f"stacking {item.kind} {item.name!r} on {top.kind} {top.name!r} is not a known combination"
            self._reject_or_warn(message, ERR_STACKING)
        return On(top.key)

    def _reject_or_warn(self, message: str, code: int) -> None:
        if self.strict:
            raise DeckRuleError(message, code)
        # Call chain: caller -> add/place -> _resolve -> _resolve_site/_resolve_on -> here.
        warnings.warn(f"{message}; allowed because strict mode is off", OfflineFidelityWarning, stacklevel=5)

    def _moving_keys(self, item: LabwareItem) -> set[str]:
        """Keys of an item and everything that moves with it. Empty for an item not yet added."""
        if item.key not in self._items:
            return set()
        return {item.key, *(each.key for each in self.descendants(item.name))}

    def _above(self, base: LabwareItem) -> list[LabwareItem]:
        chain: list[LabwareItem] = []
        current = base
        while (nxt := self._item_at(On(current.key))) is not None:
            chain.append(nxt)
            current = nxt
        return chain

    @staticmethod
    def _tracks_covered(item: LabwareItem, placement: Track) -> list[int]:
        width = carrier_track_width(item.definition)
        return list(range(placement.left_track, placement.left_track + width))
