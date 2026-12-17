"""Show a Hamilton-branded deck loading checklist and wait until the operator has loaded everything.

The dialog (hamilton_venus.dialogs.Deck_Loading_Checklist) was built in Hamilton Dialog Designer. It has
a navy Hamilton header and eight checklist rows. Each row is a checkbox (load_1 .. load_8) and three text
labels the script fills in through dialog variables: carrier_N, track_N and labware_N. Other variables:
subtitle (header, green), intro (line under the header) and footer (bottom left, "N of M loaded":
the script gives the count before this page and the dialog adds the ticks live).

show() returns {"load_1": bool, ..., "cancel_button": bool, "done_button": bool}. The Cancel button sets
cancel_button; Esc or closing the window returns None. The dialog cannot stop OK from being pressed with unticked rows, so the script checks the ticks and
shows the dialog again, with the ticked rows removed, until nothing is left. More than eight items are
shown in pages of eight.

Run it: python example_scripts/star/operator_dialog_deck_loading_checklist.py
It needs a desktop session, so don't run it unattended or through the MCP (see docs/tools/dialog-designer.md).
"""

from dataclasses import dataclass

from hamilton_venus.dialogs import Deck_Loading_Checklist

ROWS_PER_PAGE = 8


@dataclass(frozen=True)
class LoadItem:
    carrier: str     # carrier type or id
    track: str       # left track, or the track range it covers
    labware: str     # what goes where on the carrier


# In a real script build this from the layout you add to the client (carrier type, left_track, each
# labware's site), so the checklist always matches the deck.
DECK_PLAN = [
    LoadItem("TIP_CAR_480BC", "1-6", "Sites 1-3: TIP_RACK_300UL (tip pool 300uLTips)"),
    LoadItem("TIP_CAR_480BC", "1-6", "Sites 4-5: TIP_RACK_1000UL (tip pool 1000uLTips)"),
    LoadItem("RGT_CAR_5R60", "7-9", "Site 5: RGT_CONT_60ML  BUFFER"),
    LoadItem("RGT_CAR_5R60", "7-9", "Site 4: RGT_CONT_60ML  ENZYME"),
    LoadItem("SMP_CAR_32_12X100", "10", "Tube rack, samples 1-32"),
    LoadItem("PLT_CAR_L5_DWP", "12-17", "Site 1: COS_96_DW_1ML  destination plate"),
    LoadItem("PLT_CAR_L5_DWP", "12-17", "Site 2: COS_96_DW_1ML  second plate (optional)"),
    LoadItem("PLT_CAR_L5_DWP", "12-17", "Site 3: COS_96_PCR  PCR plate"),
    LoadItem("PLT_CAR_L5_DWP", "12-17", "Site 4: COS_96_DW_2ML  waste plate"),
]


def show_checklist(method_name: str, items: list[LoadItem]) -> bool:
    """Show the checklist until every item is ticked. False if the operator cancelled."""
    remaining = list(items)
    total = len(items)
    while remaining:
        page = remaining[:ROWS_PER_PAGE]
        variables = {"subtitle": method_name, "footer": f"{total - len(remaining)} of {total} loaded"}
        for n, item in enumerate(page, start=1):
            variables[f"carrier_{n}"] = item.carrier
            variables[f"track_{n}"] = f"Track {item.track}"
            variables[f"labware_{n}"] = item.labware
        variables["intro"] = (
            "Load each item, then tick it off." if len(remaining) == total else "Some items were not ticked. Finish them to continue."
        )

        values = Deck_Loading_Checklist.show(**variables)
        if values is None or values["cancel_button"]:
            return False

        # Keep every item whose box was left unticked, plus the items after this page.
        left_over = [item for n, item in enumerate(page, start=1) if not values[f"load_{n}"]]
        remaining = left_over + remaining[ROWS_PER_PAGE:]
    return True


if __name__ == "__main__":
    if not show_checklist("Plate reagent addition", DECK_PLAN):
        raise SystemExit("Deck loading cancelled.")
    print("Deck loaded: continue with the run.")
