"""Cleanup after an aborted run, and readable operator error messages."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

from hamilton_venus._internal._async_instrument_client import _AsyncInstrumentClient
from hamilton_venus._internal._base_instrument_client import _InstrumentSyncClientBase
from hamilton_venus._internal._signalr_listener import _SignalRListener
from hamilton_venus.models.enums import RunState


def _client(auto_connect):
    client = MagicMock()
    client._auto_connect = auto_connect
    client._deck_name = "constructor_deck"
    return client


def test_recover_from_abort_restarts_and_connects_without_initializing():
    client = _client(auto_connect=False)

    _InstrumentSyncClientBase.recover_from_abort(client, "cleanup_deck")

    assert [c[0] for c in client.method_calls] == ["stop", "start", "instrument_connect"]
    assert client._deck_name == "cleanup_deck"
    client.instrument_connect.assert_called_once_with(initialize=False)


def test_recover_from_abort_leaves_connecting_to_auto_connect():
    client = _client(auto_connect=True)

    _InstrumentSyncClientBase.recover_from_abort(client)

    assert client._deck_name == "constructor_deck"
    client.instrument_connect.assert_not_called()


def test_run_state_is_read_once_the_abort_has_finished():
    client = MagicMock()
    client._config.timeouts.disconnect = 30
    client._venus.get_run_state = AsyncMock(side_effect=[RunState.ABORTING, RunState.TERMINATING, RunState.ABORTED])

    assert asyncio.run(_AsyncInstrumentClient._settled_run_state(client)) == RunState.ABORTED


def _event(message):
    return {
        "uuid": "u",
        "code": "H0:06/71",
        "message": message,
        "detailedErrors": [
            {"uuid": "a", "index": 1, "message": "Not enough liquid"},
            {"uuid": "b", "index": 2, "message": "Not enough liquid"},
        ],
    }


def test_a_code_only_message_is_replaced_by_the_channel_text():
    error = _SignalRListener._parse_instrument_error(_event("H0:06/71"))

    assert (error.message, error.code) == ("Not enough liquid", "H0:06/71")


def test_a_readable_message_is_kept():
    assert _SignalRListener._parse_instrument_error(_event("Pipetting failed")).message == "Pipetting failed"
