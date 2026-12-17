"""Named, nestable sections in the structured run log.

A section is opened with ``with client.section("Lysis"):`` and writes a
``section_start`` entry on entry and a ``section_end`` entry on exit to the
client's run log. The run log stays a flat list: each entry carries its
``section_id``, ``parent_id`` and ``depth``, so a reader can rebuild the tree,
and every entry recorded between a start and its end belongs to that section.

This module is internal and not part of the public API.
"""

from __future__ import annotations

import functools
import inspect
import itertools
import json
import logging
import time
import traceback
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from types import TracebackType
from typing import TYPE_CHECKING, Any, ParamSpec, TypeVar, cast

from hamilton_venus._internal._run_log import _redact

if TYPE_CHECKING:
    from hamilton_venus._internal._run_log import RunLog

_logger = logging.getLogger(__name__)

_P = ParamSpec("_P")
_R = TypeVar("_R")


# Innermost frames kept in a failed section's traceback.
_TRACEBACK_FRAMES = 50


def _json_safe(value: Any) -> Any:
    """Copy of *value* that the run log can always redact and serialize."""
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(v) for v in value]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _fit(payload: dict[str, Any], max_bytes: int) -> dict[str, Any]:
    """Shrink the details of *payload* until it fits, keeping ids, status and name.

    The run log replaces an oversized payload as a whole, which would lose the
    section itself.
    """

    def size(value: Any) -> int:
        return len(json.dumps(value).encode("utf-8"))

    if max_bytes <= 0 or size(payload) <= max_bytes:
        return payload
    payload = dict(payload)
    for key in ("metadata", "traceback", "error_message", "name"):
        if key not in payload:
            continue
        value = payload[key]
        if key == "metadata":
            payload[key] = {"_truncated": True, "_original_bytes": size(value)}
        elif key == "traceback":
            payload[key] = ["(truncated)"]
        else:
            # Each step at least halves the text, whatever its escaped size.
            while len(value) > 16 and size(payload) > max_bytes:
                value = value[: len(value) // 2 - 1] + "…"
                payload[key] = value
        if size(payload) <= max_bytes:
            break
    return payload


@dataclass(eq=False)
class _Frame:
    owner: SectionOwner
    section_id: int
    name: str
    # Set on exit, so a context that copied the stack (a task) or that the
    # section was not closed in (a collected generator) stops nesting under it.
    closed: bool = False


# Open sections in the current thread / task, innermost last. Shared by every
# client, so each frame records the client it belongs to (``owner``).
_open_sections: ContextVar[tuple[_Frame, ...]] = ContextVar("hamilton_venus_open_sections", default=())


class SectionOwner:
    """Per-client section state: hands out section ids and finds the run log."""

    def __init__(self, run_log_getter: Callable[[], RunLog | None]) -> None:
        self._run_log_getter = run_log_getter
        self._ids = itertools.count(1)

    def next_id(self) -> int:
        return next(self._ids)

    @property
    def run_log(self) -> RunLog | None:
        return self._run_log_getter()


class RunLogSection:
    """A named block of a script, recorded in the run log.

    Returned by ``StarClient.section()`` / ``VantageClient.section()``. Use it
    as a context manager, nested to any depth, or as a decorator to record each
    call of a function as a section. Exceptions are recorded (the section ends
    ``failed``) and always propagate.
    """

    def __init__(self, owner: SectionOwner, name: str, metadata: dict[str, Any]) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Section name must be a non-empty string")
        self._owner = owner
        self._name = name.strip()
        self._metadata = metadata
        self._frame: _Frame | None = None
        self._parent_id: int | None = None
        self._depth = 0
        self._started = 0.0

    @property
    def name(self) -> str:
        return self._name

    @property
    def section_id(self) -> int | None:
        """The id written to the run log, or ``None`` while the section is not open."""
        return self._frame.section_id if self._frame is not None else None

    def __enter__(self) -> RunLogSection:
        if self._frame is not None:
            raise RuntimeError(f"Section {self._name!r} is already open")
        stack = tuple(f for f in _open_sections.get() if not f.closed)
        own = [f for f in stack if f.owner is self._owner]
        self._parent_id = own[-1].section_id if own else None
        self._depth = len(own)
        self._frame = _Frame(self._owner, self._owner.next_id(), self._name)
        _open_sections.set((*stack, self._frame))
        self._started = time.monotonic()

        path = " > ".join([f.name for f in own] + [self._name])
        _logger.info("Section started: %s", path)
        self._record("section_start", {"metadata": self._metadata} if self._metadata else {})
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        frame = self._frame
        if frame is None:
            return
        # GeneratorExit: a decorated generator the caller stopped reading early.
        failed = exc_type is not None and not issubclass(exc_type, GeneratorExit)
        duration = round(time.monotonic() - self._started, 3)
        details: dict[str, Any] = {
            "status": "failed" if failed else "completed",
            "duration_seconds": duration,
        }
        if failed and exc_type is not None:
            details["error_type"] = exc_type.__name__
            details["error_message"] = str(exc_value) if exc_value is not None else ""
            details["traceback"] = traceback.format_tb(exc_tb, limit=-_TRACEBACK_FRAMES)
        self._record("section_end", details)
        _logger.info("Section %s: %s (%.3f s)", details["status"], self._name, duration)

        # Remove just this frame: with generators, sections need not close in
        # the reverse of the order they were opened in.
        frame.closed = True
        _open_sections.set(tuple(f for f in _open_sections.get() if not f.closed))
        self._frame = None

    def __call__(self, func: Callable[_P, _R]) -> Callable[_P, _R]:
        """Record every call of *func* as a fresh section with this name and metadata.

        For an ``async def`` function the section covers the awaited body, and
        for a generator function the iteration, including the caller's code
        between two items. Async generator functions are not supported.
        """
        if inspect.isasyncgenfunction(func):
            raise TypeError("section() cannot decorate an async generator function; use 'with' inside it instead")

        def fresh() -> RunLogSection:
            return RunLogSection(self._owner, self._name, self._metadata)

        target = cast("Callable[..., Any]", func)
        wrapper: Callable[..., Any]
        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                with fresh():
                    return await target(*args, **kwargs)

            wrapper = async_wrapper
        elif inspect.isgeneratorfunction(func):

            @functools.wraps(func)
            def generator_wrapper(*args: Any, **kwargs: Any) -> Any:
                with fresh():
                    return (yield from target(*args, **kwargs))

            wrapper = generator_wrapper
        else:

            @functools.wraps(func)
            def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
                with fresh():
                    return target(*args, **kwargs)

            wrapper = sync_wrapper
        return cast("Callable[_P, _R]", wrapper)

    def _record(self, entry_type: str, details: dict[str, Any]) -> None:
        run_log = self._owner.run_log
        if run_log is None or self._frame is None:
            return
        try:
            payload: dict[str, Any] = {
                "section_id": self._frame.section_id,
                "parent_id": self._parent_id,
                "depth": self._depth,
                "name": self._name,
                **details,
            }
            if "metadata" in payload:
                try:
                    payload["metadata"] = _json_safe(payload["metadata"])
                    json.dumps(payload["metadata"])
                except Exception as exc:  # circular, or a value whose str() fails
                    payload["metadata"] = {"_unserializable": type(exc).__name__}
            if run_log.redact_auth:
                payload = _redact(payload)  # before measuring: redaction changes the size
            run_log.record("SDK", "Out", entry_type, _fit(payload, run_log.max_payload_bytes))
        except Exception as exc:
            # Logging must never break the script or mask its exception.
            _logger.warning("Section %r: recording %s failed: %s", self._name, entry_type, exc)
