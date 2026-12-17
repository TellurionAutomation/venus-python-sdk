"""Which firmware step a simulated error has to be armed on, from the SDK's own constants.

An error fires only when the command that follows sends its step: iswap_transport never sends
"Move Plate", so an error armed there is silently ignored. Choosing the step from the command,
and taking only exact constant text, leaves nothing to guess or to fuzzy-match.
"""

from __future__ import annotations

from enum import StrEnum

from hamilton_venus.error_simulator._generated_steps import StarStep as Step  # Vantage's texts are the same

_PIPETTING = {
    "aspirate": Step.ASPIRATE,
    "dispense": Step.DISPENSE,
    "dispense_on_the_fly": Step.DISPENSE_ON_THE_FLY,
    "tip_pickup": Step.TIP_PICK_UP,
    "tip_eject": Step.TIP_EJECT,
}
# SDK command -> the steps it sends, in order.
COMMAND_STEPS: dict[str, tuple[Step, ...]] = {
    **{f"{name}{channels}": (step,) for name, step in _PIPETTING.items() for channels in ("", "_5ml", "_magpip")},
    **{f"{name}_{head}": (step,) for name, step in (("aspirate", Step.ASPIRATE), ("dispense", Step.DISPENSE),
                                                    ("tip_eject", Step.TIP_EJECT))
       for head in ("mph96", "mph384")},
    "tip_pick_up_mph96": (Step.TIP_PICK_UP,),
    "tip_pick_up_mph384": (Step.TIP_PICK_UP,),
    "iswap_transport": (Step.GET_PLATE, Step.PLACE_PLATE),
    "iswap_transport_to_waste": (Step.GET_PLATE, Step.PLACE_PLATE),
    "iswap_get_labware": (Step.GET_PLATE,),
    "iswap_get_labware_complex_movement": (Step.GET_PLATE,),
    "iswap_put_labware": (Step.PLACE_PLATE,),
    "iswap_put_labware_complex_movement": (Step.PLACE_PLATE,),
    "iswap_park": (Step.PARK,),
    "core_transport": (Step.GET_PLATE, Step.PLACE_PLATE),
    "core_5ml_transport": (Step.GET_PLATE, Step.PLACE_PLATE),
    "autoload_load_carrier_by_id": (Step.LOAD_CARRIER,),
    "autoload_load_carrier_by_track": (Step.LOAD_CARRIER,),
    "autoload_unload_carrier_by_id": (Step.UNLOAD_CARRIER,),
    "autoload_unload_carrier_by_track": (Step.UNLOAD_CARRIER,),
}


def exact(text: str) -> str:
    """*text* as a constant, which the error simulator matches exactly instead of by keyword."""
    return StrEnum("Exact", {"VALUE": text}).VALUE


def _find(value: str, valid: list[str], kind: str) -> str:
    wanted = value.strip().rstrip(".").lower()
    for candidate in valid:
        if candidate.rstrip(".").lower() == wanted:
            return candidate
    raise ValueError(f"{value!r} is not a {kind}. Use one of these exactly: {'; '.join(valid)}")


def choose_step(command: str, step: str | None, valid: list[str]) -> str:
    """The step to arm so that *command* hits it; *valid* is the module's step list."""
    sent = COMMAND_STEPS.get(command)
    if step is None:
        if sent is None:
            raise ValueError(f"Give the step for {command}, one of: {'; '.join(valid)}")
        step = sent[0]
    chosen = _find(step, valid, "firmware step of this module")
    if sent and chosen not in sent:
        raise ValueError(f"{command} never sends {chosen!r}, so the error would not fire. "
                         f"It sends: {', '.join(sent)}.")
    return chosen


def choose_error(error: str, valid: list[str]) -> str:
    """The constant text for *error*, or for each "1.<desc>" of a per-channel string."""
    items = []
    for item in (part.strip() for part in error.split(";") if part.strip()):
        channel, separator, description = item.partition(".")
        prefix = f"{channel}." if separator and channel.isdigit() else ""
        items.append(prefix + _find(description if prefix else item, valid, "error of this module"))
    return ";".join(items)
