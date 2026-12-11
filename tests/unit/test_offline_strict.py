"""T0-STRICT: strict mode refuses actions the offline simulator does not model."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping
from typing import Any

import pytest

from tests.unit._offline_actions import client_command_actions
from venus_run_planner import OfflineVenus
from venus_run_planner._offline_simulation._ack_only import ACK_ONLY_ACTIONS

# The ``status`` family is dispatched by exact action name, not by prefix, so it is checked per action.
FAMILIES = sorted({action.rpartition(".")[0] for action in client_command_actions()} - {"status"})
STATUS_ACTIONS = sorted(action for action in client_command_actions() if action.startswith("status."))


@pytest.fixture(autouse=True)
def _skip_request_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    # Request validation rejects an unregistered action before the dispatch this file is about.
    def skip_validation(action: str, parameters: Mapping[str, Any] | None, *, strict: bool) -> Mapping[str, Any]:
        return {}

    monkeypatch.setattr("venus_run_planner.offline.prepare_request", skip_validation)


@pytest.fixture
def dispatched(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The family dispatchers (``_simulate_*``) OfflineVenus calls, in order."""
    calls: list[str] = []

    def spy(name: str, original: Callable[..., Any]) -> Callable[..., Any]:
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            calls.append(name)
            return original(*args, **kwargs)

        return wrapper

    for name in dir(OfflineVenus):
        if name.startswith("_simulate_"):
            monkeypatch.setattr(OfflineVenus, name, spy(name, getattr(OfflineVenus, name)))
    return calls


def _simulate_unknown_operation(action: str) -> None:
    OfflineVenus(strict=True)._simulate({"category": None, "action": action, "parameters": {}})


@pytest.mark.parametrize("family", FAMILIES)
def test_t0_strict_an_unknown_operation_in_every_family_raises_from_its_dispatcher(
    family: str, dispatched: list[str]
) -> None:
    action = f"{family}.doesNotExist"

    with pytest.raises(NotImplementedError, match=action):
        _simulate_unknown_operation(action)

    assert dispatched, f"no dispatcher handles the family {family!r}; it fell through to the unknown-action else"


@pytest.mark.parametrize("action", STATUS_ACTIONS)
def test_t0_strict_every_status_action_reaches_a_dispatcher(action: str, dispatched: list[str]) -> None:
    with contextlib.suppress(Exception):  # empty parameters may fail inside the dispatcher; only the routing counts
        _simulate_unknown_operation(action)

    assert dispatched, f"no dispatcher handles {action!r}; it fell through to the unknown-action else"


def test_t0_strict_an_unknown_family_reaches_no_dispatcher(dispatched: list[str]) -> None:
    with pytest.raises(NotImplementedError, match=r"bogusFamily\.doesNotExist"):
        _simulate_unknown_operation("bogusFamily.doesNotExist")

    assert not dispatched


def test_t0_strict_an_unknown_operation_returns_an_empty_response_when_not_strict() -> None:
    offline = OfflineVenus()

    assert offline._simulate({"category": None, "action": "autoload.doesNotExist", "parameters": {}}) == {}


def test_t0_strict_an_ack_only_action_returns_an_empty_response() -> None:
    offline = OfflineVenus(strict=True)

    assert offline._simulate({"category": None, "action": "autoload.moveTo", "parameters": {}}) == {}


def test_t0_strict_no_ack_only_entry_is_stale() -> None:
    assert set(ACK_ONLY_ACTIONS) <= client_command_actions()
