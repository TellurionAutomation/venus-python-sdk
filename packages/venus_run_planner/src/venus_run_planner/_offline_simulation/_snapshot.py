"""Capture and restore of the whole mutable state of an offline simulator.

``SimulatorSnapshot`` backs the rollback of a failed command (spec T3-ATOMIC).
``DeckScene`` is the subset of it that a saved deck captures and restores.

Covered (state a command can change):

* deck, tips, ``well_volumes``, ``barcodes``, ``tracked_barcodes``, ``transport_tools``
* ``channels``, ``mph96``, ``mph384``, ``hhs_devices``, ``wxs``
* ``saved_decks`` (a copy of each saved ``DeckScene``), ``saved_layouts``, ``labware_definitions``,
  ``liquid_definitions``, ``layout_transport_tools``, ``labware_name_counter``
* the teaching and front cover fields, ``pip_arm_positions``, ``tadm_modes``
* the flags ``cleanup_disabled``, ``firmware_debug``, ``terminated``, ``tip_pool_logging``, ``instrument_connected``

Not covered, because a failed command must leave them alone or they are configuration: the command log
(``commands``), ``replies``, injected failures (``_failures``), ``unsupported_calls``, the seam, ``_strict``,
``_entered`` and ``channel_count``. A new state attribute belongs in the covered list and in ``capture`` and
``restore``; a new bookkeeping attribute belongs in the excluded one.

A saved deck is a ``DeckScene``: the deck, tips (racks and pools), ``well_volumes``, ``barcodes``,
``tracked_barcodes`` and ``transport_tools`` (held labware, origin, grip offset, parked). Loading one also
reconciles the transport tools' held labware with the deck. It never
touches the saved-deck library (``saved_decks``, ``saved_layouts``), definitions, channel and MPH state,
teaching, front cover, flags or counters.

Models are copied with their own ``clone``; the labware catalog is copied one level deep, so a labware
definition dict must be treated as frozen: replace it, never edit it in place, or rollback will not undo
the edit.

Rollback catches ``BaseException`` on purpose: a caller that catches ``KeyboardInterrupt`` (a notebook
interrupt) must not be left with a half-applied command. The exception is re-raised unchanged.
"""

from __future__ import annotations

import copy
import dataclasses
from dataclasses import dataclass
from typing import Any, TypeVar

from venus_run_planner._offline_simulation._common import (
    OfflineChannelState,
    OfflineHHSState,
    OfflineMPH96State,
    OfflineMPH384State,
    OfflineTransportState,
    OfflineWXSState,
    SimulationSupportMixin,
)
from venus_run_planner._offline_simulation._deck_model import DeckModel
from venus_run_planner._offline_simulation._tip_model import TipModel

_S = TypeVar("_S")
_K = TypeVar("_K")

_SCALAR_ATTRIBUTES = (
    "labware_name_counter",
    "teaching_channel",
    "teaching_needle_loaded",
    "teaching_x",
    "teaching_y",
    "teaching_z",
    "front_cover_closed",
    "front_cover_locked",
    "cleanup_disabled",
    "firmware_debug",
    "terminated",
    "tip_pool_logging",
    "instrument_connected",
)


@dataclass(eq=False)
class _TipsCopy:
    """A private ``TipModel`` copy that compares by state, which ``TipModel`` itself does not."""

    model: TipModel

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, _TipsCopy):
            return NotImplemented
        return self.model._racks == other.model._racks and self.model._pools == other.model._pools


def _copy_state(state: _S) -> _S:
    """Copy a state dataclass, copying its containers one level deep."""
    values = {field.name: copy.copy(getattr(state, field.name)) for field in dataclasses.fields(state)}  # type: ignore[arg-type]
    return type(state)(**values)


def _assign_state(target: Any, source: Any) -> None:
    for field in dataclasses.fields(source):
        setattr(target, field.name, copy.copy(getattr(source, field.name)))


def _copy_states(states: dict[_K, _S]) -> dict[_K, _S]:
    return {key: _copy_state(state) for key, state in states.items()}


def _restore_states(target: dict[_K, _S], saved: dict[_K, _S]) -> None:
    """Restore ``saved`` into ``target``, reusing existing state objects so references to them stay valid."""
    for key in [key for key in target if key not in saved]:
        del target[key]
    for key, state in saved.items():
        if key in target:
            _assign_state(target[key], state)
        else:
            target[key] = _copy_state(state)


def _replace_contents(target: Any, saved: Any) -> None:
    target.clear()
    target.update(saved)


@dataclass(eq=True)
class DeckScene:
    """The deck scene a saved deck holds. Scenes compare equal when the states are equal."""

    deck: DeckModel
    tips: _TipsCopy
    well_volumes: dict[tuple[str, str], float]
    barcodes: dict[str, str]
    tracked_barcodes: dict[tuple[str, str], str]
    transport_tools: dict[str, OfflineTransportState]

    @classmethod
    def capture(cls, sim: SimulationSupportMixin) -> DeckScene:
        """Copy the deck scene of ``sim``."""
        return cls(
            deck=sim.deck.clone(),
            tips=_TipsCopy(sim.tips.clone()),
            well_volumes=dict(sim.well_volumes.items()),
            barcodes=dict(sim.barcodes.items()),
            tracked_barcodes=dict(sim.tracked_barcodes.items()),
            transport_tools=_copy_states(sim.transport_tools),
        )

    def copy(self) -> DeckScene:
        return DeckScene(
            deck=self.deck.clone(),
            tips=_TipsCopy(self.tips.model.clone()),
            well_volumes=dict(self.well_volumes),
            barcodes=dict(self.barcodes),
            tracked_barcodes=dict(self.tracked_barcodes),
            transport_tools=_copy_states(self.transport_tools),
        )

    def restore(self, sim: SimulationSupportMixin) -> None:
        """Put the deck scene of ``sim`` back into this state, in place, leaving this scene reusable."""
        sim.deck.restore(self.deck)
        sim.tips.restore(self.tips.model)
        _replace_contents(sim.well_volumes, self.well_volumes)
        _replace_contents(sim.barcodes, self.barcodes)
        _replace_contents(sim.tracked_barcodes, self.tracked_barcodes)
        _restore_states(sim.transport_tools, self.transport_tools)


@dataclass(eq=True)
class SimulatorSnapshot:
    """An independent copy of everything a command can change. Snapshots compare equal when the states are equal."""

    scene: DeckScene
    channels: dict[str, dict[int, OfflineChannelState]]
    mph96: OfflineMPH96State
    mph384: OfflineMPH384State
    hhs_devices: dict[int, OfflineHHSState]
    wxs: OfflineWXSState
    saved_decks: dict[str, DeckScene]
    saved_layouts: dict[str, dict[str, Any]]
    labware_definitions: dict[str, tuple[dict[str, Any], bool]]
    liquid_definitions: dict[str, dict[str, Any]]
    layout_transport_tools: dict[int, dict[str, Any]]
    pip_arm_positions: dict[int, float]
    tadm_modes: dict[int, dict[str, Any]]
    scalars: dict[str, Any]

    @classmethod
    def capture(cls, sim: SimulationSupportMixin) -> SimulatorSnapshot:
        """Copy the state of ``sim``."""
        return cls(
            scene=DeckScene.capture(sim),
            channels={prefix: _copy_states(states) for prefix, states in sim.channels.items()},
            mph96=_copy_state(sim.mph96),
            mph384=_copy_state(sim.mph384),
            hhs_devices=_copy_states(sim.hhs_devices),
            wxs=_copy_state(sim.wxs),
            saved_decks={name: scene.copy() for name, scene in sim.saved_decks.items()},
            saved_layouts=copy.deepcopy(sim.saved_layouts),
            labware_definitions=dict(sim.labware_definitions),
            liquid_definitions=copy.deepcopy(sim.liquid_definitions),
            layout_transport_tools=copy.deepcopy(sim.layout_transport_tools),
            pip_arm_positions=dict(sim.pip_arm_positions),
            tadm_modes=copy.deepcopy(sim.tadm_modes),
            scalars={name: getattr(sim, name) for name in _SCALAR_ATTRIBUTES},
        )

    def restore(self, sim: SimulationSupportMixin) -> None:
        """Put ``sim`` back into the captured state, in place, leaving this snapshot reusable."""
        self.scene.restore(sim)
        for prefix, states in self.channels.items():
            _restore_states(sim.channels[prefix], states)
        _assign_state(sim.mph96, self.mph96)
        _assign_state(sim.mph384, self.mph384)
        _restore_states(sim.hhs_devices, self.hhs_devices)
        _assign_state(sim.wxs, self.wxs)
        _replace_contents(sim.saved_decks, {name: scene.copy() for name, scene in self.saved_decks.items()})
        _replace_contents(sim.saved_layouts, copy.deepcopy(self.saved_layouts))
        _replace_contents(sim.labware_definitions, self.labware_definitions)
        _replace_contents(sim.liquid_definitions, copy.deepcopy(self.liquid_definitions))
        _replace_contents(sim.layout_transport_tools, copy.deepcopy(self.layout_transport_tools))
        _replace_contents(sim.pip_arm_positions, self.pip_arm_positions)
        _replace_contents(sim.tadm_modes, copy.deepcopy(self.tadm_modes))
        for name, value in self.scalars.items():
            setattr(sim, name, value)
