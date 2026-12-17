"""Show the live deck in 3D with the labware to load flagged, and wait until it is loaded.

The dialog (hamilton_venus.dialogs.Deck_View_Loading) was built with Hamilton Dialog Designer 1.3.0.
Its Deck Layout widget draws the deck of the running VENUS instrument, so the script adds the layout
first and shows the dialog while the client is connected. Labware named in the ``deck`` argument is
amber until the instrument reports it loaded.

Dialog variables: deck (labware name -> note), method_name, intro and item_1 .. item_9 (one line each).
show() returns {"all_loaded": bool, "cancel_button": bool, "continue_button": bool}, or None after Esc
or closing the window. Continue stays disabled until the box is ticked. Each item line written as
"<place>: <note>" is shown as the note with the place under it. Clicking line n marks the n-th
``deck`` entry loaded: it is outlined on the deck and turns from amber to green (click again to undo).
The box ticks itself once every line is green; ticking or unticking it marks or clears every line.
Aborting the run in VENUS closes the dialog and ends the script.

The side panel was restyled by hand after the export, so exporting from Dialog Designer again would
overwrite it.

Run it: python example_scripts/star/operator_dialog_deck_view_loading.py
It needs a desktop session and WebGL, so don't run it unattended or through the MCP
(see docs/tools/dialog-designer.md).
"""

from dataclasses import dataclass

from hamilton_venus import StarClient, VenusError, VenusTimeoutError
from hamilton_venus.catalog import LABWARE
from hamilton_venus.dialogs import Deck_View_Loading

SIMULATE = True
METHOD_NAME = "Plate reagent addition"
MAX_ITEMS = 9  # text lines in the dialog

TIP_CARRIER = LABWARE.CARRIER.TIP_CAR_480BC
REAGENT_CARRIER = LABWARE.CARRIER.RGT_CAR_5R60
PLATE_CARRIER = LABWARE.CARRIER.PLT_CAR_L5_DWP
CARRIERS = {"tips": (TIP_CARRIER, 1), "reagents": (REAGENT_CARRIER, 7), "plates": (PLATE_CARRIER, 12)}


@dataclass(frozen=True)
class LoadItem:
    name: str      # labware id on the deck
    kind: str      # "tips", "reservoir" or "plate"; also picks the carrier
    definition: str
    site: str
    note: str      # what the operator has to put there
    tip_pool: str = ""


ITEMS = [
    LoadItem("Tips_300", "tips", LABWARE.TIP_RACK.TIP_RACK_300UL, "1", "Full 300 uL tip rack", "300uLTips"),
    LoadItem("Tips_1000", "tips", LABWARE.TIP_RACK.TIP_RACK_1000UL, "2", "Full 1000 uL tip rack", "1000uLTips"),
    LoadItem("Buffer", "reservoir", LABWARE.RESERVOIR.RGT_CONT_60ML, "5", "Buffer, at least 30 mL"),
    LoadItem("Enzyme", "reservoir", LABWARE.RESERVOIR.RGT_CONT_60ML, "4", "Enzyme, keep cold until now"),
    LoadItem("Sample_Plate", "plate", LABWARE.PLATE.COS_96_DW_1ML, "1", "Sample plate, lid off"),
    LoadItem("Assay_Plate", "plate", LABWARE.PLATE.COS_96_DW_1ML, "2", "New empty plate"),
]


def build_deck(star: StarClient) -> list[tuple[LoadItem, str, int]]:
    """Add the carriers and labware. Returns (item, name VENUS gave it, carrier track) per item."""
    carriers = {
        key: star.add_carrier(labware_definition=definition, left_track=track).return_parameters["labwareName"]
        for key, (definition, track) in CARRIERS.items()
    }
    placed = []
    for item in ITEMS:
        if item.kind == "tips":
            key = "tips"
            name = star.add_tip_rack(
                labware_definition=item.definition, carrier_id=carriers[key], site=item.site,
                labware_id=item.name, tip_pool=item.tip_pool,
            ).return_parameters.labware_name
        elif item.kind == "reservoir":
            key = "reagents"
            name = star.add_reservoir(
                labware_definition=item.definition, carrier_id=carriers[key], site=item.site, labware_id=item.name,
            ).return_parameters["labwareName"]
        else:
            key = "plates"
            name = star.add_plate(
                labware_definition=item.definition, carrier_id=carriers[key], site=item.site, plate_id=item.name,
            ).return_parameters["labwareName"]
        placed.append((item, name, CARRIERS[key][1]))
    return placed


def confirm_loading(placed: list[tuple[LoadItem, str, int]]) -> bool:
    """Show the deck dialog. True once the operator confirms the deck is loaded."""
    if len(placed) > MAX_ITEMS:
        raise ValueError(f"The dialog has {MAX_ITEMS} lines, got {len(placed)} items.")
    lines = {
        f"item_{n}": f"Track {track}, site {item.site}: {item.note}"
        for n, (item, _, track) in enumerate(placed, start=1)
    }
    deck = {name: item.note for item, name, _ in placed}
    intro = "Load the labware shown in amber. Click each item once it is loaded, or tick the box for all."
    values = Deck_View_Loading.show(deck=deck, method_name=METHOD_NAME, intro=intro, **lines)
    # None after Esc or closing the window.
    return values is not None and values["continue_button"] and values["all_loaded"]


try:
    with StarClient(simulate=SIMULATE) as star:
        placed = build_deck(star)
        if not confirm_loading(placed):
            raise SystemExit("Deck loading cancelled.")
        print("Deck loaded: continue with the run.")
except (VenusError, VenusTimeoutError) as exc:
    raise SystemExit(f"Instrument error: {exc}")
