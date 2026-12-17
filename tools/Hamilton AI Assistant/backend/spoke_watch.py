"""The app's own line to a network spoke or hub, beside the assistant's.

A spoke on another PC cannot post its events to this app, and a command waiting on an
operator prompt never returns to the assistant. So the app asks the spoke for its state
every couple of seconds (get_spoke_state, which answers while a command is blocked), and a
button on the error card answers the prompt through the same line. Through a hub both go
through call_tool_on.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

_logger = logging.getLogger(__name__)

POLL_S = 2.0
TIMEOUT_S = 20.0
# Failed reads in a row before the user is told the spoke isn't answering.
UNREACHABLE_AFTER = 3

Call = Callable[[str, str, dict[str, Any]], Awaitable[dict[str, Any]]]


@asynccontextmanager
async def connect(server: dict[str, Any], hub: bool) -> AsyncIterator[Call]:
    """An open connection to *server* (connection.mcp_server's http config): yields
    call(target, tool, arguments) -> the tool's result."""
    async with streamablehttp_client(server["url"], headers=server.get("headers") or {}, timeout=TIMEOUT_S) as (
        read, write, _
    ):
        async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=TIMEOUT_S)) as session:
            await session.initialize()

            async def call(target: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
                if hub:
                    tool, arguments = "call_tool_on", {"spoke_id": target, "tool_name": tool, "arguments": arguments}
                result = await session.call_tool(tool, arguments)
                text = "".join(getattr(item, "text", "") for item in result.content)
                if result.isError:
                    raise RuntimeError(text or f"{tool} failed")
                value = json.loads(text)
                if hub and isinstance(value, dict) and value.get("status") == "error" and "message" in value:
                    raise RuntimeError(str(value["message"]))
                return value

            yield call


class SpokeWatcher:
    """Reads the watched spokes' state while *plan* says there is something to watch.

    *plan* returns (connection key, server config, hub, targets) or None; *on_state* and
    *on_unreachable* receive what was read.
    """

    def __init__(
        self,
        plan: Callable[[], Awaitable[tuple[str, dict[str, Any], bool, list[str]] | None]],
        on_state: Callable[[str, dict[str, Any]], None],
        on_unreachable: Callable[[str], None],
    ) -> None:
        self._plan = plan
        self._on_state = on_state
        self._on_unreachable = on_unreachable
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="spoke-watch")

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()

    async def _run(self) -> None:
        failures = 0
        while True:
            targets: list[str] = []
            try:
                plan = await self._plan()
                if plan is not None:
                    key, server, hub, targets = plan
                    async with connect(server, hub) as call:
                        while plan is not None and plan[0] == key:
                            targets = plan[3]
                            for target in targets:
                                try:
                                    self._on_state(target, await call(target, "get_spoke_state", {}))
                                except RuntimeError:  # one spoke of a hub; the others are still read
                                    if not hub:
                                        raise
                                    _logger.debug("Could not read spoke %s", target, exc_info=True)
                            failures = 0
                            await asyncio.sleep(POLL_S)
                            plan = await self._plan()
                    continue
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the network and the spoke come and go
                failures += 1
                _logger.debug("Could not watch the spoke", exc_info=True)
                if failures == UNREACHABLE_AFTER:
                    for target in targets:
                        self._on_unreachable(target)
            await asyncio.sleep(POLL_S)
