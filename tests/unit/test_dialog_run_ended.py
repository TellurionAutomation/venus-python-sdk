"""An aborted run closes an open operator dialog."""

from __future__ import annotations

import sys
import threading

import pytest

from hamilton_venus._internal import _run_ended
from hamilton_venus.dialogs import runtime
from hamilton_venus.exceptions import VenusCommandAbortedError

# Stands in for the dialog host: stays open until killed.
_HOST = [sys.executable, "-c", "import time; time.sleep(30)"]


class _Client:
    pass


@pytest.fixture(autouse=True)
def _no_leftover_runs():
    _run_ended._ended.clear()  # clients other tests never stopped
    _run_ended._running.clear()


def test_run_ending_closes_the_dialog() -> None:
    client = _Client()
    timer = threading.Timer(0.5, _run_ended.mark_ended, [client])
    timer.start()
    try:
        with pytest.raises(VenusCommandAbortedError):
            runtime._load()._run_host(_HOST, None)
    finally:
        timer.cancel()
        _run_ended.clear(client)


def test_stopped_client_leaves_later_dialogs_open() -> None:
    client = _Client()
    _run_ended.mark_ended(client)
    _run_ended.clear(client)
    result = runtime._load()._run_host([sys.executable, "-c", "print('{}')"], None)
    assert result.stdout.strip() == "{}"


def test_another_clients_ended_run_leaves_the_dialog_open() -> None:
    running, ended = _Client(), _Client()
    _run_ended.begin(running)
    _run_ended.begin(ended)
    closed = []
    unsubscribe = _run_ended.subscribe(lambda: closed.append(True))
    try:
        _run_ended.mark_ended(ended)
        assert not closed
        _run_ended.mark_ended(running)
        assert closed
    finally:
        unsubscribe()
        _run_ended.clear(running)
        _run_ended.clear(ended)


def test_a_new_run_clears_the_abort_of_a_leftover_method() -> None:
    client = _Client()
    _run_ended.begin(client)
    _run_ended.mark_ended(client)  # the leftover method's abort events
    _run_ended.begin(client)
    try:
        assert not _run_ended._all_ended()
    finally:
        _run_ended.clear(client)
