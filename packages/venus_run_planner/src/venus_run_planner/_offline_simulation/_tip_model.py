"""The tip model: per-slot tip state for every tip rack, grouped into VENUS tip pools (spec section 3.4, A4).

Every tip counter, pickup and eject in the simulator reads and writes :class:`TipModel`. Counts are always derived
from slot state, never kept separately. The model knows nothing about VENUS request or response shapes; handlers
translate :class:`TipRuleError` into their own family's VENUS failure codes.

Racks are keyed through :func:`labware_key` (the deck model's V-A1 name policy) and keep their wells in definition
order, which is column-major for the synthetic definitions.

Provisional policies, each pending a VENUS capture (spec section 7):

- Pool pickup order (V-C1): racks in the order they joined the pool, wells in rack order, skipping slots that hold
  no tip. Channel-to-row alignment is not modeled.
- Returned tips (V-C3): ``return_to_pool`` puts tips back in the given slots when they are empty, otherwise in the
  pool's first empty slots. A returned slot is :attr:`TipSlot.USED_RETURNED` and counts as available.
- Adding a rack to a pool (V-C5) appends its tips and leaves the pool's other slots alone.
- Head footprints (V-E1): an MPH pickup takes the first rack in pool order whose slots at all the footprint's
  wells hold a tip.
- ``set_available``: the listed wells hold tips, every other slot of every rack in the pool is empty.
- Unregistered pools: a pool with no racks (for example one created by ``initializeTipCounter`` or the
  ``tip_pool_counts`` constructor argument) is backed by an off-deck virtual rack named :func:`virtual_rack_name`.
  The virtual rack is dropped, with its consumed state, when the first real rack joins the pool; tips picked from it
  can then only go back through ``return_to_pool`` with no origin. A virtual rack has no geometry, so an MPH
  footprint on it takes any tips that are present.
- Pool names are case-sensitive (the old integer maps were); whether VENUS agrees is part of V-A1. A pool's tip type
  is set by whatever creates it first, and later racks of another type join without complaint.

Handlers map head geometry (MPH96 rows/cols, MPH384 quadrants) to well ids themselves; the model has none. They
must not hold on to :class:`SimTipRack` or :class:`TipPool` objects across commands, since ``restore`` replaces them.
"""

from __future__ import annotations

import enum
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from venus_run_planner._offline_simulation._deck_model import labware_key


class TipSlot(enum.Enum):
    """What one rack position holds."""

    PRESENT = "present"
    EMPTY = "empty"
    USED_RETURNED = "used_returned"

    @property
    def has_tip(self) -> bool:
        """Whether a tip can be picked up from this slot."""
        return self is not TipSlot.EMPTY


class TipErrorKind(enum.Enum):
    """Why a tip operation was refused. Handlers map each kind to their family's VENUS code."""

    NOT_ENOUGH_TIPS = "not_enough_tips"
    SLOT_EMPTY = "slot_empty"
    SLOT_OCCUPIED = "slot_occupied"
    UNKNOWN_RACK = "unknown_rack"
    UNKNOWN_WELL = "unknown_well"
    UNKNOWN_POOL = "unknown_pool"
    RACK_EXISTS = "rack_exists"
    POOL_FULL = "pool_full"
    DUPLICATE_SLOT = "duplicate_slot"


class TipRuleError(Exception):
    """A tip operation broke a model rule. The model is unchanged when this is raised."""

    def __init__(self, message: str, kind: TipErrorKind) -> None:
        super().__init__(message)
        self.message = message
        self.kind = kind


TipPosition = tuple[str, str]
"""``(rack name, well id)``."""


def virtual_rack_name(pool: str) -> str:
    """Return the name of the off-deck rack that backs a pool with no registered racks."""
    return f"{pool}__virtual"


@dataclass
class SimTipRack:
    """Slot state of one tip rack. Named to avoid the SDK's unrelated ``TipRackState`` wire model."""

    name: str
    tip_type: int
    pool: str
    slots: dict[str, TipSlot]
    virtual: bool = False

    def wells_with_tips(self) -> list[str]:
        """Return the wells that hold a tip, in rack order."""
        return [well for well, slot in self.slots.items() if slot.has_tip]

    def empty_wells(self) -> list[str]:
        """Return the wells that hold no tip, in rack order."""
        return [well for well, slot in self.slots.items() if not slot.has_tip]


@dataclass
class TipPool:
    """A named, ordered group of racks."""

    name: str
    tip_type: int
    racks: list[str] = field(default_factory=list)
    """Rack keys in the order they joined the pool."""


class TipModel:
    """Per-slot tip state for every rack and pool."""

    def __init__(self) -> None:
        self._racks: dict[str, SimTipRack] = {}
        self._pools: dict[str, TipPool] = {}

    # Racks and pools

    def add_rack(self, pool: str, rack: str, tip_type: int, wells: Sequence[str]) -> None:
        """Register a full rack and append it to ``pool``, creating the pool if needed (V-C5).

        Raises:
            TipRuleError: ``RACK_EXISTS`` if a rack with that name is already registered.
        """
        key = labware_key(rack)
        if key in self._racks:
            raise TipRuleError(f"tip rack {rack!r} already exists", TipErrorKind.RACK_EXISTS)
        tip_pool = self._pools.setdefault(pool, TipPool(pool, tip_type))
        self._drop_virtual(tip_pool)
        self._racks[key] = SimTipRack(rack, tip_type, pool, dict.fromkeys(wells, TipSlot.PRESENT))
        tip_pool.racks.append(key)

    def remove_rack(self, rack: str) -> None:
        """Forget a rack. Its pool stays, possibly with no racks. Unknown racks are ignored."""
        removed = self._racks.pop(labware_key(rack), None)
        if removed is not None:
            self._pools[removed.pool].racks.remove(labware_key(rack))

    def ensure_pool(self, pool: str, capacity: int, tip_type: int, available: int | None = None) -> None:
        """Make sure ``pool`` has racks.

        A new pool, or a known pool whose racks were all removed, gets a virtual rack of ``capacity`` slots (wells
        ``"1"``..), the first ``available`` of them (default: all) holding a tip. A pool with racks is left alone.
        """
        tip_pool = self._pools.setdefault(pool, TipPool(pool, tip_type))
        if tip_pool.racks:
            return
        name = virtual_rack_name(pool)
        filled = capacity if available is None else min(max(available, 0), capacity)
        slots = {str(index): TipSlot.PRESENT if index <= filled else TipSlot.EMPTY for index in range(1, capacity + 1)}
        self._racks[labware_key(name)] = SimTipRack(name, tip_type, pool, slots, True)
        tip_pool.racks.append(labware_key(name))

    def has_pool(self, pool: str) -> bool:
        """Whether ``pool`` is known. Pickups from unknown pools are not tracked."""
        return pool in self._pools

    def has_rack(self, rack: str) -> bool:
        """Whether ``rack`` is a registered tip rack."""
        return labware_key(rack) in self._racks

    def pool_names(self) -> list[str]:
        """Return every pool name, in creation order."""
        return list(self._pools)

    def pool(self, pool: str) -> TipPool:
        """Return a pool. Raises ``UNKNOWN_POOL``."""
        try:
            return self._pools[pool]
        except KeyError:
            raise TipRuleError(f"tip pool {pool!r} not found", TipErrorKind.UNKNOWN_POOL) from None

    def rack(self, rack: str) -> SimTipRack:
        """Return a rack. Raises ``UNKNOWN_RACK``."""
        try:
            return self._racks[labware_key(rack)]
        except KeyError:
            raise TipRuleError(f"tip rack {rack!r} not found", TipErrorKind.UNKNOWN_RACK) from None

    def racks_in(self, pool: str) -> list[SimTipRack]:
        """Return the pool's racks in pool order."""
        return [self._racks[key] for key in self.pool(pool).racks]

    # Counters (all derived from slots)

    def available(self, pool: str) -> dict[str, list[str]]:
        """Return ``{rack name: wells holding a tip}`` for every rack in the pool, in pool order."""
        return {rack.name: rack.wells_with_tips() for rack in self.racks_in(pool)}

    def empty(self, pool: str) -> dict[str, list[str]]:
        """Return ``{rack name: empty wells}`` for every rack in the pool, in pool order."""
        return {rack.name: rack.empty_wells() for rack in self.racks_in(pool)}

    def available_count(self, pool: str) -> int:
        """Return how many tips the pool holds."""
        return sum(len(wells) for wells in self.available(pool).values())

    def capacity(self, pool: str) -> int:
        """Return how many slots the pool's racks have."""
        return sum(len(rack.slots) for rack in self.racks_in(pool))

    def consumed_count(self, pool: str) -> int:
        """Return how many of the pool's slots hold no tip."""
        return self.capacity(pool) - self.available_count(pool)

    def tip_type(self, pool: str) -> int:
        """Return the pool's tip type."""
        return self.pool(pool).tip_type

    def set_count(self, pool: str, count: int) -> None:
        """Fill the first ``count`` slots in pool order and empty the rest (``setTipCounter`` by number)."""
        remaining = max(count, 0)
        for rack in self.racks_in(pool):
            slots = {}
            for well in rack.slots:
                slots[well] = TipSlot.PRESENT if remaining > 0 else TipSlot.EMPTY
                remaining -= 1
            rack.slots = slots

    def reset(self, pool: str) -> None:
        """Fill every slot in the pool."""
        for rack in self.racks_in(pool):
            rack.slots = dict.fromkeys(rack.slots, TipSlot.PRESENT)

    def set_available(self, pool: str, available: Mapping[str, Iterable[str]]) -> None:
        """Make exactly the listed ``{rack: wells}`` hold tips in ``pool``; every other slot is emptied.

        Raises:
            TipRuleError: ``UNKNOWN_RACK`` if a rack is not in the pool, ``UNKNOWN_WELL`` for a well it lacks.
        """
        racks = {key: self._racks[key] for key in self.pool(pool).racks}
        wanted: dict[str, set[str]] = {}
        for name, wells in available.items():
            key = labware_key(name)
            if key not in racks:
                raise TipRuleError(f"tip rack {name!r} is not in pool {pool!r}", TipErrorKind.UNKNOWN_RACK)
            wanted.setdefault(key, set()).update(wells)
            missing = wanted[key] - racks[key].slots.keys()
            if missing:
                raise TipRuleError(f"tip rack {name!r} has no well {min(missing)!r}", TipErrorKind.UNKNOWN_WELL)
        for key, rack in racks.items():
            keep = wanted.get(key, set())
            rack.slots = {well: TipSlot.PRESENT if well in keep else TipSlot.EMPTY for well in rack.slots}

    # Pickup and return

    def take_from_pool(self, pool: str, count: int) -> list[TipPosition]:
        """Take ``count`` tips from ``pool`` in pool order (V-C1) and return where they came from.

        Raises:
            TipRuleError: ``UNKNOWN_POOL``, or ``NOT_ENOUGH_TIPS`` (nothing is taken).
        """
        if count < 0:
            raise ValueError(f"cannot take {count} tips")
        picked: list[TipPosition] = []
        for rack in self.racks_in(pool):
            picked.extend((rack.name, well) for well in rack.wells_with_tips()[: count - len(picked)])
        if len(picked) < count:
            raise TipRuleError(
                f"tip pool {pool!r} has {len(picked)} tips, {count} needed", TipErrorKind.NOT_ENOUGH_TIPS
            )
        self._set(picked, TipSlot.EMPTY)
        return picked

    def take_positions(self, positions: Sequence[TipPosition]) -> None:
        """Take the tips at explicit positions (V-C2).

        Raises:
            TipRuleError: ``UNKNOWN_RACK``, ``UNKNOWN_WELL`` or ``SLOT_EMPTY`` (nothing is taken).
        """
        if len(set(map(self._key, positions))) < len(positions):
            raise TipRuleError("the same slot was given twice", TipErrorKind.DUPLICATE_SLOT)
        for rack, well in positions:
            if not self._slot(rack, well).has_tip:
                raise TipRuleError(f"no tip at {rack!r} {well!r}", TipErrorKind.SLOT_EMPTY)
        self._set(positions, TipSlot.EMPTY)

    def take_footprint(self, pool: str, wells: Sequence[str]) -> list[TipPosition]:
        """Take the tips at ``wells`` from the first rack in pool order that holds all of them (V-E1).

        A virtual rack has no geometry and gives any ``len(wells)`` tips it holds. An empty ``wells`` takes nothing.

        Returns:
            Where the tips came from, in ``wells`` order for a real rack.

        Raises:
            TipRuleError: ``UNKNOWN_POOL``, ``DUPLICATE_SLOT``, or ``NOT_ENOUGH_TIPS`` if no rack holds the whole
                footprint.
        """
        racks = self.racks_in(pool)
        if not wells:
            return []
        if len(set(wells)) < len(wells):
            raise TipRuleError("the same well was given twice", TipErrorKind.DUPLICATE_SLOT)
        for rack in racks:
            if rack.virtual:
                taken = rack.wells_with_tips()[: len(wells)]
            elif all(rack.slots.get(well, TipSlot.EMPTY).has_tip for well in wells):
                taken = list(wells)
            else:
                continue
            if len(taken) == len(wells):
                positions = [(rack.name, well) for well in taken]
                self._set(positions, TipSlot.EMPTY)
                return positions
        raise TipRuleError(
            f"no rack in tip pool {pool!r} holds a full {len(wells)}-tip footprint", TipErrorKind.NOT_ENOUGH_TIPS
        )

    def return_to_positions(self, positions: Sequence[TipPosition]) -> None:
        """Put tips back at explicit positions, which must be empty (``return`` and ``positions`` eject modes).

        Raises:
            TipRuleError: ``UNKNOWN_RACK``, ``UNKNOWN_WELL`` or ``SLOT_OCCUPIED`` (nothing is returned).
        """
        if len(set(map(self._key, positions))) < len(positions):
            raise TipRuleError("the same slot was given twice", TipErrorKind.DUPLICATE_SLOT)
        for rack, well in positions:
            if self._slot(rack, well).has_tip:
                raise TipRuleError(f"{rack!r} {well!r} already holds a tip", TipErrorKind.SLOT_OCCUPIED)
        self._set(positions, TipSlot.USED_RETURNED)

    def return_to_pool(self, pool: str, origins: Sequence[TipPosition | None]) -> list[TipPosition]:
        """Return one tip per entry of ``origins`` to ``pool`` (V-C3) and return where each went.

        A tip goes back to its origin when that slot is in the pool and empty. The others then fill the pool's first
        remaining empty slots. The result is in ``origins`` order.

        Raises:
            TipRuleError: ``UNKNOWN_POOL``, or ``POOL_FULL`` if the pool has too few empty slots.
        """
        racks = self.racks_in(pool)
        free = [(rack.name, well) for rack in racks for well in rack.empty_wells()]
        free_keys = {self._key(position): position for position in free}
        placed: list[TipPosition | None] = []
        for origin in origins:
            placed.append(free_keys.pop(self._key(origin), None) if origin is not None else None)
        fallback = iter([position for position in free if self._key(position) in free_keys])
        result: list[TipPosition] = []
        for target in placed:
            if target is None:
                target = next(fallback, None)
                if target is None:
                    raise TipRuleError(f"tip pool {pool!r} has no empty slot", TipErrorKind.POOL_FULL)
            result.append(target)
        self._set(result, TipSlot.USED_RETURNED)
        return result

    # Snapshots

    def clone(self) -> TipModel:
        """Return an independent copy."""
        copy = TipModel()
        copy.restore(self)
        return copy

    def restore(self, other: TipModel) -> None:
        """Replace this model's state with a copy of ``other``'s."""
        self._racks = {
            key: SimTipRack(rack.name, rack.tip_type, rack.pool, dict(rack.slots), rack.virtual)
            for key, rack in other._racks.items()
        }
        self._pools = {name: TipPool(pool.name, pool.tip_type, list(pool.racks)) for name, pool in other._pools.items()}

    # Internals

    @staticmethod
    def _key(position: TipPosition) -> TipPosition:
        return labware_key(position[0]), position[1]

    def _slot(self, rack: str, well: str) -> TipSlot:
        slots = self.rack(rack).slots
        if well not in slots:
            raise TipRuleError(f"tip rack {rack!r} has no well {well!r}", TipErrorKind.UNKNOWN_WELL)
        return slots[well]

    def _set(self, positions: Iterable[TipPosition], slot: TipSlot) -> None:
        for rack, well in positions:
            self._racks[labware_key(rack)].slots[well] = slot

    def _drop_virtual(self, pool: TipPool) -> None:
        for key in [key for key in pool.racks if self._racks[key].virtual]:
            pool.racks.remove(key)
            del self._racks[key]
