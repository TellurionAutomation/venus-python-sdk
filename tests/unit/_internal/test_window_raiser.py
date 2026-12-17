"""Raising VENUS run windows."""

from __future__ import annotations

import sys

import pytest

from hamilton_venus._internal._window_raiser import WindowRaiser, _executor_windows


def test_each_window_is_raised_once_until_it_closes():
    windows = [1]
    raised: list[int] = []
    raiser = WindowRaiser(lambda: windows, raised.append)

    raiser.raise_new_windows()
    raiser.raise_new_windows()
    windows[:] = [1, 2]
    raiser.raise_new_windows()
    windows[:] = []
    raiser.raise_new_windows()
    windows[:] = [1]
    raiser.raise_new_windows()

    assert raised == [1, 2, 1]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only test")
def test_listing_executor_windows_works_on_this_pc():
    assert all(isinstance(hwnd, int) for hwnd in _executor_windows())
