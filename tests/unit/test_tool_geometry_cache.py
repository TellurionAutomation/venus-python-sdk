"""Geometry lookups are reused until an action that could move labware is sent."""

from types import SimpleNamespace

import pytest

from hamilton_venus.mixins._tool_context import cached
from hamilton_venus.venus_client import VenusClient, _leaves_deck_unchanged


@pytest.mark.parametrize(
    "action",
    ["channels.1mL.aspirate", "status.getLabwareCoordinates", "labware.getLabwareParamsFromID",
     "firmware.command", "tipPool.resetTipCounter", "transport.iswap.isHoldingLabware"],
)
def test_actions_that_leave_the_deck_alone(action):
    assert _leaves_deck_unchanged(action)


@pytest.mark.parametrize(
    "action",
    [
        "status.connect", "labware.addCarrier", "labware.moveLabware",
        "transport.iswap.getPlate", "deck.load", "autoload.unloadCarrier",
    ],
)
def test_actions_that_may_change_the_deck(action):
    assert not _leaves_deck_unchanged(action)


def test_value_is_fetched_again_only_after_a_deck_change():
    venus = SimpleNamespace(deck_revision=0)
    client = SimpleNamespace(_connected_instrument=SimpleNamespace(venus=venus))
    calls = []

    def fetch():
        calls.append(1)
        return len(calls)

    assert cached(client, ("k",), fetch) == 1
    assert cached(client, ("k",), fetch) == 1
    venus.deck_revision += 1
    assert cached(client, ("k",), fetch) == 2


def test_nothing_is_cached_without_a_revision_counter():
    calls = []
    client = SimpleNamespace()
    cached(client, ("k",), lambda: calls.append(1))
    cached(client, ("k",), lambda: calls.append(1))
    assert len(calls) == 2


@pytest.mark.parametrize(
    ("action", "changes"),
    [("liquidClass.getLiquidClass", 0), ("liquidClass.updateLiquidClass", 1), ("liquidClass.pullLiquidClasses", 1),
     ("channels.1mL.aspirate", 0)],
)
def test_only_liquid_class_changes_bump_the_liquid_revision(action, changes):
    client = VenusClient("http://localhost:1")
    client._note_deck_change(action)
    assert client.liquid_revision == changes
