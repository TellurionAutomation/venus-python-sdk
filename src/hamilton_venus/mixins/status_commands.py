"""Status command methods for StarClient (Instrument category)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeVar

from hamilton_venus.exceptions import VenusError
from hamilton_venus.models import (
    CommandResponse,
    StatusConnectResponse,
    StatusInitResponse,
    StatusTadmModeResponse,
    TadmChannelType,
    TadmRecordMode,
    TadmUploadMode,
)

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from hamilton_venus._internal._async_instrument_client import _AsyncInstrumentClient

_ResponseT = TypeVar("_ResponseT", bound=CommandResponse)


class StatusCommandsMixin:
    """Mixin class providing status/connection command support to StarClient."""

    if TYPE_CHECKING:

        @property
        def _connected_instrument(self) -> _AsyncInstrumentClient: ...

        def _run(self, coro: Coroutine[Any, Any, Any]) -> Any: ...

        def _load_instrument_config(self) -> Coroutine[Any, Any, None]: ...

    @staticmethod
    def _parse_response(model_type: type[_ResponseT], response: CommandResponse) -> _ResponseT:
        return model_type.model_validate(response.model_dump(by_alias=True))

    def instrument_is_connected(self) -> bool:
        """Return whether the instrument runtime is connected and responding."""
        return self._run(self._connected_instrument.status_is_connected())

    def instrument_is_idle(self) -> bool:
        """Return whether the instrument runtime is idle (no commands running)."""
        return self._run(self._connected_instrument.status_is_idle())

    def instrument_get_tadm_mode(
        self,
        channel_type: TadmChannelType = TadmChannelType.CHANNEL_1ML,
    ) -> StatusTadmModeResponse:
        """Return the instrument's TADM mode for one channel type.

        Reads the instrument configuration, so it works without a connected instrument
        (a started session is enough). ``return_parameters`` has ``channel``, ``enabled``
        and, only while enabled, ``mode`` (``"recording"`` or ``"monitoring"``) and
        ``upload`` (``"none"``, ``"error curves only"`` or ``"all curves"``);
        ``result.tadm_mode`` gives the mode as a :class:`~hamilton_venus.models.TadmMode`.

        Use it before choosing a liquid class: in Monitoring mode a volume with no
        recorded TADM band cancels the function, so pick a class that has bands.

        Args:
            channel_type: A :class:`~hamilton_venus.models.TadmChannelType` (CHANNEL_1ML = 0,
                CHANNEL_5ML = 1, MPH96 = 2).
        """
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="status.getTADMMode",
                parameters={"channelType": int(channel_type)},
            )
        )
        return self._parse_response(StatusTadmModeResponse, response)

    def instrument_set_tadm_mode(
        self,
        enabled: bool,
        channel_type: TadmChannelType = TadmChannelType.CHANNEL_1ML,
        mode: TadmRecordMode | None = None,
        upload: TadmUploadMode | None = None,
    ) -> StatusTadmModeResponse:
        """Set the instrument's TADM mode for one channel type.

        **Call it before connecting the instrument**: it is refused while the instrument is
        connected. Start the client with ``auto_connect=False``, set the mode, then call
        ``instrument_connect()``. Raises ``VenusError`` if the instrument is already connected.

        Args:
            enabled: Required. Turn TADM on or off for this channel type.
            channel_type: A :class:`~hamilton_venus.models.TadmChannelType` (CHANNEL_1ML = 0,
                CHANNEL_5ML = 1, MPH96 = 2).
            mode: A :class:`~hamilton_venus.models.TadmRecordMode` (RECORDING = 0,
                MONITORING = 1). ``None`` keeps the current setting.
            upload: A :class:`~hamilton_venus.models.TadmUploadMode` (NONE = 0,
                ERROR_CURVES_ONLY = 1, ALL_CURVES = 2). ``None`` keeps the current setting.

        Returns:
            StatusTadmModeResponse with the resulting settings (same as
            ``instrument_get_tadm_mode``).
        """
        if self.instrument_is_connected():
            raise VenusError(
                "instrument_set_tadm_mode can only be called before the instrument is connected. "
                "Start the client with auto_connect=False, set the TADM mode, then call instrument_connect()."
            )
        parameters: dict[str, Any] = {"channelType": int(channel_type), "enabled": bool(enabled)}
        if mode is not None:
            parameters["mode"] = int(mode)
        if upload is not None:
            parameters["upload"] = int(upload)
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="status.setTADMMode",
                parameters=parameters,
            )
        )
        return self._parse_response(StatusTadmModeResponse, response)

    def instrument_init(self, force_init: bool = False) -> StatusInitResponse:
        """Initialize the instrument, optionally forcing re-initialization.

        If an autoload is configured, it then moves to its park track (the
        highest load track), so keep that area clear.

        Args:
            force_init: If True, force re-initialization even if already initialized.

        Returns:
            StatusInitResponse with success status and any error details.
        """
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="status.init",
                parameters={"forceInit": force_init},
            )
        )
        return self._parse_response(StatusInitResponse, response)

    def instrument_connect(self, initialize: bool = True) -> StatusConnectResponse:
        """Connect the instrument runtime, optionally initializing the instrument."""
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="status.connect",
                parameters={"initialize": initialize},
            )
        )
        self._run(self._load_instrument_config())
        return self._parse_response(StatusConnectResponse, response)

    def instrument_terminate(self) -> CommandResponse:
        """Terminate the current method execution."""
        return self._run(
            self._connected_instrument.venus.send_command(
                category="Instrument",
                action_name="status.terminate",
            )
        )

