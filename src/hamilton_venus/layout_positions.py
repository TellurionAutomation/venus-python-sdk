"""Deck positions named in a VENUS ``.lay`` deck layout.

A layout names every plate, tip rack and other labware it places on a carrier site, e.g.
``FRAG_96_1`` on site 4 of ``PLT_CAR_L5MD_A00_0001``. ``deck_import`` places only the carriers on
the live deck, so those names are lost once the layout is imported. This module reads them back
from the file's bytes, so a caller can refer to a carrier site by the name the layout gives it and
pass the result to the commands that take ``carrier`` / ``site`` (``core_transport``,
``iswap_transport``, ``add_plate``, ...). Each position also carries the lid covering it, read from
the layout's cover definition (``DECKLAY`` instance ``ML_STAR_COVER``).

The bytes come from the VENUS PC (``deck_import`` fetches them over the VENUS Web API), so VENUS
may run on another machine. Both encodings of VENUS's ``HxCfgFile`` are read in pure Python:

* **Text** starts with ``HxCfgFile,``. Each data definition is ``DataDef,<NAME>,<ver>,<INSTANCE>,``
  then ``{``, then ``Key, "value",`` lines (backslash-escaped), then ``};``.
* **Binary** is ``u16 3, u16 ?, u32`` key/value section count; each section is a string
  ``"NAME,INSTANCE"``, ``u16`` version, ``u32`` entry count, then (key, value) strings. A ``u32``
  list-section count follows, each list section a string ``"NAME,INSTANCE"``, ``u16`` version,
  ``u32`` item count and the item strings; then a text footer starting ``*``
  (``\\r\\n* $$author=...$$checksum=...$$``). Strings are MFC ``CArchive`` ``CString`` s: a ``u8``
  length, ``0xFF`` then a ``u16`` length, and a ``u16`` of ``0xFFFF`` then a ``u32`` length; cp1252.
"""

from __future__ import annotations

import re
import struct
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from hamilton_venus.exceptions import DeckPositionError

#: The data definition a ``.lay`` file keeps its labware in.
LAYOUT_DATA_DEF = "DECKLAY"
#: The suffix of the instance of the ``DECKLAY`` definition holding the deck's lids (``ML_STAR_COVER``).
COVER_INSTANCE_SUFFIX = "_COVER"
#: The ``Template`` of labware placed straight on the deck (carriers, floating racks).
_ON_DECK_TEMPLATE = "default"
_TEXT_MAGIC = b"HxCfgFile,"
_BINARY_FORMAT = 3
_ENCODING = "cp1252"

#: One data definition: (name, instance, variables).
_Section = tuple[str, str, dict[str, str]]


@dataclass(frozen=True)
class DeckPosition:
    """A named carrier site in a deck layout.

    The default name is ``<carrier>_<site>`` (``plt_car_l5md_a00_0001_4``); ``set_deck_position_name``
    gives a site a name of your own.

    A deck position is a *site*, named after the labware the layout puts there (``FRAG_96_1``).
    It is not that labware: it does not follow a plate that is moved, and it stays valid when the
    site is empty or holds something else. Use it to get the ``carrier`` and ``site`` to pass to
    ``core_transport`` / ``iswap_transport`` as the place to move to, or to ``add_plate``.

    Attributes:
        name: The position's name: ``<carrier>_<site>`` unless renamed. The parsers in this
            module return positions named after the labware, as written in the file (``FRAG_96_1``).
        carrier: The carrier ID, lower-cased as the live deck reports it
            (``plt_car_l5md_a00_0001``).
        site: The site on that carrier (``"4"``).
        lid_name: The ID of the lid covering the labware (``COLD_lid``), as written in the file,
            or ``None`` when it is not covered.
        lid_file: The lid's definition file (``GREINER\\Gre_384_Sq.lid``), as written in the
            file, or ``None`` when it is not covered.
        file: The labware's own definition file (``GREINER\\Gre_384_Sq.rck``), as written in the
            file, or ``None`` when the layout gives none.
        labware: The labware IDs the layout puts on the site, as written in the file (``FRAG_96_1``);
            several for a stack, topmost first. Informational: they are also accepted as names when looking a
            position up.
    """

    name: str
    carrier: str
    site: str
    lid_name: str | None = None
    lid_file: str | None = None
    file: str | None = None
    labware: tuple[str, ...] = ()


def position_key(name: str) -> str:
    """The key positions are looked up by: VENUS treats labware names case-insensitively."""
    return name.strip().casefold()


def site_positions(by_labware: dict[str, DeckPosition]) -> dict[str, DeckPosition]:
    """Turn labware-named positions into site-named ones, keyed by :func:`position_key`.

    The layout parsers name a position after the labware on it. A deck position is the site, so
    each (carrier, site) becomes one position named ``<carrier>_<site>`` (``plt_car_l5md_a00_0001_4``);
    the layout's labware names are kept in ``labware`` (a stack puts several on one site, topmost
    first) and ``lid_*`` / ``file`` come from the first of them.
    """
    grouped: dict[tuple[str, str], list[DeckPosition]] = {}
    for position in by_labware.values():
        grouped.setdefault((position.carrier, position.site), []).append(position)
    positions: dict[str, DeckPosition] = {}
    for (carrier, site), members in grouped.items():
        first = members[0]
        name = f"{carrier}_{site}"
        positions[position_key(name)] = DeckPosition(
            name=name,
            carrier=carrier,
            site=site,
            lid_name=first.lid_name,
            lid_file=first.lid_file,
            file=first.file,
            # Layouts list a stack bottom to top; the labware tuple starts at the top.
            labware=tuple(member.name for member in reversed(members) if member.name),
        )
    return positions


def positions_from_entries(
    lookup: Callable[[str], str | None],
    cover_lookup: Callable[[str], str | None] | None = None,
) -> dict[str, DeckPosition]:
    """Every labware entry that sits on a carrier site, keyed by :func:`position_key`.

    ``lookup(variable)`` returns a variable of the layout's ``DECKLAY`` data definition, or
    ``None`` when it is absent. Entries are numbered from 1 with no gaps
    (``Labware.1.Id``, ``Labware.1.Template``, ``Labware.1.SiteId``, ``Labware.1.File``, ...);
    the first missing ``Id`` ends them. Labware placed straight on the deck (``Template`` ``default``) and entries
    without a site are not positions.

    ``cover_lookup(variable)``, when given, returns a variable of the cover definition
    (``ML_STAR_COVER``), which keys each lid by the index of the labware it covers
    (``Labware.24.Id``, ``Labware.24.File``). A position whose index has a cover ``Id`` gets that
    lid. VENUS also sets the covered entry's ``IsCovered`` to ``"1"``, but the cover entry alone
    decides. Cover entries at an index that is not a position are ignored.
    """
    positions: dict[str, DeckPosition] = {}
    index = 1
    while True:
        name = lookup(f"Labware.{index}.Id")
        if name is None:
            return positions
        template = (lookup(f"Labware.{index}.Template") or "").strip()
        site = (lookup(f"Labware.{index}.SiteId") or "").strip()
        name = name.strip()
        if name and site and template and template.casefold() != _ON_DECK_TEMPLATE:
            lid_name = lid_file = None
            if cover_lookup is not None:
                lid_name = cover_lookup(f"Labware.{index}.Id")
                if lid_name is not None:
                    lid_file = cover_lookup(f"Labware.{index}.File")
            file = (lookup(f"Labware.{index}.File") or "").strip() or None
            positions[position_key(name)] = DeckPosition(
                name=name, carrier=template.lower(), site=site, lid_name=lid_name, lid_file=lid_file, file=file
            )
        index += 1


def positions_from_saved_layout(layout: dict[str, Any]) -> dict[str, DeckPosition]:
    """The deck positions a saved deck layout's JSON names, keyed by :func:`position_key`.

    *layout* is what ``deck_get_saved_layout`` returns. Every labware its ``CarrierTracking``
    puts on a carrier site is a position (a stack puts several names on one site), and so is
    every empty site (blank name); a name that
    also has an entry in ``Lids`` is covered, and ``lid_name`` is that name. The layout holds
    the labware definitions themselves, so ``file`` is ``None``.
    """
    lids = {position_key(name) for name in (layout.get("Lids") or {})}
    positions: dict[str, DeckPosition] = {}
    for carrier, entry in (layout.get("CarrierTracking") or {}).items():
        if not isinstance(entry, dict):
            continue
        for site, content in entry.items():
            if not (isinstance(content, dict) and site.isdigit()):
                continue
            if not content.get("labware"):
                # An empty site is a position too; the name is blank because no labware names it.
                positions[f"::{carrier}_{site}"] = DeckPosition(name="", carrier=carrier.lower(), site=site)
            for labware in content.get("labware") or []:
                name = str(labware.get("ID", "")).strip() if isinstance(labware, dict) else ""
                if name:
                    covered = position_key(name) in lids
                    positions[position_key(name)] = DeckPosition(
                        name=name, carrier=carrier.lower(), site=site, lid_name=name if covered else None
                    )
    return positions


def parse_layout_positions(data: bytes) -> dict[str, DeckPosition]:
    """The deck positions a ``.lay`` file's bytes name, keyed by :func:`position_key`.

    Each position carries the lid the deck's cover definition (``DECKLAY`` instance
    ``<deck instance>_COVER``, matched case-insensitively) puts on it, if any.

    Args:
        data: The whole layout file, in the binary or the text ``HxCfgFile`` encoding.

    Raises:
        DeckPositionError: The bytes are not a layout this reader understands (truncated,
            trailing data, another file type), or they have no ``DECKLAY`` data definition.
    """
    sections = _read_sections(data)
    layouts = [(instance.strip(), values) for name, instance, values in sections if name == LAYOUT_DATA_DEF]
    if not layouts:
        raise DeckPositionError(f"the file is not a deck layout: it has no {LAYOUT_DATA_DEF} data definition")

    # A layout holds the deck itself and, on some instruments, a cover (ML_STAR_COVER) keeping
    # the lids; the deck is the first definition that places labware and is not a cover.
    suffix = COVER_INSTANCE_SUFFIX.casefold()
    for instance, values in layouts:
        if "Labware.1.Id" in values and not instance.casefold().endswith(suffix):
            cover_instance = (instance + COVER_INSTANCE_SUFFIX).casefold()
            cover = next((v for i, v in layouts if i.casefold() == cover_instance), None)
            return positions_from_entries(values.get, cover.get if cover is not None else None)
    return {}


def _read_sections(data: bytes) -> list[_Section]:
    if data.startswith(_TEXT_MAGIC):
        return _read_text(data.decode(_ENCODING, errors="replace"))
    if len(data) >= 2 and struct.unpack_from("<H", data)[0] == _BINARY_FORMAT:
        try:
            return _BinaryReader(data).sections()
        except _UnreadableLayoutError as exc:
            raise DeckPositionError(f"the deck layout could not be read: {exc}") from exc
    raise DeckPositionError("the file is not a deck layout: it is neither a text nor a binary HxCfgFile")


_DATA_DEF = re.compile(r"^DataDef,([^,]*),[^,]*,([^,]*),\s*$")
_ENTRY = re.compile(r'^([^,]+),\s*"((?:[^"\\]|\\.)*)",?\s*$')
_ESCAPE = re.compile(r"\\(.)")


def _read_text(text: str) -> list[_Section]:
    sections: list[_Section] = []
    pending: tuple[str, str] | None = None
    current: dict[str, str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if current is None:
            definition = _DATA_DEF.match(line)
            if definition:
                pending = (definition.group(1), definition.group(2))
            elif line == "{" and pending is not None:
                current = {}
                sections.append((pending[0], pending[1], current))
                pending = None
        elif line.startswith("}"):
            current = None
        else:
            entry = _ENTRY.match(line)
            if entry:
                current[entry.group(1).strip()] = _ESCAPE.sub(r"\1", entry.group(2))
    if current is not None:
        raise DeckPositionError("the deck layout could not be read: a data definition is not closed")
    return sections


class _UnreadableLayoutError(Exception):
    """The binary layout ended early or did not end at its footer."""


class _BinaryReader:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0

    def sections(self) -> list[_Section]:
        self._u16()  # format (3)
        self._u16()  # unknown
        sections: list[_Section] = []
        for _ in range(self._u32()):
            name, instance = self._section_name()
            self._u16()  # version
            values: dict[str, str] = {}
            for _ in range(self._u32()):
                key = self._string()
                values[key] = self._string()
            sections.append((name, instance, values))
        for _ in range(self._u32()):  # list sections: unused, but read to reach the footer
            self._section_name()
            self._u16()
            for _ in range(self._u32()):
                self._string()
        if not self._data[self._pos :].lstrip().startswith(b"*"):
            raise _UnreadableLayoutError(f"unexpected data at byte {self._pos} where the footer should start")
        return sections

    def _take(self, count: int) -> bytes:
        end = self._pos + count
        if end > len(self._data):
            raise _UnreadableLayoutError(
                f"the file ends at byte {len(self._data)}, {count} more bytes wanted at {self._pos}"
            )
        chunk = self._data[self._pos : end]
        self._pos = end
        return chunk

    def _u16(self) -> int:
        value: int = struct.unpack("<H", self._take(2))[0]
        return value

    def _u32(self) -> int:
        value: int = struct.unpack("<I", self._take(4))[0]
        return value

    def _string(self) -> str:
        length = self._take(1)[0]
        if length == 0xFF:
            length = self._u16()
            if length == 0xFFFF:
                length = self._u32()
        return self._take(length).decode(_ENCODING, errors="replace")

    def _section_name(self) -> tuple[str, str]:
        name, _, instance = self._string().partition(",")
        return name, instance
