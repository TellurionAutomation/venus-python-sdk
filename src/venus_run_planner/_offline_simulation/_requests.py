"""Request-model contracts used by offline simulation."""

from __future__ import annotations

import warnings
from collections.abc import Iterator, Mapping
from typing import Any, Final

from pydantic import BaseModel, ValidationError

from hamilton_venus.models import (
    Add1mLCoreGripParameters,
    Add5mLCoreGripParameters,
    AddQCGParameters,
    ArmIdParameters,
    AspirateParameters,
    AutoloadLoadCarrierByIdParameters,
    AutoloadLoadCarrierByTrackParameters,
    AutoloadMoveParameters,
    AutoloadUnloadCarrierByIdParameters,
    AutoloadUnloadCarrierByTrackParameters,
    ChannelDispenseOnTheFlyParameters,
    ChannelMoveAxisParameters,
    DeckGetRackIdsFromDeckParameters,
    DeckGetSavedParameters,
    DeckImportParameters,
    DeckImportRackAsSiteParameters,
    DeckLoadParameters,
    DeckNameParameters,
    DeckSaveParameters,
    DetectLiquidLevelParameters,
    DispenseParameters,
    FirmwareCommandParameters,
    GetLiquidClassParameters,
    GetTransportToolParameters,
    InstrumentConnectParameters,
    IswapGetLabwareParameters,
    IswapMoveLabwareParameters,
    IswapMoveToWasteParameters,
    IswapPresentAndScanParameters,
    IswapPutLabwareParameters,
    LabwareCoordinatesParameters,
    LabwareDefinitionImportParameters,
    LabwareDefinitionParameters,
    LabwareFilterParameters,
    LabwareNameParameters,
    LabwareParamsFromIdParameters,
    LayoutAddCarrierParameters,
    LayoutAddCarrierToSiteParameters,
    LayoutAddLiddedPlateParameters,
    LayoutAddLiquidWasteParameters,
    LayoutAddNTRParameters,
    LayoutAddPlateParameters,
    LayoutAddSplitWellSiteParameters,
    LayoutAddTipRackParameters,
    LayoutAddTipSupportParameters,
    LayoutAddTransportSiteParameters,
    LayoutAddTubesToCarrierParameters,
    LayoutCarrierParameters,
    LayoutMoveCarrierParameters,
    LayoutRemoveLabwareParameters,
    LayoutShiftLabwareParameters,
    LayoutTiltLabwareParameters,
    LayoutTopLabwareParameters,
    LiquidClassDefinitionsParameters,
    LiquidClassDeleteParameters,
    LiquidClassesParameters,
    LiquidClassImportParameters,
    LiquidClassNamesParameters,
    MagPipAspirateParameters,
    MagPipDispenseOnTheFlyParameters,
    MagPipDispenseParameters,
    MPH96ClearTipSupportParameters,
    MPH96DetectLiquidLevelParameters,
    MPH96LiquidHandlingParameters,
    MPH96MoveAxisParameters,
    MPH96TipEjectParameters,
    MPH96TipPickupParameters,
    MPH96TipPickupPartialParameters,
    MPH384DetectLiquidLevelParameters,
    MPH384LiquidHandlingParameters,
    MPH384MoveAxisParameters,
    MPH384TipEjectParameters,
    MPH384TipPickupParameters,
    PipArmMoveToParameters,
    RemoveTransportToolParameters,
    SetTipCounterParameters,
    ShowTipCountersParameters,
    StatusLightSetFrontLightParameters,
    StatusLightSetInteriorLightParameters,
    TeachingLabwareDimensionsParameters,
    TeachingMeasureXYParameters,
    TeachingMeasureZParameters,
    TeachingMoveParameters,
    TeachingSetChannelParameters,
    TipEjectParameters,
    TipPickupParameters,
    TipPoolParameters,
    TrackIdParameters,
    TrackingGetBarcodeLocationsParameters,
    TrackingGetLabwareDetailsParameters,
    TrackingSetBarcodesParameters,
    TrackingSetLabwareVolumeParameters,
    TransportHoldLidParameters,
    TransportParameters,
    TransportPresentAndScanParameters,
    TransportReturnPlateParameters,
    TransportToWasteParameters,
    UpdateLiquidClassParameters,
)


class OfflineRequestError(RuntimeError):
    """A command's parameters do not match the SDK request model the simulator expects."""


class OfflineFidelityWarning(UserWarning):
    """The offline simulator continued past a request it could not validate against an SDK model.

    After a non-strict validation failure the handler gets the raw parameters without the strict view, so reads of
    keys the model does not define are not caught.
    """


# Channel actions sent through ``_slot_align`` (marked below) keep only model aliases as keys: it copies the
# dumped payload and replaces per-channel list values in place, never adding or removing keys. List values are
# padded and reindexed to ``max(channels)``, so validation runs on the post-alignment payload.
CHANNEL_ACTION_PREFIXES: Final = ("channels.1mL", "channels.5mL", "channels.MagPip")

_ACTION_REQUEST_MODELS: Final[dict[str, type[BaseModel]]] = {
    "autoload.isTrackOccupied": TrackIdParameters,
    "autoload.loadCarrierById": AutoloadLoadCarrierByIdParameters,
    "autoload.loadCarrierByTrack": AutoloadLoadCarrierByTrackParameters,
    "autoload.moveTo": AutoloadMoveParameters,
    "autoload.unloadCarrierById": AutoloadUnloadCarrierByIdParameters,
    "autoload.unloadCarrierByTrack": AutoloadUnloadCarrierByTrackParameters,
    "channels.1mL.aspirate": AspirateParameters,  # slot-aligned
    "channels.1mL.detectLiquidLevel": DetectLiquidLevelParameters,
    "channels.1mL.dispense": DispenseParameters,  # slot-aligned
    "channels.1mL.dispenseOnTheFly": ChannelDispenseOnTheFlyParameters,
    "channels.1mL.moveAxis": ChannelMoveAxisParameters,  # slot-aligned
    "channels.1mL.tipEject": TipEjectParameters,
    "channels.1mL.tipPickup": TipPickupParameters,
    "channels.5mL.aspirate": AspirateParameters,  # slot-aligned
    "channels.5mL.detectLiquidLevel": DetectLiquidLevelParameters,
    "channels.5mL.dispense": DispenseParameters,  # slot-aligned
    "channels.5mL.dispenseOnTheFly": ChannelDispenseOnTheFlyParameters,
    "channels.5mL.moveAxis": ChannelMoveAxisParameters,  # slot-aligned
    "channels.5mL.tipEject": TipEjectParameters,
    "channels.5mL.tipPickup": TipPickupParameters,
    "channels.MagPip.aspirate": MagPipAspirateParameters,  # slot-aligned
    "channels.MagPip.detectLiquidLevel": DetectLiquidLevelParameters,
    "channels.MagPip.dispense": MagPipDispenseParameters,  # slot-aligned
    "channels.MagPip.dispenseOnTheFly": MagPipDispenseOnTheFlyParameters,
    "channels.MagPip.moveAxis": ChannelMoveAxisParameters,  # slot-aligned
    "channels.MagPip.tipEject": TipEjectParameters,
    "channels.MagPip.tipPickup": TipPickupParameters,
    "deck.deleteSavedDeck": DeckNameParameters,
    "deck.getRackIdsFromDeck": DeckGetRackIdsFromDeckParameters,
    "deck.getSavedDeck": DeckGetSavedParameters,
    "deck.importDeck": DeckImportParameters,
    "deck.importRackAsSite": DeckImportRackAsSiteParameters,
    "deck.loadDeck": DeckLoadParameters,
    "deck.saveDeck": DeckSaveParameters,
    "firmware.command": FirmwareCommandParameters,
    "labware.add1mLCoreGrip": Add1mLCoreGripParameters,
    "labware.add5mLCoreGrip": Add5mLCoreGripParameters,
    "labware.addCarrier": LayoutAddCarrierParameters,
    "labware.addCarrierToSite": LayoutAddCarrierToSiteParameters,
    "labware.addLabwareDefinition": LabwareDefinitionParameters,
    "labware.addLid": LayoutAddPlateParameters,
    "labware.addLiddedPlate": LayoutAddLiddedPlateParameters,
    "labware.addLiquidWaste": LayoutAddLiquidWasteParameters,
    "labware.addNTR": LayoutAddNTRParameters,
    "labware.addPlate": LayoutAddPlateParameters,
    "labware.addQCG": AddQCGParameters,
    "labware.addReservoir": LayoutAddPlateParameters,
    "labware.addSampleTubeCarrier": LayoutAddCarrierParameters,
    "labware.addSplitWellSite": LayoutAddSplitWellSiteParameters,
    "labware.addTipBox": LayoutAddTipRackParameters,
    "labware.addTipRack": LayoutAddTipRackParameters,
    "labware.addTipSupport": LayoutAddTipSupportParameters,
    "labware.addTransportSite": LayoutAddTransportSiteParameters,
    "labware.addTubesToCarrier": LayoutAddTubesToCarrierParameters,
    "labware.deleteLabwareDefinition": LabwareNameParameters,
    "labware.getLabwareDefinition": LabwareNameParameters,
    "labware.getLabwareDefinitions": LabwareFilterParameters,
    "labware.getLabwareParamsFromID": LabwareParamsFromIdParameters,
    "labware.importLabwareDefinition": LabwareDefinitionImportParameters,
    "labware.moveCarrier": LayoutMoveCarrierParameters,
    "labware.removeLabware": LayoutRemoveLabwareParameters,
    "labware.removeTransportTool": RemoveTransportToolParameters,
    "labware.shiftLabware": LayoutShiftLabwareParameters,
    "labware.tiltLabware": LayoutTiltLabwareParameters,
    "labware.updateLabwareDefinition": LabwareDefinitionParameters,
    "liquidClass.deleteLiquidClass": LiquidClassDeleteParameters,
    "liquidClass.getLiquidClass": GetLiquidClassParameters,
    "liquidClass.getLiquidClassDefinitions": LiquidClassDefinitionsParameters,
    "liquidClass.getLiquidClasses": LiquidClassesParameters,
    "liquidClass.importLiquidClassDefinitions": LiquidClassImportParameters,
    "liquidClass.pullLiquidClasses": LiquidClassNamesParameters,
    "liquidClass.pushLiquidClasses": LiquidClassNamesParameters,
    "liquidClass.updateLiquidClass": UpdateLiquidClassParameters,
    "mph384.aspirate": MPH384LiquidHandlingParameters,
    "mph384.detectLiquidLevel": MPH384DetectLiquidLevelParameters,
    "mph384.dispense": MPH384LiquidHandlingParameters,
    "mph384.moveAxis": MPH384MoveAxisParameters,
    "mph384.tipEject": MPH384TipEjectParameters,
    "mph384.tipPickup": MPH384TipPickupParameters,
    "mph96.aspirate": MPH96LiquidHandlingParameters,
    "mph96.clearTipSupport": MPH96ClearTipSupportParameters,
    "mph96.detectLiquidLevel": MPH96DetectLiquidLevelParameters,
    "mph96.dispense": MPH96LiquidHandlingParameters,
    "mph96.moveAxis": MPH96MoveAxisParameters,
    "mph96.tipEject": MPH96TipEjectParameters,
    "mph96.tipPickup": MPH96TipPickupParameters,
    "mph96.tipPickupPartial": MPH96TipPickupPartialParameters,
    "pipArm.getXPosition": ArmIdParameters,
    "pipArm.moveTo": PipArmMoveToParameters,
    "pipArm.parkLeft": ArmIdParameters,
    "pipArm.parkRight": ArmIdParameters,
    "status.connect": InstrumentConnectParameters,
    "status.getAvailableCarrierSites": LayoutCarrierParameters,
    "status.getLabwareCoordinates": LabwareCoordinatesParameters,
    "status.getLabwareLocation": LabwareParamsFromIdParameters,
    "status.getLabwareOnCarrier": LayoutCarrierParameters,
    "status.getLabwarePositions": LabwareParamsFromIdParameters,
    "status.getOccupiedCarrierSites": LayoutCarrierParameters,
    "status.getTopLabware": LayoutTopLabwareParameters,
    "status.getTransportTool": GetTransportToolParameters,
    "status.isTrackOccupied": TrackIdParameters,
    "statusLight.setFrontLight": StatusLightSetFrontLightParameters,
    "statusLight.setInteriorLight": StatusLightSetInteriorLightParameters,
    "teaching.1mL.getLabwareDimensions": TeachingLabwareDimensionsParameters,
    "teaching.1mL.measureXY": TeachingMeasureXYParameters,
    "teaching.1mL.measureZHeight": TeachingMeasureZParameters,
    "teaching.1mL.moveChannelToPosition": TeachingMoveParameters,
    "teaching.1mL.setTeachingChannel": TeachingSetChannelParameters,
    "tipPool.getAvailableTips": TipPoolParameters,
    "tipPool.getEmptyTips": TipPoolParameters,
    "tipPool.getMissingRacks": TipPoolParameters,
    "tipPool.getTipCounter": TipPoolParameters,
    "tipPool.initializeTipCounter": TipPoolParameters,
    "tipPool.resetTipCounter": TipPoolParameters,
    "tipPool.setTipCounter": SetTipCounterParameters,
    "tipPool.showTipCounter": TipPoolParameters,
    "tipPool.showTipCounters": ShowTipCountersParameters,
    "tracking.getBarcodeLocations": TrackingGetBarcodeLocationsParameters,
    "tracking.getLabwareDetails": TrackingGetLabwareDetailsParameters,
    "tracking.setBarcodes": TrackingSetBarcodesParameters,
    "tracking.setLabwareVolume": TrackingSetLabwareVolumeParameters,
    "transport.1mL.holdLid": TransportHoldLidParameters,
    "transport.1mL.moveLabware": TransportParameters,
    "transport.1mL.moveToWaste": TransportToWasteParameters,
    "transport.1mL.presentAndScan": TransportPresentAndScanParameters,
    "transport.1mL.returnLabware": TransportReturnPlateParameters,
    "transport.5mL.holdLid": TransportHoldLidParameters,
    "transport.5mL.moveLabware": TransportParameters,
    "transport.5mL.moveToWaste": TransportToWasteParameters,
    "transport.5mL.presentAndScan": TransportPresentAndScanParameters,
    "transport.5mL.returnLabware": TransportReturnPlateParameters,
    "transport.iswap.getLabware": IswapGetLabwareParameters,
    "transport.iswap.moveLabware": IswapMoveLabwareParameters,
    "transport.iswap.moveToWaste": IswapMoveToWasteParameters,
    "transport.iswap.presentAndScan": IswapPresentAndScanParameters,
    "transport.iswap.putLabware": IswapPutLabwareParameters,
}

_UNTYPED_REQUESTS: Final[dict[str, str]] = {
    "HHS.createStarDevice": "dict literal, no SDK model",
    "HHS.createUsbDevice": "dict literal, no SDK model",
    "HHS.getDeviceIds": "no parameters",
    "HHS.getStatus": "no parameters",
    "HHS.setPlateLock": "dict literal, no SDK model",
    "HHS.startShaker": "dict literal, no SDK model",
    "HHS.startTempControl": "dict literal, no SDK model",
    "HHS.stopShaker": "optional deviceId dict literal, no SDK model",
    "HHS.stopTempControl": "optional deviceId dict literal, no SDK model",
    "HHS.terminate": "no parameters",
    "HHS.waitForShaker": "optional deviceId dict literal, no SDK model",
    "HHS.waitForTempControl": "optional deviceId dict literal, no SDK model",
    "WXS.getWeight": "dict built conditionally, no SDK model",
    "WXS.initializeBalance": "dict built conditionally, no SDK model",
    "WXS.internalCalibration": "no parameters",
    "WXS.resetScale": "no parameters",
    "WXS.setScaleParameters": "dict built conditionally, no SDK model",
    "WXS.setZero": "dict built conditionally, no SDK model",
    "WXS.tare": "dict built conditionally, no SDK model",
    "WXS.terminateBalance": "no parameters",
    "autoload.getCarrierSensorStatus": "no parameters",
    "autoload.parkLeft": "no parameters",
    "autoload.parkRight": "no parameters",
    "channels.1mL.getStatus": "no parameters",
    "channels.1mL.tipCheck": "no parameters",
    "channels.5mL.getStatus": "no parameters",
    "channels.5mL.tipCheck": "no parameters",
    "channels.MagPip.getStatus": "no parameters",
    "channels.MagPip.tipCheck": "no parameters",
    "configuration.disableCleanup": "no parameters",
    "configuration.getConfiguration": "no parameters",
    "configuration.getDeckDimensions": "no parameters",
    "configuration.getDeckTracks": "no parameters",
    "configuration.getSerialNumber": "no parameters",
    "configuration.getWasteLocations": "no parameters",
    "deck.getCurrentLayout": "no parameters (empty dict literal)",
    "deck.getPreviousDeck": "no parameters",
    "deck.getSavedDecks": "no parameters",
    "deck.setSavedDeck": "DeckSetSavedParameters.wire() flattens sections, so keys are not model aliases",
    "firmware.debugMode": "dict literal, no SDK model",
    "frontCover.isClosed": "no parameters",
    "frontCover.isLocked": "no parameters",
    "frontCover.lock": "no parameters",
    "frontCover.unlock": "no parameters",
    "labware.addChannelLiquidWaste": "no parameters",
    "labware.getLabwareTypes": "no parameters",
    "liquidClass.getLiquidDevices": "no parameters",
    "liquidClass.getLiquidNames": "no parameters",
    "liquidClass.getTipTypes": "no parameters",
    "loadTray.lowerTray": "no parameters (empty dict literal)",
    "loadTray.raiseTray": "no parameters (empty dict literal)",
    "maintenance.getDailyMaintenanceData": "no parameters",
    "maintenance.getVerificationData": "no parameters",
    "maintenance.getWeeklyMaintenanceData": "no parameters",
    "mph384.getStatus": "no parameters",
    "mph384.parkBack": "no parameters",
    "mph384.parkFront": "no parameters",
    "mph96.getStatus": "no parameters",
    "mph96.parkBack": "no parameters",
    "mph96.parkFront": "no parameters",
    "status.getAddedCarriers": "no parameters",
    "status.getAddedPlates": "no parameters",
    "status.getAddedReservoirs": "no parameters",
    "status.getAddedTipRacks": "no parameters",
    "status.getAvailableTracks": "no parameters",
    "status.getOccupiedTracks": "no parameters",
    "status.getTADMMode": "dict literal, no SDK model",
    "status.getTransportToolIds": "no parameters",
    "status.init": "dict literal, no SDK model",
    "status.setTADMMode": "dict literal, no SDK model",
    "status.terminate": "no parameters",
    "teaching.1mL.ejectTeachingNeedle": "no parameters",
    "teaching.1mL.getTeachingChannel": "no parameters",
    "teaching.1mL.isNeedlePickedUp": "no parameters",
    "teaching.1mL.pickupTeachingNeedle": "no parameters",
    "tipPool.getTipCounters": "no parameters",
    "tipPool.startLogging": "no parameters",
    "tipPool.stopLogging": "no parameters",
    "transport.1mL.clearHeldLabware": "no parameters",
    "transport.1mL.ejectGrips": "no parameters",
    "transport.1mL.isHoldingLabware": "no parameters",
    "transport.5mL.clearHeldLabware": "no parameters",
    "transport.5mL.ejectGrips": "no parameters",
    "transport.5mL.isHoldingLabware": "no parameters",
    "transport.iswap.clearHeldLabware": "no parameters",
    "transport.iswap.isHoldingLabware": "no parameters",
    "transport.iswap.park": "no parameters",
}


_SCAN_POSITIONS_ACTIONS: Final = frozenset({"autoload.loadCarrierById", "autoload.loadCarrierByTrack"})


def _model_input(action: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
    """Undoes the one wire serialization the request models cannot read back.

    The autoload models serialize ``scanPositions`` lists to a comma-joined string, but only accept the enum
    strings or a list when validating, so a real SDK request would fail its own model.
    """
    # TODO(SDK): the model should accept its own serialization. The mismatch is the scanPositions serializer vs
    # validator in src/hamilton_venus/models/command_types.py (around lines 97-125). The ASCII check keeps
    # characters like "²", which isdigit() accepts but int() rejects, from raising a raw ValueError here.
    scan_positions = parameters.get("scanPositions")
    if (
        action in _SCAN_POSITIONS_ACTIONS
        and isinstance(scan_positions, str)
        and scan_positions not in {"?", "*", ""}
        and all(part.strip().isascii() and part.strip().isdigit() for part in scan_positions.split(","))
    ):
        return {**parameters, "scanPositions": [int(part) for part in scan_positions.split(",")]}
    return parameters


def _aliases(model: type[BaseModel]) -> frozenset[str]:
    return frozenset(field.alias or name for name, field in model.model_fields.items())


class _RequestView(Mapping[str, Any]):
    """Read-only view of the parameters as sent that rejects keys the request model does not define.

    Only ``[]`` and ``get`` check the key against the model's aliases. ``in``, iteration, ``.items()``, ``keys()``,
    ``values()`` and copies such as ``dict(view)`` read the sent parameters directly and are not alias-checked. Use
    ``sent`` for a deliberate opt-out.
    """

    def __init__(self, action: str, model: type[BaseModel], parameters: Mapping[str, Any]) -> None:
        self._action = action
        self._model = model
        self._aliases = _aliases(model)
        self._parameters = parameters

    def __getitem__(self, key: str) -> Any:
        if key not in self._aliases:
            raise OfflineRequestError(
                f"{self._action}: handler read {key!r}, which is not a field alias of {self._model.__name__} "
                f"(aliases: {sorted(self._aliases)})"
            )
        return self._parameters[key]

    def sent(self, key: str, default: Any = None) -> Any:
        """Returns the value if the key was sent, else the default, without the alias check.

        For handlers that serve several models (like ``labware.add*``), where a key may be defined by only some of
        them. Every use is a deliberate opt-out of the strict check.
        """
        return self._parameters.get(key, default)

    def __contains__(self, key: object) -> bool:
        return key in self._parameters

    def __iter__(self) -> Iterator[str]:
        return iter(self._parameters)

    def __len__(self) -> int:
        return len(self._parameters)


def sent_value(parameters: Mapping[str, Any], key: str, default: Any = None) -> Any:
    """Reads a key without the alias check from either a strict view or the plain dict untyped actions get."""
    if isinstance(parameters, _RequestView):
        return parameters.sent(key, default)
    return parameters.get(key, default)


def prepare_request(action: str, parameters: Mapping[str, Any] | None, *, strict: bool) -> Mapping[str, Any]:
    """Validates a request against its SDK model and returns what the handler may read.

    Args:
        action: The VENUS action name.
        parameters: The parameters as sent, or None.
        strict: Whether a mismatch raises instead of warning.

    Returns:
        A read-only view that rejects non-model keys for typed actions, otherwise the plain parameters.

    Raises:
        OfflineRequestError: In strict mode when the action is unknown or the parameters do not match.
    """
    raw: Mapping[str, Any] = {} if parameters is None else parameters
    if action in _UNTYPED_REQUESTS:
        return raw
    model = _ACTION_REQUEST_MODELS.get(action)
    if model is None:
        _report(strict, f"{action}: no request model or untyped-request entry is registered for this action")
        return raw

    problems: list[str] = []
    extras = sorted(set(raw) - _aliases(model))
    if extras:
        problems.append(f"keys not in the model: {extras}")
    try:
        model.model_validate(_model_input(action, raw))
    except ValidationError as exc:
        problems.append(str(exc))
    if problems:
        _report(strict, f"{action}: parameters rejected by {model.__name__}: {'; '.join(problems)}")
        return raw
    return _RequestView(action, model, raw)


def _report(strict: bool, message: str) -> None:
    if strict:
        raise OfflineRequestError(message)
    warnings.warn(message, OfflineFidelityWarning, stacklevel=4)
