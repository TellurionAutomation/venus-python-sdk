"""Look up the named sites of a saved layout: deck positions.

After ``deck_load`` every carrier site that holds labware in a saved layout is a *deck position*:
a named site, not the labware. The default name is ``<carrier>_<site>``
(``plt_car_l5md_a00_0001_4``), and ``set_deck_position_name`` gives it one of your own. A position
keeps meaning that carrier and site when a plate is moved off it, so use it as the place to
transport to or add labware at, not to find where a plate is now.
This script shows how to use them:

1. Loads a saved layout (``LAYOUT``, or the first saved one when it is empty).
2. Prints every position with ``get_deck_positions()``: name, carrier, site, the layout's labware
   IDs and the lid that covers it.
3. Renames one with ``set_deck_position_name`` and looks it up with ``get_deck_position(name)``
   (names are not case sensitive), then shows the errors for an unknown or an already used name.

A position's ``carrier`` and ``site`` can be passed to the commands that take them
(``core_transport``, ``iswap_transport``, ``add_plate``), so a script does not hard-code IDs.

Positions come from the layout's saved JSON (``CarrierTracking``), through the VENUS Web API, so
they work the same when VENUS runs on another PC (see ``remote_venus.py``). No VENUS command is
sent by ``get_deck_position(s)`` itself. ``deck_import`` of a ``.lay`` file keeps positions too.

Run in simulation unless the deck has been checked on the instrument.
"""

from __future__ import annotations

from hamilton_venus import DeckPositionError, StarClient

LAYOUT = ""  # name of a saved layout ("" = the first saved layout)
SIMULATE = True

with StarClient(auto_connect=False, simulate=SIMULATE) as star:
    saved = star.deck_get_saved().return_parameters.saved_decks
    if not saved:
        raise SystemExit("No saved deck layouts were found.")
    layout_name = LAYOUT or saved[0]
    print(f"Saved layouts: {saved}")

    # deck_load works before the instrument is connected; the positions are read when asked for.
    star.deck_load(layout_name)
    print(f"Loaded layout {layout_name!r}")

    positions = star.get_deck_positions()
    print(f"{len(positions)} deck positions:")
    for name, position in positions.items():
        lid = position.lid_name or "no lid"
        print(f"  {name}: carrier {position.carrier}, site {position.site}, labware {position.labware}, {lid}")

    if not positions:
        raise SystemExit("The layout has no labware on a carrier site, so there is nothing to look up.")

    # Give a position a name of your own; look it up in any letter case.
    first, second = list(positions)[0], (list(positions) + [None])[1]
    star.set_deck_position_name(first, "Source")
    position = star.get_deck_position("source")
    print(f"Source is on carrier {position.carrier}, site {position.site}")

    # Names are unique, and an unknown name raises DeckPositionError.
    try:
        if second:
            star.set_deck_position_name(second, "SOURCE")
        star.get_deck_position("NO_SUCH_SITE")
    except DeckPositionError as error:
        print(f"As expected: {error}")
