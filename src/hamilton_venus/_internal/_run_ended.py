"""Tell blocking UI, such as operator dialogs, that a client's VENUS run has ended.

A dialog blocks the script's main thread, so an abort from Run Control would
otherwise go unnoticed until the operator closed it.
"""

from __future__ import annotations

import threading
import weakref
from collections.abc import Callable

_lock = threading.Lock()
# Weak, so a client dropped without stop() leaves.
# Clients that have started a run and not stopped.
_running: weakref.WeakSet[object] = weakref.WeakSet()
# Clients whose run has ended and that have not stopped yet.
_ended: weakref.WeakSet[object] = weakref.WeakSet()
_listeners: list[Callable[[], None]] = []


def _all_ended() -> bool:
    """A run has ended and no client still has one running.

    A dialog doesn't know which client it belongs to, so it stays open while any
    client's run is still going: one client's abort mustn't close another's dialog.
    """
    return bool(_ended) and all(client in _ended for client in _running)


def begin(client: object) -> None:
    """Record that *client* is starting a run (and that any earlier run of it is over)."""
    with _lock:
        _ended.discard(client)
        _running.add(client)


def mark_ended(client: object) -> None:
    """Record that *client*'s run has ended, and notify the listeners if no other run is going."""
    with _lock:
        _ended.add(client)
        listeners = list(_listeners) if _all_ended() else []
    for listener in listeners:
        listener()


def clear(client: object) -> None:
    """Forget *client*: it has stopped."""
    with _lock:
        _ended.discard(client)
        _running.discard(client)


def subscribe(listener: Callable[[], None]) -> Callable[[], None]:
    """Call *listener* when the runs end, at once if they already have. Returns the unsubscribe function."""
    with _lock:
        _listeners.append(listener)
        already_ended = _all_ended()
    if already_ended:
        listener()

    def unsubscribe() -> None:
        with _lock:
            _listeners.remove(listener)

    return unsubscribe
