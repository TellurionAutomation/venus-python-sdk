"""Firmware replies. ``firmware.command`` returns them without raising on errors."""

from __future__ import annotations

import re

_MAIN_ERROR = re.compile(r"er(\d+)(?:/(\d+))?")

#: Main errors after which the library sends ``VP`` to the module before raising.
RESET_AFTER = frozenset({31, 32})


def error_code(reply: str) -> int:
    """The main error code of *reply*, 0 when it reports none."""
    match = _MAIN_ERROR.search(reply.replace('"', ""))
    if match is None:
        return 0
    main = int(match.group(1))
    if main:
        return main
    # "er00/30": no master error, but a trace code on the same field.
    return int(match.group(2) or 0)
