# DeckWatch Camera Integration

Guide to the **DeckWatch** integration in the Hamilton VENUS Python SDK — how the
driver is architected inside the SDK, how to configure per-instrument cameras, and how
to use live views, snapshots, manual recordings, bookmarks, clip exports, and automatic
error-clip capture from Python, MCP, and SDK Studio.

---

## Overview

DeckWatch is a VENUS plugin that connects an instrument PC to a network video recording
(NVR / VMS) server watching the deck. Unlike standalone hardware drivers such as the
[Heater Cooler](./heater_cooler.md), [Inheco ODTC](./odtc.md), [Tilt Module](./tilt_module.md),
or [Media Fill Module](./media_fill.md) (which speak serial/COM/HTTP directly to a device
with their own client class), and unlike the [Heater Shaker (HHS)](./heater_shaker.md)
(which executes HSL steps over the VENUS run-message channel), **DeckWatch commands live
directly on `StarClient` and `VantageClient` and talk to the VENUS WebAPI over REST**
(`/api/vector/v3/cameras/*`).

Because DeckWatch calls do not go through the HSL executor method:
- They work as soon as `StarClient` / `VantageClient` is started — **with or without an
  active instrument run** (`auto_connect=False` works for camera queries, live view,
  snapshots, and manual exports).
- Camera operations never block the run-message queue while pipetting or error recovery
  is in progress.

This guide covers:
- [SDK Architecture & Implementation](#sdk-architecture--implementation)
- [One-Time Setup & Camera Selection (`hamilton-deckwatch`)](#one-time-setup--camera-selection)
- [Recording Modes (`HxServices.cfg`)](#recording-modes-hxservicescfg)
- [Live View & Still Images](#live-view--still-images)
- [Recording, Bookmarks & Clip Export](#recording-bookmarks--clip-export)
- [Automatic Error Clips & Operator Review Window](#automatic-error-clips--operator-review-window)
- [SDK Studio & MCP Usage](#sdk-studio--mcp-usage)
- [Command & Model Reference](#command--model-reference)
- [Troubleshooting & Exceptions](#troubleshooting--exceptions)

---

## SDK Architecture & Implementation

DeckWatch support is split across public command/model layers and focused internal
helpers:

| Component | Path | Role |
|---|---|---|
| **Client command mixin** | `src/hamilton_venus/devices/deckwatch_commands.py` | `DeckWatchDeviceCommands` inherited by `StarClient` and `VantageClient`; implements all 16 `deckwatch_*` SDK methods, camera resolution, timestamp coercion, and file naming. |
| **Low-level REST client** | `src/hamilton_venus/venus_client.py` | Async `VenusClient` methods wrapping `/api/vector/v3/cameras/*` (`enabled`, `metadata`, `stream`, `image`, `start`, `stop`, `bookmark`, `export-stream`). |
| **Pydantic models** | `src/hamilton_venus/models/deckwatch.py`<br>`src/hamilton_venus/models/command_types.py` | `CameraInfo`, `CameraLiveStream`, `CameraStreamProtocol`, `DeckWatchSettings`, `DeckWatchRecordingMode`, `DeckWatchClip`, `CameraBookmarkRequest`, and typed `DeckWatch*Response` command envelopes. |
| **Setup CLI & web UI** | `src/hamilton_venus/deckwatch_setup.py` | `hamilton-deckwatch` console script (`--configure`, `--list`, `--select`, `--clear`) for saving which site cameras belong to this PC's instrument. |
| **`HxServices.cfg` reader** | `src/hamilton_venus/_internal/_deckwatch_settings.py` | Read-only parser for both text (`DataDef,HxServicesDeckWatch,...`) and binary (MFC `CArchive`) VENUS `.cfg` files; intentionally skips `RecordingSoftwarePassword`. |
| **Camera selection store** | `src/hamilton_venus/_internal/_deckwatch_selection.py` | Atomic read/write of `%ProgramData%\Hamilton\VENUS SDK\deckwatch_cameras.json` with ID-first, case-insensitive-name fallback matching. |
| **Live view & error UI** | `src/hamilton_venus/_internal/_deckwatch_live_view.py` | Local `127.0.0.1` `ThreadingHTTPServer` (`LiveViewServer`) + `DeckWatchWindow` serving live WebRTC/HLS iframes, proxied HTTPS JPEG snapshots, error banners, and HTTP `Range`-streamed MP4 clips in a chromeless Edge/Chrome `--app` window. |
| **SDK error-clip exporter** | `src/hamilton_venus/_internal/_deckwatch_error_clips.py` | `DeckWatchErrorClipExporter` wired into `_AsyncInstrumentClient` SignalR error events (`_on_instrument_error`, `on_operator_involved`, `_on_device_error_handled`, `stop()`). |
| **Run-clip discovery** | `src/hamilton_venus/_internal/_deckwatch_clips.py` | Matches `<method>_<32-hex-runGuid>_<timestamp>_<camera>.<mp4\|ave>` files in `RecordingSavePath` across regional timestamp formats. |
| **Studio & MCP catalogs** | `tools/sdk_studio_app/backend/command_defs/deckwatch.json`<br>`tools/mcp_server/hamilton_venus_mcp/catalog.py` | Places DeckWatch under **Instrument > DeckWatch** in SDK Studio and preserves `CameraSelection` `BeforeValidator` coercion in MCP tool schemas. |

### VENUS WebAPI Endpoints Used

`VenusClient` maps the VENUS camera endpoints as follows:

| `VenusClient` coroutine | HTTP endpoint | Notes |
|---|---|---|
| `get_deckwatch_enabled()` | `GET /api/vector/v3/cameras/enabled` | Returns `bool` indicating whether the DeckWatch plugin is active in VENUS. |
| `get_camera_metadata()` | `GET /api/vector/v3/cameras/metadata` | Unwraps `result.cameras` into `list[CameraInfo]` (`id`, `name`, `connection_state`). Returns **all** cameras on the recording software's site. |
| `get_camera_live_stream(camera_id)` | `GET /api/vector/v3/cameras/stream?cameraId=...` | Returns `CameraLiveStream` (`live_stream_url`, `protocol` as `CameraStreamProtocol`). |
| `get_camera_image_url(camera_id)` | `GET /api/vector/v3/cameras/image?cameraId=...` | Returns a temporary URL serving a current JPEG snapshot from the recording server. |
| `start_camera_recording(camera_ids)` | `POST /api/vector/v3/cameras/start` | Body is a JSON array of camera IDs. |
| `stop_camera_recording(camera_ids, path)` | `POST /api/vector/v3/cameras/stop` | Optional `pathToSaveRecording` query parameter; body is a JSON array of camera IDs. |
| `add_camera_bookmark(bookmark)` | `POST /api/vector/v3/cameras/bookmark` | Serializes `startTime` with explicit local timezone offset and `duration` in .NET `TimeSpan` `"c"` format (`[-][d.]hh:mm:ss[.fffffff]`). |
| `export_camera_stream(camera_id, start, end)` | `GET /api/vector/v3/cameras/export-stream` | Passes `CameraId`, `StartTimeStamp`, and `EndTimeStamp` (ISO-8601 with offset); returns raw MP4 `bytes`. |

---

## One-Time Setup & Camera Selection

### 1. Enable DeckWatch in VENUS

Configure the recording server connection, `RecordingSavePath`, and `RecordingMode` in the
**VENUS Configuration Editor**, and enable the DeckWatch plugin. Note that the VENUS WebAPI
reads `<Config>\HxServices.cfg` once at startup — **restart the VENUS WebAPI / service after
changing DeckWatch settings in the Configuration Editor**.

### 2. Choose Which Cameras Belong to This Instrument

`GET /api/vector/v3/cameras/metadata` returns **every camera registered on the recording
software's site**, which in a lab with multiple Hamilton instruments often includes cameras
watching other decks.

Run the `hamilton-deckwatch` CLI once per instrument PC to save that PC's camera selection
(no VENUS method is loaded):

```powershell
# Open a local browser page showing a live preview of each camera with checkboxes (default)
hamilton-deckwatch --configure

# List all cameras on the site and show which ones are selected ([x]) or missing ([!])
hamilton-deckwatch --list

# Select cameras directly from the terminal by display name or camera ID
hamilton-deckwatch --select "LHS" "RHS"

# Remove the saved selection so every camera on the site is used again
hamilton-deckwatch --clear
```

The selection is written atomically to:

```text
C:\ProgramData\Hamilton\VENUS SDK\deckwatch_cameras.json
```

(Override this path with the `HAMILTON_VENUS_DECKWATCH_CAMERAS` environment variable.)

### Camera Resolution Precedence (`cameras=None`)

Whenever a DeckWatch command omits `cameras` (or `camera`), the SDK resolves the target
cameras in three tiers:

1. **Session selection (`"session"`)** — set in code for the current client instance via
   `client.deckwatch_select_cameras(["LHS", "RHS"])`.
2. **Machine selection (`"machine"`)** — loaded from `deckwatch_cameras.json` (saved by
   `hamilton-deckwatch` or `deckwatch_select_cameras(..., save=True)`).
3. **All cameras (`"all"`)** — every camera reported by DeckWatch if no selection exists
   (or if none of the selected cameras is currently reported by the server).

Saved camera entries record both `id` and `name`. When matching against live metadata, the
SDK checks `id` first and falls back to case-insensitive `name`, so a camera removed and
re-added on the recording server under the same name continues to match.

### Addressing Cameras in Code

Any parameter typed as `CameraSelection` (`cameras` or `camera`) accepts:
- `None` — use the active selection above
- A single camera **display name** (case-insensitive, e.g. `"LHS"`) or **camera ID**
- A `list` of display names or IDs (e.g. `["LHS", "RHS"]`)
- `CameraInfo` instances or raw camera `dict` objects (e.g. passing kept outputs from
  `deckwatch_get_cameras` or `deckwatch_get_camera_selection` in SDK Studio / MCP)

```python
from hamilton_venus import StarClient

with StarClient(auto_connect=False) as star:
    # Inspect all site cameras and which ones are currently active
    all_cams = star.deckwatch_get_cameras().return_parameters
    for cam in all_cams.cameras:
        active = cam.id in all_cams.selected_camera_ids
        print(f"{cam.name} ({cam.id}): {cam.connection_state} | active={active}")

    # Override the selection for this Python session only (pass save=True to persist)
    sel = star.deckwatch_select_cameras(["LHS", "RHS"]).return_parameters
    print(f"Using {len(sel.cameras)} camera(s) from source={sel.source!r}")
```

---

## Recording Modes (`HxServices.cfg`)

On first use, the SDK locates VENUS's `Config` directory via `GET /api/vector/v3/system/paths`
(falling back to `C:\Program Files (x86)\Hamilton\Config\HxServices.cfg`) and parses the
`HxServicesDeckWatch` entry (supporting both text and binary `.cfg` files).

`DeckWatchSettings.recording_mode` (`DeckWatchRecordingMode`) controls how VENUS and the SDK
divide recording responsibilities:

| Mode | Value | VENUS Behavior | SDK Behavior |
|---|---:|---|---|
| `ON_ERROR` | `0` | VENUS records continuously and exports clips when its legacy error dialog opens. | `deckwatch_start_recording()` stops VENUS's managed recording on those cameras first so manual recording can start. Automatic SDK error-clip export defaults to **off** (to avoid duplicate clips). |
| `ENTIRE_RUN` | `1` | VENUS records every camera for the full method run into `RecordingSavePath`. | Same as `ON_ERROR`: `deckwatch_start_recording()` stops VENUS's managed recording on the target cameras first; SDK error-clip export defaults to **off**. |
| `NONE` | `2` | VENUS does not start, stop, or export recordings on its own. | Manual `deckwatch_start_recording` / `stop_recording` have full control, **and** `StarClient` / `VantageClient` automatically exports error clips around every instrument error (`deckwatch_error_clips=None`). |

> **Recommended mode for Python SDK workflows:** Set `RecordingMode` to **`None` (`2`)** in
> the VENUS Configuration Editor while keeping the recording server itself recording
> continuously. See [Automatic Error Clips](#automatic-error-clips--operator-review-window)
> for why SDK-managed error clips are more accurate than VENUS `ON_ERROR` mode.

You can inspect the parsed configuration at any time:

```python
from hamilton_venus import StarClient

with StarClient(auto_connect=False) as star:
    enabled = star.deckwatch_is_enabled().return_parameters.enabled
    cfg = star.deckwatch_get_settings().return_parameters
    print("Plugin enabled:", enabled)
    print("Config path:", cfg.config_path)
    if cfg.settings:
        print("Recording mode:", cfg.settings.recording_mode.name)
        print("Save path:", cfg.settings.recording_save_path)
```

---

## Live View & Still Images

### Open and Close the Live View Window

`deckwatch_open_live_view()` starts a lightweight local HTTP server bound to
`127.0.0.1:<random_port>/<secret_token>/` and launches a chromeless app window in Microsoft
Edge or Google Chrome (`--app=...`, falling back to a tab in the system default browser):

- Cameras with browser-playable streams (**WebRTC** or **HLS**) are embedded directly as live
  video players.
- Cameras using other protocols (**RTSP**, **SRT**, **RTMP**, or `NONE`) automatically fall
  back to live-refreshing JPEG snapshots proxied through the local Python server every
  `refresh_seconds` (solving self-signed HTTPS certificate issues on the NVR server).
- Multi-camera feeds automatically arrange into an aspect-ratio-aware responsive grid.

```python
import time
from hamilton_venus import StarClient

with StarClient() as star:
    star.instrument_init()

    # Opens Edge/Chrome in bare app-window mode showing all selected cameras
    view = star.deckwatch_open_live_view(refresh_seconds=1.0).return_parameters
    print(f"Live view running at {view.url} for {view.cameras}")

    # ... run deck operations while watching live ...
    time.sleep(10)

    # Stop the local live-view server when finished
    star.deckwatch_close_live_view()
```

You can also pass explicit camera names (`cameras=["LHS"]`), custom stream/page URLs
(`urls=["https://..."]`), or `app_window=False` to open a normal browser tab.

### Save Camera Snapshots (JPEG)

`deckwatch_save_camera_images()` fetches and writes a current JPEG snapshot for one camera or
every selected camera:

- Leave `camera=None` to capture every selected camera.
- Leave `output_path=None` to write into DeckWatch's configured `RecordingSavePath` as
  `<camera>_<yyyy-mm-dd-hh-mm-ss>.jpg`.
- If `output_path` is provided and multiple cameras are saved, each camera's name is appended
  to the stem automatically (e.g. `C:\Captures\deck_check_LHS.jpg`,
  `C:\Captures\deck_check_RHS.jpg`).

```python
from hamilton_venus import StarClient

with StarClient(auto_connect=False) as star:
    # Save JPEGs for all selected cameras into RecordingSavePath
    saved = star.deckwatch_save_camera_images().return_parameters
    for img in saved.images:
        print(f"Saved {img.camera_name}: {img.path} ({img.size_bytes} bytes)")

    # Save a single named camera to a specific file path
    one = star.deckwatch_save_camera_images(
        output_path=r"C:\Runs\audit\post_load.jpg",
        camera="LHS",
    ).return_parameters
    print(f"Wrote {one.path}")
```

---

## Recording, Bookmarks & Clip Export

### Start and Stop Camera Recordings

When manually bracketing a protocol or critical step with `deckwatch_start_recording()` and
`deckwatch_stop_recording()`:

```python
from hamilton_venus import StarClient

with StarClient() as star:
    star.instrument_init()

    started = star.deckwatch_start_recording().return_parameters
    print(f"Recording started at {started.timestamp}")

    # Bookmark an event during the run
    star.deckwatch_add_bookmark(
        name="Sample Aspiration",
        description="96-head aspiration from SourcePlate_1",
        duration_seconds=5.0,
    )

    # ... perform pipetting steps ...

    # save_path=None uses RecordingSavePath; a directory saves there with generated names;
    # a bare filename saves in RecordingSavePath suffixed with each camera's name.
    stopped = star.deckwatch_stop_recording(save_path="Plate1_Transfer").return_parameters
    print(f"Recording stopped at {stopped.timestamp}")
```

### Export MP4 Clips Around Any Time Window

When the recording server records continuously, `deckwatch_export_clip()` extracts MP4 clips
over `GET /api/vector/v3/cameras/export-stream` without interrupting ongoing recording.

You can define the clip window in **four ways** (timestamps accept timezone-aware or local
naive `datetime` objects as well as ISO-8601 strings):

1. **Most recent *N* seconds** (`duration_seconds` alone): exports `[now - duration, now]`.
2. **From a captured start timestamp to now** (`start_time` alone): pair with
   `deckwatch_get_timestamp()` before a step and export immediately after it finishes.
3. **Fixed duration forward from a start time** (`start_time` + `duration_seconds`).
4. **Explicit start and end times** (`start_time` + `end_time`).

```python
from hamilton_venus import StarClient

with StarClient() as star:
    star.instrument_init()

    # Pattern A: Capture a timestamp before a critical step, then export from that mark to now
    mark = star.deckwatch_get_timestamp().return_parameters.timestamp

    # ... critical transport or pipetting step ...

    exported = star.deckwatch_export_clip(
        start_time=mark,
        output_path=r"C:\Runs\clips\gripper_transport.mp4",
    ).return_parameters
    for clip in exported.clips:
        print(f"Exported {clip.camera_name} -> {clip.path} ({clip.size_bytes} bytes)")

    # Pattern B: Export the last 30 seconds across all selected cameras into RecordingSavePath
    recent = star.deckwatch_export_clip(duration_seconds=30.0).return_parameters
    print(f"Exported {len(recent.clips)} recent clip(s)")
```

---

## Automatic Error Clips & Operator Review Window

### Why the SDK Manages Error Clips in `RecordingMode.NONE`

VENUS's built-in `ON_ERROR` mode (`RecordingMode = 0`) has two limitations for SDK scripts:
1. It only triggers when VENUS displays its **legacy error dialog** — errors recovered
   automatically by an SDK `ErrorProfile` or handled via an `on_operator_error_escalation`
   Python callback never get clips.
2. It anchors the capture window to when the dialog opens rather than when the hardware error
   actually occurred.

When `RecordingMode` is `NONE` (`2`) and DeckWatch is enabled, `_AsyncInstrumentClient`
activates `DeckWatchErrorClipExporter` automatically:

1. **On SignalR `InstrumentError` (`_on_instrument_error`)**: Records the exact error time
   (ignoring main error code `"00"` and deduplicating by error UUID), waits in the background
   for `DurationAfterErrorToCapture` + a 2-second margin so the NVR has all frames, and exports
   `[error_time - DurationPriorToErrorToCapture, error_time + DurationAfterErrorToCapture]`
   for every selected camera.
2. **Consistent VENUS File Naming**: Writes MP4 files to `RecordingSavePath` as:
   ```text
   <methodName>_<runGuid>_<yyyy-mm-dd-hh-mm-ss>_<camera>.mp4
   ```
   Unlike VENUS-generated clips (which stamp the export time), SDK-generated clips stamp the
   **exact error time**, and `deckwatch_get_run_clips()` lists them seamlessly alongside any
   VENUS clips.
3. **Live Operator Error Banner & Playback (`DeckWatchWindow`)**: As soon as an error is
   escalated to a human (`on_operator_error_escalation` callback or the VENUS error dialog),
   the DeckWatch browser window opens automatically (or reuses an open live-view window):
   - While clips are still being exported, a red banner displays the error code, timestamp,
     description, and a spinner (*"Exporting error clips and fetching them for review..."*)
     above the live feeds.
   - As soon as export finishes, the window switches in-place to looping, scrubbable HTML5
     `<video>` players for each camera's error clip.
   - Once a recovery option is chosen (`_on_device_error_handled`), the error banner is cleared
     automatically — returning to live feeds if `deckwatch_open_live_view()` was open, or
     auto-closing the temporary error window after 5 seconds.
4. **Graceful Shutdown Drain**: When leaving the `with StarClient(...)` block (`stop()`), the
   client waits for any in-flight background error-clip exports to finish writing before
   closing the HTTP session, and preserves the exported clip list so
   `deckwatch_get_error_clips()` still works after `stop()`.

### Configuring Automatic Error Clips on `StarClient` / `VantageClient`

Both `StarClient` and `VantageClient` expose two constructor arguments to customize this
behavior:

| Constructor Parameter | `None` (default) | `True` | `False` |
|---|---|---|---|
| `deckwatch_error_clips` | Enabled automatically when `RecordingMode == NONE` (`2`) and DeckWatch is enabled in VENUS. | Forced **on** whenever `HxServices.cfg` has a `RecordingSavePath` (even if VENUS is also exporting clips in mode `0`/`1`). | Disabled — no background error clips are exported by the SDK. |
| `deckwatch_clip_viewer` | Opens/updates the browser window **only when an operator is involved** (callback or VENUS dialog). | Opens/updates the browser window for **every** error, even errors silently retried by `ErrorProfile`. | Never opens or shows errors in the browser window (clips are still saved to disk). |

### Listing Exported Error Clips and Run Clips

```python
from hamilton_venus import StarClient

with StarClient(
    deckwatch_error_clips=None,   # auto when RecordingMode == NONE
    deckwatch_clip_viewer=None,   # show browser clip review when operator is involved
) as star:
    star.instrument_init()
    # ... run protocol ...

    # List all clips for the active VENUS run GUID in RecordingSavePath
    run_clips = star.deckwatch_get_run_clips().return_parameters
    print(f"Run {run_clips.run_guid} clips in {run_clips.save_dir}: {len(run_clips.clips)}")

# Even after the 'with' block exits (or after an abort), SDK-exported error clips remain queryable:
error_clips = star.deckwatch_get_error_clips().return_parameters
for clip in error_clips.clips:
    print(f"[{clip.camera}] {clip.recorded_at} -> {clip.path} ({clip.size_bytes} bytes)")
```

---

## SDK Studio & MCP Usage

### SDK Studio (`Instrument > DeckWatch`)

In **Hamilton SDK Studio**, DeckWatch commands appear under the **Instrument > DeckWatch**
palette group (defined in `tools/sdk_studio_app/backend/command_defs/deckwatch.json`).
Thirteen workflow-facing commands are visible in the palette (`deckwatch_is_enabled`,
`deckwatch_get_settings`, and `deckwatch_get_live_streams` are hidden as low-level plumbing):

- **Open Live View** / **Close Live View**
- **Save Camera Images**
- **Capture Timestamp** (`deckwatch_get_timestamp`)
- **Start Recording** / **Stop Recording**
- **Add Bookmark**
- **Export Clip**
- **Get All Cameras** / **Get Active Cameras** / **Set Active Cameras**
- **Get Run Clips** / **Get Error Clips**

**Chaining timestamps and cameras in visual flows:**
1. Add **Capture Timestamp** before a critical block of steps and keep
   `returnParameters.timestamp` into a flow variable (e.g. `stepStart`).
2. After the block, add **Export Clip** (or **Add Bookmark**) and pass `{{stepStart}}` into
   `start_time` — the SDK automatically parses ISO-8601 strings produced by JSON serialization.
3. Similarly, camera parameters accept kept camera lists/objects (e.g. `{{activeCameras}}`)
   without requiring manual extraction of ID strings.

### Apps: Script Manager and SDK Studio

Both apps show their DeckWatch controls only when DeckWatch is **enabled in VENUS and reports at
least one camera** (`deckwatch_status()` in `hamilton_venus.deckwatch_setup`, also
`hamilton-deckwatch --status`). The probe talks only to the VENUS WebAPI and starts no instrument
session, so it never interrupts a running method.

- **Script Manager** has a **Live view** button that opens a window with a refreshing still of each
  selected camera (0.1 s to 5 s). It shows no camera setup or clips, starts no session, and works with
  the local VENUS only.
- **SDK Studio** has a **DeckWatch** button with a modal: **Live** (refreshing stills of the active
  cameras), **Cameras** (choose the active cameras, optionally save the choice on the instrument PC)
  and **Clips** (this run's and error clips, export a clip).

**Remote spokes.** When Studio is connected to a spoke on another computer, every DeckWatch call
(and the 3D deck viewer and the VENUS run-state check) goes to the spoke's host, never to the PC
running Studio. Camera pictures are fetched on the instrument's PC by the spoke's `deckwatch_status`
and `deckwatch_snapshot` MCP tools (no session needed, behind the spoke's bearer token) and relayed
by Studio's backend, so the recorder only has to be reachable from the instrument PC. Clip files and
saved camera selections stay on the instrument's PC. The live-view *window* command
(`deckwatch_open_live_view`) opens on the instrument's PC, so Studio does not use it for a remote spoke.

### MCP Server (`hamilton_venus_mcp`)

All 16 `deckwatch_*` commands are exposed in the MCP server command catalog
(`tools/mcp_server/hamilton_venus_mcp/catalog.py`) with `include_extras=True` type-hint
introspection, so AI agents and orchestrator clients get full JSON schema validation and
automatic coercion of camera names, IDs, and camera metadata objects.

---

## Command & Model Reference

### `StarClient` / `VantageClient` Methods

All methods return a `CommandResponse` envelope whose `.return_parameters` holds the typed
Pydantic model listed below:

| Method | Key Parameters | `.return_parameters` Fields |
|---|---|---|
| `deckwatch_is_enabled()` | — | `enabled: bool` |
| `deckwatch_get_settings(refresh=False)` | `refresh: bool` | `config_path: str`, `settings: DeckWatchSettings \| None` |
| `deckwatch_get_cameras()` | — | `cameras: list[CameraInfo]`, `selected_camera_ids: list[str]` |
| `deckwatch_get_camera_selection()` | — | `source: "session" \| "machine" \| "all"`, `path: str`, `cameras: list[CameraInfo]`, `missing: list[DeckWatchCameraRef]` |
| `deckwatch_select_cameras(cameras, save=False)` | `cameras: CameraSelection`, `save: bool` | Same as `deckwatch_get_camera_selection()` |
| `deckwatch_get_live_streams(cameras=None)` | `cameras: CameraSelection` | `streams: list[DeckWatchLiveStream]` (`camera_id`, `name`, `live_stream_url`, `protocol`) |
| `deckwatch_open_live_view(cameras=None, urls=None, refresh_seconds=1.0, app_window=True)` | `cameras`, `urls`, `refresh_seconds`, `app_window` | `open: bool`, `url: str \| None`, `cameras: list[str]`, `window_opened: bool` |
| `deckwatch_close_live_view()` | — | `open: bool` (`False`) |
| `deckwatch_save_camera_images(output_path=None, camera=None)` | `output_path: str \| None`, `camera: CameraSelection` | `images: list[DeckWatchSavedImage]` (plus first image's `camera_id`, `camera_name`, `path`, `size_bytes` at top level) |
| `deckwatch_get_timestamp()` | — | `timestamp: datetime` (timezone-aware local time) |
| `deckwatch_start_recording(cameras=None)` | `cameras: CameraSelection` | `camera_ids: list[str]`, `stopped_managed_recording: bool`, `timestamp: datetime` |
| `deckwatch_stop_recording(cameras=None, save_path=None)` | `cameras: CameraSelection`, `save_path: str \| None` | `camera_ids: list[str]`, `save_path: str \| None`, `timestamp: datetime` |
| `deckwatch_add_bookmark(name, cameras=None, description="", start_time=None, duration_seconds=0.0)` | `name: str`, `cameras`, `description`, `start_time`, `duration_seconds` | `name: str`, `camera_ids: list[str]`, `start_time: datetime`, `duration_seconds: float` |
| `deckwatch_export_clip(output_path=None, camera=None, start_time=None, end_time=None, duration_seconds=None)` | `output_path`, `camera`, `start_time`, `end_time`, `duration_seconds` | `clips: list[DeckWatchExportedClip]` (plus first clip's `camera_id`, `camera_name`, `path`, `size_bytes`, `start_time`, `end_time` at top level) |
| `deckwatch_get_run_clips(run_guid=None, save_dir=None, all_cameras=False)` | `run_guid`, `save_dir`, `all_cameras` | `run_guid: str`, `save_dir: str`, `clips: list[DeckWatchClip]` |
| `deckwatch_get_error_clips()` | — | `run_guid: str`, `save_dir: str`, `clips: list[DeckWatchClip]` |

---

## Troubleshooting & Exceptions

| Symptom / Exception | Cause & Fix |
|---|---|
| **`DeckWatchNotConfiguredError`** *(subclass of `VenusError`)* | Raised when VENUS cannot serve DeckWatch cameras — the message diagnoses the exact cause:<br>• *"the DeckWatch plugin is not enabled in VENUS"* → Enable DeckWatch in VENUS.<br>• *"there are no DeckWatch settings in `...\HxServices.cfg`"* → Configure DeckWatch in the VENUS Configuration Editor and restart VENUS.<br>• *"DeckWatch reports no cameras on this system"* → Add the instrument's cameras in DeckWatch and verify the recording server connection. |
| **`ValueError: Unknown DeckWatch camera '...'`** | The camera name or ID does not match any camera returned by `deckwatch_get_cameras()`. Run `hamilton-deckwatch --list` to check exact display names. |
| **`ValueError: No DeckWatch recording folder (RecordingSavePath) is configured; provide output_path`** (or **`VenusCommandUnsupportedError`** on `deckwatch_get_run_clips`) | `output_path` / `save_dir` was omitted when `HxServices.cfg` could not be read (for example when connecting to a remote VENUS PC) or `RecordingSavePath` is blank. Either set `RecordingSavePath` in the VENUS Configuration Editor or pass an explicit `output_path` / `save_dir`. |
| **Settings changed in Configuration Editor don't take effect** | Both the VENUS WebAPI and `StarClient` cache `HxServices.cfg`. Restart VENUS so the WebAPI reloads `HxServices.cfg`, and pass `refresh=True` to `deckwatch_get_settings(refresh=True)` (or recreate the client). |
| **Cameras from other instruments appear in exports or live view** | No camera selection has been saved on this PC yet (`source == "all"`). Run `hamilton-deckwatch --configure` (or `hamilton-deckwatch --select <names>`) once on the instrument PC. |
