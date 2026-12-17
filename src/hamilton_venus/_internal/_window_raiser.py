"""Bring windows opened by a VENUS run in front of the VENUS window.

HSL dialogs and status windows opened during an SDK run belong to the run
executor process, so Windows opens them behind VENUS. ``SetForegroundWindow``
is refused from another process; making a window topmost and then not topmost
again raises it without taking focus.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
from collections.abc import Callable, Iterable

_logger = logging.getLogger(__name__)

_RUN_EXECUTOR = "hamilton.webapi.runexecutor.exe"
_POLL_S = 0.5


def _executor_windows() -> list[int]:
    """Handles of the visible top-level windows of the VENUS run executor."""
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    is_executor: dict[int, bool] = {}
    found: list[int] = []

    def process_is_executor(pid: int) -> bool:
        process = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not process:
            return False
        try:
            path = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(path))
            if not kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(process), 0, path, ctypes.byref(size)):
                return False
            return path.value.rsplit("\\", 1)[-1].lower() == _RUN_EXECUTOR
        finally:
            kernel32.CloseHandle(wintypes.HANDLE(process))

    def visit(hwnd: int, _: int) -> bool:
        if user32.IsWindowVisible(wintypes.HWND(hwnd)):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
            if pid.value not in is_executor:
                is_executor[pid.value] = process_is_executor(pid.value)
            if is_executor[pid.value]:
                found.append(hwnd)
        return True

    user32.EnumWindows(enum_proc(visit), 0)
    return found


def _raise_window(hwnd: int) -> None:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    flags = 0x0001 | 0x0002 | 0x0010  # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
    for insert_after in (-1, -2):  # HWND_TOPMOST, HWND_NOTOPMOST
        user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(insert_after), 0, 0, 0, 0, flags)


class WindowRaiser:
    """Raise each run executor window once, when it first appears."""

    def __init__(
        self,
        list_windows: Callable[[], Iterable[int]] = _executor_windows,
        raise_window: Callable[[int], None] = _raise_window,
    ) -> None:
        self._list_windows = list_windows
        self._raise_window = raise_window
        self._seen: set[int] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def raise_new_windows(self) -> None:
        current = set(self._list_windows())
        for hwnd in current - self._seen:
            self._raise_window(hwnd)
        # A closed window's handle can be reused, so only current ones count as seen.
        self._seen = current

    def start(self) -> None:
        """Watch for windows on a background thread. Does nothing off Windows."""
        if sys.platform != "win32" or self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._watch, daemon=True, name="venus-window-raiser")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self._seen = set()

    def _watch(self) -> None:
        while not self._stop.wait(_POLL_S):
            try:
                self.raise_new_windows()
            except Exception:
                _logger.debug("Raising VENUS run windows failed; stopping", exc_info=True)
                return
