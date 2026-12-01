"""Drive a VENUS on another PC from this one: no spoke, no SDK installed there.

Only VENUS (with the SDK method files installed) has to run on the other PC. This script
connects to its Web API over the network, with ``base_url``, and then works as it would
locally:

1. Connects in simulation and reports the instrument's configuration.
2. Lists the saved deck layouts and the liquid classes on that VENUS.
3. Optionally runs a layout saved on THIS PC (``DECK_NAME``): because the VENUS is on another
   PC, the client first copies that layout there (replacing one of the same name) and loads
   it, so no code is needed to push it. The script then prints the carrier and site of each
   labware in it.

Set ``REMOTE`` to the other PC's address: a host name or IP address (``"192.168.86.35"``;
port 42400 and ``http`` are assumed) or a full URL (``"http://venus-pc-07:42400"``).
Leave ``SIMULATE`` on until you have checked the deck on the real instrument.

Notes
-----
* Only one session can run on a VENUS at a time. Starting a client stops a method already
  running there, so make sure the remote VENUS is idle.
* On a VENUS on another PC the session shows in VENUS as ``VENUS_SDK_Executor``, whatever
  its ``method_display_name``.
* The Web API is plain HTTP without authentication unless VENUS is set up otherwise: use
  it on a trusted network only.
"""

from __future__ import annotations

from hamilton_venus import VantageClient

REMOTE = "192.168.86.35"  # the other PC's host name or IP address
SIMULATE = True  # simulation only, until the deck is checked on the real instrument
DECK_NAME = ""  # name of a layout saved on this PC to copy to the remote VENUS and load ("" = none)

with VantageClient(
    base_url=REMOTE, deck_name=DECK_NAME or None, auto_connect=False, simulate=SIMULATE
) as vantage:
    print(f"Connected to the VENUS at {REMOTE} (simulation={SIMULATE})")

    # Commands that work before the instrument is connected.
    saved = vantage.deck_get_saved().return_parameters.saved_decks
    print(f"Saved deck layouts there: {saved}")
    classes = vantage.get_liquid_classes().return_parameters
    print(f"Liquid classes there: {classes.count}")

    vantage.instrument_connect(initialize=False)
    configuration = vantage.instrument_get_configuration().return_parameters
    print(f"Instrument configuration: {configuration}")

    if DECK_NAME:
        for name, position in vantage.get_deck_positions().items():
            print(f"  {name}: carrier {position.carrier}, site {position.site}")
