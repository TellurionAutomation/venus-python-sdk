"""Hamilton STAR Cap (STAR_CAP) command methods for the standalone client.

Unlike the HHS / WXS device groups, these do **not** go through the VENUS
runtime -- the STAR Cap is PC-connected and driven directly (see
:mod:`hamilton_venus.star_cap`). Methods work with no instrument connection and
regardless of ``auto_connect`` / ``instrument_init()``.

Addressing mirrors the vendor HSL library: :meth:`star_cap_connect` opens one
enclosure on a COM port and returns its integer ``device_id``; every later call
takes that ``device_id``. Each reading's response reports the ``device_id`` it
came from alongside the value.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, TypeVar

from hamilton_venus.models import (
    CommandResponse,
    MessageResponse,
    StarCapConnectResponse,
    StarCapDoorStateResponse,
    StarCapFanSpeedResponse,
    StarCapFanStateResponse,
    StarCapHepaFilterStatusResponse,
    StarCapHumidityResponse,
    StarCapLastErrorMessageResponse,
    StarCapLightStateResponse,
    StarCapPrefilterStatusResponse,
    StarCapTemperatureResponse,
)
from hamilton_venus.star_cap import StarCapManager

if TYPE_CHECKING:
    from hamilton_venus.star_cap import _StarCapTransport

_ResponseT = TypeVar("_ResponseT", bound=CommandResponse)

# The STAR Cap does not go through the VENUS runtime, so it gets none of VENUS's own
# request/response trace logging -- these INFO-level logger calls are this device group's
# only record of what it did and when.
logger = logging.getLogger(__name__)


class StarCapDeviceCommands:
    """Device command group for the Hamilton STAR Cap (STAR_CAP).

    Set :attr:`_star_cap_transport` on a client instance (or subclass) to inject
    a fake transport for tests.
    """

    _star_cap_transport: _StarCapTransport | None = None

    # -- manager plumbing ---------------------------------------------------

    def _star_cap(self) -> StarCapManager:
        manager = getattr(self, "_star_cap_manager", None)
        if manager is None:
            manager = StarCapManager(
                simulate=bool(getattr(self, "_simulate", False)),
                transport=self._star_cap_transport,
            )
            self._star_cap_manager = manager
        return manager

    @staticmethod
    def _ok(model_type: type[_ResponseT], return_parameters: object) -> _ResponseT:
        return model_type.model_validate(
            {
                "returnStatus": "Success",
                "returnCode": 0,
                "returnParameters": return_parameters,
            }
        )

    # -- connection -----------------------------------------------------------

    def star_cap_connect(self, com_port: int) -> StarCapConnectResponse:
        """Open the enclosure on *com_port* and return its ``device_id``."""
        logger.info("StarCap: connecting on COM port %s", com_port)
        manager = self._star_cap()
        with manager.lock:
            device_id = manager.connect(com_port)
        logger.info("StarCap: connected device_id=%s on COM port %s", device_id, com_port)
        return self._ok(StarCapConnectResponse, {"deviceId": device_id, "comPort": com_port})

    def star_cap_disconnect(self, device_id: int) -> MessageResponse:
        """Close the enclosure's connection and forget its ``device_id``."""
        logger.info("StarCap: disconnecting device_id=%s", device_id)
        manager = self._star_cap()
        with manager.lock:
            manager.disconnect(device_id)
        logger.info("StarCap: disconnected device_id=%s", device_id)
        return self._ok(MessageResponse, {"message": "disconnected"})

    def star_cap_abort_remote_control(self, device_id: int) -> MessageResponse:
        """Abort remote control of the enclosure."""
        logger.info("StarCap: aborting remote control device_id=%s", device_id)
        manager = self._star_cap()
        with manager.lock:
            manager.resolve(device_id).abort_remote_control(device_id)
        logger.info("StarCap: remote control aborted device_id=%s", device_id)
        return self._ok(MessageResponse, {"message": "aborted"})

    # -- readings -------------------------------------------------------------

    def star_cap_get_door_state(self, device_id: int) -> StarCapDoorStateResponse:
        """Read whether the enclosure door is open."""
        logger.info("StarCap: reading door state device_id=%s", device_id)
        manager = self._star_cap()
        with manager.lock:
            door_state = manager.resolve(device_id).get_door_state(device_id)
        logger.info("StarCap: door state device_id=%s is %s", device_id, door_state)
        return self._ok(StarCapDoorStateResponse, {"deviceId": device_id, "doorState": door_state})

    def star_cap_get_fan_speed(self, device_id: int) -> StarCapFanSpeedResponse:
        """Read the fan speed."""
        logger.info("StarCap: reading fan speed device_id=%s", device_id)
        manager = self._star_cap()
        with manager.lock:
            fan_speed = manager.resolve(device_id).get_fan_speed(device_id)
        logger.info("StarCap: fan speed device_id=%s is %s", device_id, fan_speed)
        return self._ok(StarCapFanSpeedResponse, {"deviceId": device_id, "fanSpeed": fan_speed})

    def star_cap_get_fan_state(self, device_id: int) -> StarCapFanStateResponse:
        """Read whether the fan is running."""
        logger.info("StarCap: reading fan state device_id=%s", device_id)
        manager = self._star_cap()
        with manager.lock:
            fan_state = manager.resolve(device_id).get_fan_state(device_id)
        logger.info("StarCap: fan state device_id=%s is %s", device_id, fan_state)
        return self._ok(StarCapFanStateResponse, {"deviceId": device_id, "fanState": fan_state})

    def star_cap_get_hepa_filter_status(self, device_id: int) -> StarCapHepaFilterStatusResponse:
        """Read the HEPA filter status."""
        logger.info("StarCap: reading HEPA filter status device_id=%s", device_id)
        manager = self._star_cap()
        with manager.lock:
            status = manager.resolve(device_id).get_hepa_filter_status(device_id)
        logger.info("StarCap: HEPA filter status device_id=%s is %s", device_id, status)
        return self._ok(StarCapHepaFilterStatusResponse, {"deviceId": device_id, "hepaFilterStatus": status})

    def star_cap_get_humidity(self, device_id: int) -> StarCapHumidityResponse:
        """Read the enclosure humidity."""
        logger.info("StarCap: reading humidity device_id=%s", device_id)
        manager = self._star_cap()
        with manager.lock:
            humidity = manager.resolve(device_id).get_humidity(device_id)
        logger.info("StarCap: humidity device_id=%s is %s", device_id, humidity)
        return self._ok(StarCapHumidityResponse, {"deviceId": device_id, "humidity": humidity})

    def star_cap_get_last_error_message(self, device_id: int) -> StarCapLastErrorMessageResponse:
        """Read the vendor object's last error message."""
        logger.info("StarCap: reading last error message device_id=%s", device_id)
        manager = self._star_cap()
        with manager.lock:
            message = manager.resolve(device_id).get_last_error_message(device_id)
        logger.info("StarCap: last error message device_id=%s is %r", device_id, message)
        return self._ok(StarCapLastErrorMessageResponse, {"deviceId": device_id, "lastErrorMessage": message})

    def star_cap_get_light_state(self, device_id: int) -> StarCapLightStateResponse:
        """Read the enclosure light state."""
        logger.info("StarCap: reading light state device_id=%s", device_id)
        manager = self._star_cap()
        with manager.lock:
            light_state = manager.resolve(device_id).get_light_state(device_id)
        logger.info("StarCap: light state device_id=%s is %s", device_id, light_state)
        return self._ok(StarCapLightStateResponse, {"deviceId": device_id, "lightState": light_state})

    def star_cap_get_prefilter_status(self, device_id: int) -> StarCapPrefilterStatusResponse:
        """Read the pre-filter status."""
        logger.info("StarCap: reading prefilter status device_id=%s", device_id)
        manager = self._star_cap()
        with manager.lock:
            status = manager.resolve(device_id).get_prefilter_status(device_id)
        logger.info("StarCap: prefilter status device_id=%s is %s", device_id, status)
        return self._ok(StarCapPrefilterStatusResponse, {"deviceId": device_id, "prefilterStatus": status})

    def star_cap_get_temperature(self, device_id: int) -> StarCapTemperatureResponse:
        """Read the enclosure temperature (the vendor reports it as text)."""
        logger.info("StarCap: reading temperature device_id=%s", device_id)
        manager = self._star_cap()
        with manager.lock:
            temperature = manager.resolve(device_id).get_temperature(device_id)
        logger.info("StarCap: temperature device_id=%s is %s", device_id, temperature)
        return self._ok(StarCapTemperatureResponse, {"deviceId": device_id, "temperature": temperature})

    # -- settings -------------------------------------------------------------

    def star_cap_set_fan_speed(self, device_id: int, fan_speed: int) -> MessageResponse:
        """Set the fan speed; the vendor object rejects values it doesn't accept."""
        logger.info("StarCap: setting fan speed device_id=%s to %s", device_id, fan_speed)
        manager = self._star_cap()
        with manager.lock:
            manager.resolve(device_id).set_fan_speed(device_id, fan_speed)
        logger.info("StarCap: fan speed device_id=%s set to %s", device_id, fan_speed)
        return self._ok(MessageResponse, {"message": "fan speed set"})

    def star_cap_set_fan_state(self, device_id: int, fan_state: bool) -> MessageResponse:
        """Turn the fan on or off."""
        logger.info("StarCap: setting fan state device_id=%s to %s", device_id, fan_state)
        manager = self._star_cap()
        with manager.lock:
            manager.resolve(device_id).set_fan_state(device_id, fan_state)
        logger.info("StarCap: fan state device_id=%s set to %s", device_id, fan_state)
        return self._ok(MessageResponse, {"message": "fan state set"})

    def star_cap_set_light_state(self, device_id: int, light_state: bool) -> MessageResponse:
        """Turn the enclosure light on or off."""
        logger.info("StarCap: setting light state device_id=%s to %s", device_id, light_state)
        manager = self._star_cap()
        with manager.lock:
            manager.resolve(device_id).set_light_state(device_id, light_state)
        logger.info("StarCap: light state device_id=%s set to %s", device_id, light_state)
        return self._ok(MessageResponse, {"message": "light state set"})


class StarCapClient(StarCapDeviceCommands):
    """Standalone client for the Hamilton STAR Cap -- no ``StarClient``/
    ``VantageClient`` needed. Pure Python, no VENUS runtime (see
    :mod:`hamilton_venus.star_cap`)::

        with StarCapClient(simulate=True) as cap:
            device_id = cap.star_cap_connect(4).return_parameters.device_id
    """

    def __init__(
        self,
        *,
        simulate: bool = False,
        transport: _StarCapTransport | None = None,
    ) -> None:
        self._simulate = simulate
        self._star_cap_transport = transport

    def close(self) -> None:
        """Release the connection, if one was ever made. Safe to call even if
        :meth:`star_cap_connect` was never called (never lazily creates a manager)."""
        manager = getattr(self, "_star_cap_manager", None)
        if manager is not None:
            manager.terminate()

    def __enter__(self) -> StarCapClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


__all__ = ["StarCapClient", "StarCapDeviceCommands"]
