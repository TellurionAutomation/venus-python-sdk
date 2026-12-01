"""MPH384 (384-channel head) command methods for StarClient / VantageClient."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from hamilton_venus.models import (
    CommandResponse,
    HeadAspirationResponse,
    MPH384AspirateSettings,
    MPH384DetectLiquidLevelParameters,
    MPH384DispenseSettings,
    MPH384GetStatusResponse,
    MPH384LiquidHandlingParameters,
    MPH384MoveAxisParameters,
    MPH384TipEjectParameters,
    MPH384TipPickupParameters,
)
from hamilton_venus.models.enums import (
    Axis,
    CapacitiveLLD,
    CoordinateMode,
    EjectMode,
)

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from hamilton_venus._internal._async_instrument_client import _AsyncInstrumentClient


class MPH384CommandsMixin:
    """Mixin providing MPH384 (384-channel head) commands.

    The MPH384 always works on the full 384-tip set. Well subset selection
    (``mphSelection``) is read by the VENUS controller but is not supported
    here yet; it may be added in a future update.
    """

    if TYPE_CHECKING:

        @property
        def _connected_instrument(self) -> _AsyncInstrumentClient: ...

        def _run(self, coro: Coroutine[Any, Any, Any]) -> Any: ...

    def tip_pick_up_mph384(
        self,
        labware_id: str | None = None,
        tip_pool: str | None = None,
    ) -> CommandResponse:
        """Pick up a full set of tips with the MPH384 head.

        Pass either ``labware_id`` (manual mode) or ``tip_pool``.
        """
        parameters = MPH384TipPickupParameters(labware_id=labware_id, tip_pool=tip_pool)
        return self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="mph384.tipPickup",
                parameters=parameters.model_dump(by_alias=True, exclude_none=True),
            )
        )

    def tip_eject_mph384(
        self,
        eject_mode: EjectMode = EjectMode.WASTE,
        tip_pool: str | None = None,
        labware_id: str | None = None,
    ) -> CommandResponse:
        """Eject MPH384 tips.

        ``tip_pool`` is used with ``EjectMode.TIP_POOL``; ``labware_id`` with
        ``EjectMode.POSITIONS``.
        """
        parameters = MPH384TipEjectParameters(
            eject_mode=eject_mode,
            tip_pool=tip_pool,
            labware_id=labware_id,
        )
        return self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="mph384.tipEject",
                parameters=parameters.model_dump(by_alias=True, exclude_none=True),
            )
        )

    def aspirate_mph384(
        self,
        labware_id: str,
        *,
        volume: float,
        liquid_class: str,
        settings: MPH384AspirateSettings | None = None,
    ) -> HeadAspirationResponse:
        """Aspirate liquid with the MPH384 head from the specified labware.

        The response's ``definition`` is the full definition of the liquid class used.
        """
        resolved_settings = settings or MPH384AspirateSettings()
        parameters = MPH384LiquidHandlingParameters(
            labware_id=labware_id,
            volume=volume,
            liquid_class=liquid_class,
            **resolved_settings.model_dump(),
        )
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="mph384.aspirate",
                parameters=parameters.model_dump(by_alias=True, exclude_none=True),
            )
        )
        return HeadAspirationResponse.model_validate(response.model_dump(by_alias=True))

    def dispense_mph384(
        self,
        labware_id: str,
        *,
        volume: float,
        settings: MPH384DispenseSettings | None = None,
    ) -> CommandResponse:
        """Dispense liquid with the MPH384 head into the specified labware.

        Dispense has no liquid-class parameter of its own — the liquid class
        used is whichever one the head aspirated with.
        """
        resolved_settings = settings or MPH384DispenseSettings()
        parameters = MPH384LiquidHandlingParameters(
            labware_id=labware_id,
            volume=volume,
            **resolved_settings.model_dump(),
        )
        return self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="mph384.dispense",
                parameters=parameters.model_dump(by_alias=True, exclude_none=True),
            )
        )

    def mph384_park_back(self) -> CommandResponse:
        """Park the MPH384 head at its rear parking position."""
        return self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="mph384.parkBack",
            )
        )

    def mph384_park_front(self) -> CommandResponse:
        """Park the MPH384 head at its front parking position."""
        return self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="mph384.parkFront",
            )
        )

    def mph384_move_axis(
        self,
        axis: Axis,
        value: float,
        mode: CoordinateMode = CoordinateMode.ABSOLUTE,
        *,
        safety_bypass_token: str | None = None,
    ) -> CommandResponse:
        """Move the MPH384 head along the selected axis.

        Args:
            axis: The mechanical axis to move (X, Y, or Z).
            value: Target position or distance in mm.
            safety_bypass_token: Optional token to bypass safety checks.
                VENUS runs its normal safety validation when this is
                omitted; pass the exact literal :data:`hamilton_venus.OVERRIDE_SAFETY_CHECKS`
                to bypass it. It is not an arbitrary flag -- any other string
                is rejected.

                .. warning::

                   Bypassing safety checks risks collisions that can damage hardware
                   or cause injury. Using this token waives vendor liability for any
                   resulting damage.
            mode: Absolute or relative coordinate mode.
        """
        parameters = MPH384MoveAxisParameters(
            axis=axis,
            value=value,
            mode=mode,
            safety_bypass_token=safety_bypass_token,
        )
        return self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="mph384.moveAxis",
                parameters=parameters.model_dump(by_alias=True, exclude_none=True),
            )
        )

    def mph384_detect_liquid_level(
        self,
        labware_id: str,
        capacitive_lld: CapacitiveLLD = CapacitiveLLD.MAX,
    ) -> CommandResponse:
        """Detect liquid level with the MPH384 head."""
        parameters = MPH384DetectLiquidLevelParameters(
            labware_id=labware_id,
            capacitive_lld=capacitive_lld,
        )
        return self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="mph384.detectLiquidLevel",
                parameters=parameters.model_dump(by_alias=True, exclude_none=True),
            )
        )

    def get_status_mph384(self) -> MPH384GetStatusResponse:
        """Return the MPH384 head's current X/Y/Z position and tip-loaded status."""
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="mph384.getStatus",
            )
        )
        return MPH384GetStatusResponse.model_validate(response.model_dump(by_alias=True))
