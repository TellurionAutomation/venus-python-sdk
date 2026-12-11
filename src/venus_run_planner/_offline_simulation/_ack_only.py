"""Actions that the offline simulator acknowledges without returning any data."""

from __future__ import annotations

from typing import Final

from venus_run_planner._offline_simulation._requests import CHANNEL_ACTION_PREFIXES

_STATE_ONLY = "updates simulator state; VENUS returns no data"
_DEVICE_COMMAND = "hardware command with no simulated effect; VENUS returns no data"
_TIP_POOL_UNNAMED = "returns no data when the call names no tip pool"

_STATIC_ACK_ONLY_ACTIONS: Final[dict[str, str]] = {
    "autoload.moveTo": _DEVICE_COMMAND,
    "autoload.parkLeft": _DEVICE_COMMAND,
    "autoload.parkRight": _DEVICE_COMMAND,
    "autoload.unloadCarrierById": _STATE_ONLY,
    "autoload.unloadCarrierByTrack": _STATE_ONLY,
    "configuration.disableCleanup": _DEVICE_COMMAND,
    "status.terminate": _STATE_ONLY,
    "statusLight.setFrontLight": _DEVICE_COMMAND,
    "statusLight.setInteriorLight": _DEVICE_COMMAND,
    "loadTray.lowerTray": _DEVICE_COMMAND,
    "loadTray.raiseTray": _DEVICE_COMMAND,
    "frontCover.lock": _STATE_ONLY,
    "frontCover.unlock": _STATE_ONLY,
    "pipArm.moveTo": _DEVICE_COMMAND,
    "pipArm.parkLeft": _DEVICE_COMMAND,
    "pipArm.parkRight": _DEVICE_COMMAND,
    "deck.setSavedDeck": _STATE_ONLY,
    "deck.saveDeck": _STATE_ONLY,
    "deck.loadDeck": _STATE_ONLY,
    "deck.deleteSavedDeck": _STATE_ONLY,
    "tipPool.initializeTipCounter": _STATE_ONLY,
    "tipPool.resetTipCounter": _STATE_ONLY,
    "tipPool.setTipCounter": _STATE_ONLY,
    "tipPool.startLogging": _STATE_ONLY,
    "tipPool.stopLogging": _STATE_ONLY,
    "labware.addLabwareDefinition": _STATE_ONLY,
    "labware.updateLabwareDefinition": _STATE_ONLY,
    "labware.deleteLabwareDefinition": _STATE_ONLY,
    "labware.addSplitWellSite": "split-well sites are not tracked; VENUS returns no data",
    "labware.shiftLabware": "labware shift is not tracked; VENUS returns no data",
    "labware.tiltLabware": "labware tilt is not tracked; VENUS returns no data",
    "liquidClass.pullLiquidClasses": "no VENUS liquid class store to sync with offline",
    "liquidClass.pushLiquidClasses": "no VENUS liquid class store to sync with offline",
    "liquidClass.updateLiquidClass": _STATE_ONLY,
    "tracking.setLabwareVolume": _STATE_ONLY,
    "teaching.1mL.ejectTeachingNeedle": _STATE_ONLY,
    "transport.iswap.park": _STATE_ONLY,
    "mph96.tipPickup": _TIP_POOL_UNNAMED,
    "mph96.tipPickupPartial": _TIP_POOL_UNNAMED,
    "mph96.tipEject": _STATE_ONLY,
    "mph96.parkBack": _STATE_ONLY,
    "mph96.parkFront": _STATE_ONLY,
    "mph384.tipPickup": _TIP_POOL_UNNAMED,
    "mph384.tipEject": _STATE_ONLY,
    "mph384.parkBack": _STATE_ONLY,
    "mph384.parkFront": _STATE_ONLY,
}

_CHANNEL_ACK_ONLY_OPERATIONS: Final[dict[str, str]] = {
    "tipPickup": _TIP_POOL_UNNAMED,
    "tipEject": _STATE_ONLY,
    "dispenseOnTheFly": _STATE_ONLY,
}

ACK_ONLY_ACTIONS: Final[dict[str, str]] = {
    **_STATIC_ACK_ONLY_ACTIONS,
    **{
        f"{prefix}.{operation}": reason
        for prefix in CHANNEL_ACTION_PREFIXES
        for operation, reason in _CHANNEL_ACK_ONLY_OPERATIONS.items()
    },
}
