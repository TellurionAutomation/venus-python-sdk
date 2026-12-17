"""What to tell a person when an instrument command fails: what happened, the suggested
action, what to ask or check, how to stop it happening again, and the ways to recover.

One source for everyone who reports a failure: the spoke adds it to a failed command's
result (so any AI client gets it) and the AI Assistant app shows it on its error card.
"""

from __future__ import annotations

import re
from typing import Any

from hamilton_venus_mcp.catalog import CATALOG_BY_INSTRUMENT

# Only these are the instrument failing; anything else is a bad request, not a recovery case.
INSTRUMENT_ERROR_TYPES = frozenset({"VenusCommandFailedError", "VenusCommandAbortedError"})
ABORTED_ERROR_TYPE = "VenusCommandAbortedError"

# Catalog categories that only change or read what VENUS knows (the deck layout, liquid
# classes, tip counters, tracking): a failure there is a wrong request, with nothing to
# recover on the instrument.
_BOOKKEEPING_CATEGORIES = frozenset({
    "Configuration", "Deck", "DeckLabware", "DeckStatus", "ErrorSimulator", "Labware", "LabwareDefinition",
    "LiquidClass", "SampleTracking", "SplitWell", "TaughtLocation", "TipPool",
})


def is_hardware_command(name: str) -> bool:
    """False for a command that only changes or reads what VENUS knows. Anything unknown counts
    as hardware. (Decided by category, not by name: iswap_get_labware reads like a query and
    moves the gripper.)"""
    for catalog in CATALOG_BY_INSTRUMENT.values():
        spec = catalog.get(name)
        if spec is not None:
            return spec.category not in _BOOKKEEPING_CATEGORIES
    return True


_STEP_LOST = re.compile(r"step[s ]*(was |were )?lost|lost[ ]+steps?|step loss", re.IGNORECASE)
_GRIP = re.compile(
    r"plate (was )?not found|labware (was )?(not found|lost)|plate lost|lost (the )?(plate|labware)|gripper|dropped",
    re.IGNORECASE,
)
_TIPS = re.compile(r"no tips?\b|tips? (pick ?up|eject|discard)|tip (already|not)|no carrier|tip rack", re.IGNORECASE)
_LIQUID = re.compile(
    r"liquid level|insufficient liquid|not enough liquid|no liquid|clot|foam|improper aspiration|pressure",
    re.IGNORECASE,
)

_VENUS_TEXT = re.compile(r"error description is:\s*(.*?)\s*(?:\(0x|\Z)", re.IGNORECASE | re.DOTALL)


def readable(message: str | None) -> str:
    """The instrument's own words out of an SDK error message (the whole message if it
    isn't a VENUS one)."""
    text = str(message or "").replace("\\r", " ").replace("\\n", " ")
    found = _VENUS_TEXT.search(text)
    if found:
        text = found.group(1).replace("Step canceled.", "").replace("User-defined error handling will be used.", "")
        text = " ".join(text.split())
        if text.startswith("(") and text.endswith(")"):  # VENUS wraps its details in brackets
            text = text[1:-1]
    return " ".join(text.split())[:300]


HELD_OPTIONS = [
    {"id": "cancel", "label": "Cancel the step", "tool": "release_command_hold"},
    {"id": "retry", "label": "Retry the step", "tool": "resume_commands"},
    {"id": "recover", "label": "Recover first (move, eject, unlock), then retry", "tool": "call_sdk_command(recovery=True)"},
    {"id": "replay", "label": "Replay from an earlier step", "tool": "resume_commands_from"},
]


def _family(command: str) -> str:
    if "transport" in command or command.startswith(("iswap_", "core_get", "core_put")):
        return "transport"
    if "tip" in command and not command.startswith(("aspirate", "dispense")):
        return "tips"
    if "aspirate" in command or "dispense" in command or "mix" in command or command.startswith("transfer"):
        return "pipetting"
    if command.startswith(("autoload_", "load_", "unload_")):
        return "loading"
    return "other"


def _advice(summary: str, action: str, suggested: str, ask: list[str], prevention: list[str]) -> dict[str, Any]:
    return {"summary": summary, "suggested_action": action, "suggested": suggested, "ask_user": ask,
            "prevention": prevention}


def _match(command: str, message: str) -> dict[str, Any]:
    family = _family(command)
    if family == "transport" and (_STEP_LOST.search(message) or _GRIP.search(message)):
        return _advice(
            "A transport lost steps or its grip: the gripper or the labware most likely hit something.",
            "cancel",
            "Cancel the step. First check whether the gripper still holds the labware "
            "(iswap_is_holding_labware / core_transport_is_holding_labware) and look for damage.",
            ["Is there tall labware or a tip carrier around the plate, at the pick-up or the destination?",
             "Where is the plate now, and is it sitting flat on its site?"],
            ["Run check_transport_clearance before the move and use the grip direction it recommends.",
             "Keep tall labware 3 tracks or more from the iSWAP wrist, or move it for this step.",
             "For an on-deck move, use CO-RE grips when the system has them."],
        )
    if _STEP_LOST.search(message):
        return _advice(
            "A drive lost steps: something blocked the movement.",
            "cancel",
            "Cancel the step and check the deck for an obstruction before anything else moves.",
            ["Is anything in the way: a lid, tall labware, a tube, a loose tip?",
             "Does the labware on the deck match the layout?"],
            ["Check that each carrier and labware is where the layout says and is fully seated.",
             "Use heights that match the labware definition."],
        )
    if family == "transport":
        return _advice(
            "The transport did not complete.",
            "cancel",
            "Cancel the step and check where the labware is before moving anything.",
            ["Where is the plate now?", "Is there tall labware around the pick-up or the destination?"],
            ["Check grip width, grip height and clearance (check_transport_clearance) before the move."],
        )
    if family == "tips" or _TIPS.search(message):
        return _advice(
            "A tip step failed.",
            "recover",
            "Check the tip rack and the channels, then retry with tips that are really there.",
            ["Does the rack on the deck hold tips where the counter says?", "Are tips already on the channels?"],
            ["Set the tip counters after adding racks.", "Seat tip racks fully in the carrier."],
        )
    if family == "pipetting" or _LIQUID.search(message):
        return _advice(
            "A pipetting step failed on the liquid.",
            "recover",
            "Check the liquid in the wells named in the error before retrying.",
            ["Is there enough liquid in the source?", "Is there foam, a clot, a seal or a lid?"],
            ["Spin down plates and remove seals and lids before pipetting.",
             "Use cLLD with submerge depth and liquid following when the level is unknown.",
             "Pick the liquid class for the liquid, tip and volume."],
        )
    if family == "loading":
        return _advice(
            "Loading or unloading failed.",
            "recover",
            "Check that the carrier is on its tracks and nothing blocks the load tray, then retry.",
            ["Is the carrier fully on the tray at the right track?"],
            ["Push carriers onto the tracks squarely and keep the load tray clear."],
        )
    return _advice(
        "The instrument reported an error.",
        "cancel",
        "Cancel the step and look at the instrument before continuing.",
        ["What do you see on the deck?"],
        ["Check that the deck matches the layout before running."],
    )


def advise(command: str, error_type: str | None, message: str | None) -> dict[str, Any]:
    """Advice for a failed *command*: summary, suggested_action ("cancel" or "recover"),
    suggested (in words), ask_user, prevention and options (the ways to recover)."""
    advice = _match(command or "", message or "")
    if error_type == ABORTED_ERROR_TYPE:
        return {
            **advice,
            "summary": f"The VENUS method was aborted. {advice['summary']}",
            "suggested_action": "restart",
            "suggested": "The session's method has ended, so the step cannot be retried. Check the deck, "
                         "then close the session and start a new one.",
            "options": [{"id": "restart", "label": "Start a new session", "tool": "close_session, start_session"}],
        }
    return {**advice, "options": [dict(option) for option in HELD_OPTIONS]}
