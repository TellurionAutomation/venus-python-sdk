"""DeckWatch camera models for the Hamilton VENUS Python SDK.

DeckWatch is a VENUS plugin; its cameras are exposed by the VENUS WebAPI under
``/api/vector/v3/cameras``. Most models here mirror that REST contract;
:class:`DeckWatchSettings` mirrors the plugin's entry in VENUS's ``HxServices.cfg``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import IntEnum

from pydantic import BaseModel, ConfigDict, Field, field_serializer


class CameraStreamProtocol(IntEnum):
    """Streaming protocol of a DeckWatch live stream (``AVStreamingProtocols``)."""

    NONE = 0
    WEBRTC = 1
    SRT = 2
    RTSP = 3
    RTMP = 4
    HLS = 5


class DeckWatchRecordingMode(IntEnum):
    """DeckWatch ``RecordingMode`` from the VENUS configuration (``HxServices.cfg``)."""

    ON_ERROR = 0
    """VENUS records continuously and keeps clips around errors that need handling."""
    ENTIRE_RUN = 1
    """VENUS records every camera for the whole run."""
    NONE = 2
    """VENUS does not record; recordings are started and stopped by the client."""


class DeckWatchSettings(BaseModel):
    """The ``HxServicesDeckWatch`` entry of ``HxServices.cfg``.

    Set in the VENUS Configuration Editor; the VENUS WebAPI reads it at startup.
    The recording-software password is never loaded.
    """

    model_config = ConfigDict(populate_by_name=True, frozen=True)

    duration_after_error_s: float = Field(10.0, alias="durationAfterErrorS")
    duration_prior_to_error_s: float = Field(10.0, alias="durationPriorToErrorS")
    live_stream_proxy_address: str = Field("", alias="liveStreamProxyAddress")
    live_stream_proxy_api_port: int | None = Field(None, alias="liveStreamProxyApiPort")
    manage_live_stream_proxy: bool = Field(False, alias="manageLiveStreamProxy")
    proxy_live_stream: bool = Field(False, alias="proxyLiveStream")
    recording_mode: DeckWatchRecordingMode = Field(DeckWatchRecordingMode.NONE, alias="recordingMode")
    recording_save_path: str = Field("", alias="recordingSavePath")
    recording_software_address: str = Field("", alias="recordingSoftwareAddress")
    recording_software_user_name: str = Field("", alias="recordingSoftwareUserName")
    video_format: int = Field(0, alias="videoFormat")
    video_quality: int = Field(0, alias="videoQuality")

    @property
    def venus_manages_recording(self) -> bool:
        """``True`` when VENUS starts, stops and exports recordings itself."""
        return self.recording_mode is not DeckWatchRecordingMode.NONE

    @property
    def clip_extension(self) -> str:
        """File extension of the clips DeckWatch writes (``VideoFormat`` 0 is ``.ave``, otherwise ``.mp4``)."""
        return ".ave" if self.video_format == 0 else ".mp4"


class DeckWatchClip(BaseModel):
    """A clip file DeckWatch wrote to its recording folder.

    VENUS-managed recordings are named
    ``<method>_<run GUID>_<timestamp>_<camera>.<mp4|ave>``. ``recorded_at`` is
    that timestamp -- when VENUS exported the clip, shortly after the error;
    for clips the SDK exported itself (``RecordingMode`` none), the time of
    the error -- read best-effort (its format follows the PC's regional settings; ``None``
    when unreadable).
    """

    model_config = ConfigDict(populate_by_name=True, frozen=True)

    path: str
    method_name: str = Field("", alias="methodName")
    run_guid: str = Field("", alias="runGuid")
    recorded_at: datetime | None = Field(None, alias="recordedAt")
    camera: str = ""
    size_bytes: int = Field(0, alias="sizeBytes")


class CameraInfo(BaseModel):
    """One camera from ``GET /api/vector/v3/cameras/metadata``."""

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    id: str = ""
    name: str = ""
    connection_state: str = Field("", alias="connectionState")


class DeckWatchCameraRef(BaseModel):
    """A camera remembered in a selection: matched by id, or by name if the id changed."""

    model_config = ConfigDict(populate_by_name=True, frozen=True)

    id: str = ""
    name: str = ""


class DeckWatchCameraSelection(BaseModel):
    """The cameras that belong to this instrument.

    The recording-software site can hold cameras of other instruments too, and
    ``GET cameras/metadata`` returns all of them; this narrows them down. Saved
    per machine by ``hamilton-deckwatch --configure``.
    """

    model_config = ConfigDict(populate_by_name=True)

    version: int = 1
    cameras: list[DeckWatchCameraRef] = Field(default_factory=list)
    updated_at: datetime | None = Field(None, alias="updatedAt")


class CameraLiveStream(BaseModel):
    """Response of ``GET /api/vector/v3/cameras/stream``."""

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    live_stream_url: str | None = Field(None, alias="liveStreamUrl")
    protocol: CameraStreamProtocol = CameraStreamProtocol.NONE


def _format_dotnet_timespan(value: timedelta) -> str:
    # System.Text.Json reads TimeSpan in the .NET "c" format: [-][d.]hh:mm:ss[.fffffff]
    sign = "-" if value < timedelta(0) else ""
    total_us = abs(value) // timedelta(microseconds=1)
    days, rem_us = divmod(total_us, 86_400_000_000)
    hours, rem_us = divmod(rem_us, 3_600_000_000)
    minutes, rem_us = divmod(rem_us, 60_000_000)
    seconds, micros = divmod(rem_us, 1_000_000)
    text = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    if days:
        text = f"{days}.{text}"
    if micros:
        text = f"{text}.{micros * 10:07d}"
    return sign + text


class CameraBookmarkRequest(BaseModel):
    """Request body of ``POST /api/vector/v3/cameras/bookmark``."""

    model_config = ConfigDict(populate_by_name=True)

    name: str
    description: str = ""
    camera_ids: list[str] = Field(default_factory=list, alias="cameraIds")
    start_time: datetime = Field(..., alias="startTime")
    duration: timedelta = timedelta(0)

    @field_serializer("start_time")
    def _serialize_start_time(self, value: datetime) -> str:
        # Naive datetimes are local time; send an explicit offset so VENUS cannot misread them.
        return value.astimezone().isoformat()

    @field_serializer("duration")
    def _serialize_duration(self, value: timedelta) -> str:
        return _format_dotnet_timespan(value)


__all__ = [
    "CameraBookmarkRequest",
    "CameraInfo",
    "CameraLiveStream",
    "CameraStreamProtocol",
    "DeckWatchCameraRef",
    "DeckWatchCameraSelection",
    "DeckWatchClip",
    "DeckWatchRecordingMode",
    "DeckWatchSettings",
]
