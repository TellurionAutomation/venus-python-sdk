# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `return_parameters.cancel_selected` on `tip_pool_show_tip_counter` / `tip_pool_show_tip_counters`: `True` when the operator closed the tip counter dialog with Cancel (the command still succeeds). Example `example_scripts/{star,vantage}/tip_counter_cancel_check.py`.
- 1 mL, 5 mL and MagPip aspirates return `definitions`, the full definition of each liquid class used (`return_parameters.definition_for(channel)`); `aspirate_mph96` / `aspirate_mph384` return a `HeadAspirationResponse` with `definition`. Needs the updated channel and MPH controllers in `sdk_method_structure`.
- Script Manager and Log Viewer: every sample tracking transfer opens a detail popup (aspirate and dispense side by side: labware and wells, detected liquid level, liquid class parameters, correction curve, errors and recovery, TADM curves, dispense rounds). New `sample_step` run log message (`hamilton_workflow_framework.run_log.transfer_steps`); `transfer-detail-modal.js` replaces `tadm-transfer-modal.js`.
- Remote VENUS: `StarClient(base_url=...)` / `VantageClient(base_url=...)` drive a VENUS on another PC (full URL, host or `host:port`; `resolve_base_url()` / `with_base_url()` in `hamilton_venus.config`). With `deck_name=`, the layout of that name saved on this PC is copied to the remote VENUS before it is loaded. Examples `example_scripts/star/remote_venus.py`, `example_scripts/vantage/remote_venus.py`.
- Saved layouts as JSON: `deck_get_saved_layout(name)`, `deck_set_saved_layout(name, layout, overwrite=)` and `deck_get_current_layout()`.
- Deck positions: `deck_import` keeps the carrier sites a `.lay` puts labware on as named positions; `get_deck_position(name)`, `get_deck_positions()`, `set_deck_position_name()`, `refresh_deck_positions()`, `DeckPosition`, `DeckPositionError` and `hamilton_venus.layout_positions`. Example `example_scripts/star/deck_positions.py`.
- Liquid classes: `delete_liquid_class(name)`, `get_liquid_class_definitions(...)` and `import_liquid_class_definitions(definitions)`.
- `tip_pool_start_logging()` / `tip_pool_stop_logging()`: switch the VENUS tip counter library's logging on and off (`tipPool.startLogging` / `tipPool.stopLogging`).
- MPH384 (384-channel head) commands: `tip_pick_up_mph384`, `tip_eject_mph384`, `aspirate_mph384`, `dispense_mph384` and the rest of the `mph384.*` set, rejected with `VenusCommandUnsupportedError` when no arm reports an MPH384 head; guide `docs/examples/mph384.md`.
- `VenusMaintenanceClient` (`hamilton_venus.venus_maintenance`): status of VENUS's daily and weekly maintenance and running them, without a session; example `example_scripts/venus_maintenance_daily_weekly.py`.
- `instrument_get_tadm_mode` / `instrument_set_tadm_mode` with `TadmChannelType`, `TadmRecordMode` and `TadmUploadMode`.
- DeckWatch: camera clips and a live view of the deck during runs (`hamilton_venus.devices.deckwatch_commands`, `hamilton-deckwatch` setup CLI); guide `docs/examples/deckwatch.md`.
- `docs/guides/sdk-architecture-guide.md`.
- Hamilton STAR Cap (STAR_CAP) enclosure: `StarCapClient` (`hamilton_venus.devices.star_cap_commands`), a pure-Python driver for the vendor `HSLCap.HSLCapCOM` object through the 32-bit COM bridge with a simulation fallback, typed `StarCap*Response` models, `StarCapError` and the `hamilton-star-cap` CLI (`--diagnose`, `--selftest`). Registered as a standalone device, so the MCP server and the orchestrator commands include its `star_cap_*` commands and SDK Studio has a STAR Cap card group. Guide `docs/examples/star_cap.md`, example `example_scripts/devices/star_cap_example.py`. STAR only.
- Hamilton Dialog Designer (`tools/Hamilton Dialog Designer/`): a desktop tool for designing operator dialogs (inputs, dropdowns, file pickers, checklists, collapsible sections, rules, themes), exporting them as Python modules and showing them from a script with one call. Runtime `hamilton_venus.dialogs` with two example dialogs, and examples `example_scripts/star/operator_dialog_*.py`. The installer sets it up with the SDK; a missing Dialog Designer folder or exe is logged and never stops an install.
- Initial project structure
- `setup-venus-sdk --install-py32` (and `--py32-from` for offline installs) downloads a pinned, hash-verified 32-bit Python 3.12 + pywin32 runtime for the 32-bit COM drivers; `uninstall-venus-sdk` removes it unless `--keep-py32`.
- `VenusClient` — low-level HTTP client for communication with Hamilton VENUS.
- `StarClient` — synchronous high-level client for controlling a Hamilton STAR.
- Lifecycle: `StarClient.start()` starts SignalR, loads and starts the configured method, waits for readiness, and auto-initializes the instrument by default when a method is configured. `StarClient.stop()` terminates the running method, waits for `ExecutorEvent.TERMINATED`, unloads the method, and tears down connections.
- TOML-based configuration via `SdkConfig` with nested `MethodConfig`, `NetworkConfig`, and `TimeoutConfig`.
- `send_command()` method for posting commands to the queue and receiving responses via SignalR events.
- Command implementations - add currently supported star commands.
- Add Venus Authentication - sends authentication if enabled and configured.
- Add Error Handling profiles - default profiles for common error scenarios, with support for custom profiles and operator escalation.
- Add Copy Plate compound command and infrastructure for future complex commands.
- Add Add Reagent compound command.
- Add Hit Picking compound command.
- Add Pool Samples compound command.
- Add Replicate Samples compound command.
- Add Serial Dilution compound commands.
- Add ODTC protocol models, a fluent PCR protocol builder, and XML rendering.
- Add standalone Hamilton Heater Cooler and Inheco ODTC simulated device clients.
- Add WXS balance commands to `VantageClient`.
- Add taught-location persistence for operator-calibrated labware positions and carrier/site offsets.
- Add simulated firmware-error injection for STAR and Vantage sessions.
- Channel limits (1mL/5mL/MagPip channel counts and numbers, CO-RE/QCG `front_channel`) are now read from the instrument configuration at connect time instead of hardcoded to 8, so instruments with more channels (up to 16) are no longer rejected. Falls back to a 16-channel ceiling if the configuration cannot be read. Commands needing an MPH96 head, autoload, or iSWAP/IPG gripper, or (on STAR) a QCG/CO-RE gripper matching the installed channel type, are now rejected client-side with a new `VenusCommandUnsupportedError` if the instrument configuration reports the hardware is not present.
- `tilt_labware` — tilt a plate on a tilt module or angled carrier; the SDK computes per-well X/Z offsets (`tilt_geometry`), with `TiltPivotPoint` / `TiltWellPosition` (e.g. aspirate from the deepest point). Transport commands refuse tilted labware (`LabwareTiltedError`) until it is tilted back to 0.
- `split_wells` / `remove_split_wells` / `get_split_wells` — several channels pipette side by side in one large well (24-well: 2 × 1 mL, 6-well: 4 × 1 mL, 50 mL tube: 3). The SDK sizes the slots from the well's chord (tilt- and offset-aware, `SplitWellFit.POSITION` / `MAX_CHANNELS` / a channel count), places a temporary rack, and routes aspirate / dispense / liquid-level detection for adjacent channels to the slots automatically. New `labware.addSplitWellSite` VENUS action; `SplitWellCapacityError` when more channels target a well than it has slots.
- `TiltModuleClient` — standalone driver for the Hamilton MFX Tilt Module (RS-232, no VENUS runtime needed) plus `hamilton-tilt-module` CLI; registered as a standalone device. New `TiltModuleError`.
- Examples: `tilt_labware_example.py`, `tilt_module_demo.py`, `tilt_module_hardware_test.py`, `tilt_module_split_wells_example.py`; docs `docs/examples/tilt_module.md`.
- `MediaFillClient` — standalone driver for the Hamilton Media Fill Module through the 32-bit COM bridge (no VENUS runtime). Uses whichever vendor library is installed, preferring 2.0 (`HxMediaFill.HxMediaFillCOM`) over 1.1 (`Hamilton.HxMediaFillModule`); `HAMILTON_MEDIA_FILL_PROGID` picks one. Connect, pump direction, liquid level sensor, fill trough (stops at the sensor), pump out without the sensor (`EmptyLineToSource` on 2.0, at most 20 s; `WastePumpNoSensor` on 1.1), wait for pump, stop pump (2.0 only), status; connect and status report the library as `vendor_api`. `MediaFillError`, `PumpDirection`, `hamilton-media-fill` CLI (`--diagnose`, `--list-ports`, `--probe COMn`, `--configure`, ...), a `setup-venus-sdk` configure step, guide `docs/examples/media_fill.md`, hardware notes, fill example and hardware test.
- `tilt_labware` takes `tip_end_height_mm` (the fixed height; default 0), `wall_margin_mm` (default 1.0) and `high_wall_margin_mm` (default 2.0, the wall that leans over the tip), `tip_profile`, and `measured_tilt_degrees` (the plate's real angle, up to 15: the offsets use it while VENUS still gets the commanded angle); `tilt_degrees` accepts fractions. `split_wells` takes the same `tip_end_height_mm` / `wall_margin_mm` / `high_wall_margin_mm`, defaulting to the plate's `tilt_labware` values. New `get_tilt_settings()` / `TiltSettings`.
- `hamilton_venus.tilt_calibration.fit_tilt_hinge()` — a tilt module's real angle and hinge from four probe readings, returned as `tilt_labware` arguments; example `tilt_module_fit_hinge.py`.
- Liquid class library (`liquid_class_library.find_liquid_classes`), labware models (`labware_models`) and tip reach checks (`tip_reach`); add commands return typed results with the labware name; `installed_instrument_type()` reads the instrument family VENUS is installed for.

### Changed
- `tip_pool_show_tip_counter` returns `ShowTipCounterResponse` instead of `CommandResponse`: read `return_parameters.total_available_tips` (also `available_tips`, `missing_racks`); dict-style access no longer works.
- The executor path and the liquid classes now come from the connected VENUS, not this PC. The SDK no longer pushes custom liquid classes before a command (the executor imports a class when a command first uses it), so `LiquidClassPushError` and `_liquid_class_sync` are removed; `LiquidClassLibrary` is async.
- STAR Cap: runs in its own 32-bit Python host (`_com32.private_python32()`) with assembly redirects from its own vendor folder, which fixes "Could not load ... ComLink" against a real enclosure.
- Installer: Install / Update, Rebuild Liquid Catalog and Uninstall modes, the `setup-venus-sdk` options and a best-effort unload of a method left loaded in VENUS. Script Manager and Log Viewer: sample tracking color modes (channels, volume heat map, sources), a per-channel TADM legend, and dropped logs kept under Recent files.
- Tool guides moved to `docs/tools/` (AI Assistant, SDK Studio, Script Manager, Log Viewer, AI assistant setup, MCP guide, MCP error monitoring), with a new index (`docs/tools/README.md`) and the SDK-side Dialog Designer guide (`docs/tools/dialog-designer.md`). The app folders under `tools/` no longer hold a guide; the Dialog Designer keeps its short folder reference. The MCP server's SDK docs now include them.
- (Breaking) `labware_definition_import_definition` takes `labware_file_name` instead of `labware_name`; `labware_get_definition` returns the definition only (no `labware_name`).
- The `check_presence` argument of the CO-RE, QCG, iSWAP and IPG transport commands is a typed `CheckPresence` setting.
- `example_scripts/` is split into `star/`, `vantage/` and `devices/`, one copy of each script per platform; `venus_maintenance_daily_weekly.py` stays at the top.
- `pyproject.toml`: SPDX license (`license = "MIT"`, `license-files`), setuptools 77 or newer.
- `sdk_method_structure` brought up to date with the current GitHub executor method: Layout, Labware, Channel 1 mL / 5 mL, System and iSWAP controllers, LayoutTracking / TaughtLocation / TipCounterTracking / Tools helpers, executors and `Deck Layout.json` (includes `getLabwareCoordinates`, `tiltLabware` and `addSplitWellSite`). The HSL files need to be checked in VENUS.
- `tilt_labware` `DEEPEST_POINT` / `HIGHEST_POINT` aim one tip as close to the low / high wall as it fits (new `hamilton_venus.tilt_clearance`: tip shape, tip end height, per-wall margins, the leaning high wall) instead of 85 % of the well radius, which on a real tilt module left 2.5 mm to the low wall and hit the rim of the high wall at 10 degrees. No room for a tip raises `ValueError` naming the largest angle that fits. `split_wells` uses the same maths; `fit=SplitWellFit.POSITION` aimed at a wall uses as many channels as fit, each count as close to the wall as it fits. `TipProfile` describes only the tip's shape (`radius()`; margins are arguments).
- Split well rack ids include the slot count: `<parent>_<well>_split_<1ml|5ml>_<N>slots`.

### Fixed
- Every aspirate pushes the liquid classes it names, each once, with `liquidClass.pushLiquidClasses` before it is sent (the executor does not import them itself); a failed push only warns.
- `setup-venus-sdk --skip-prereqs --skip-structure` (catalog only) is no longer rejected as "Nothing to do".
- Interactive (`--interactive`) prerequisite installs of `.msi` packages run through `msiexec /i` instead of failing with `WinError 193`.
- Per-channel lists (`aspirate`, `dispense`, `move_axis` y/z, MagPip versions) are placed at each channel's slot (`array[channel - 1]`) as VENUS reads them; before, `dispense(channels=[7], ...)` with a list ran channel 7 with zeros. Lists whose length doesn't match `channels` are still rejected.
- Start-up could hang when an earlier run left a `ready` message on the run-message queue: the client took it as the new run's `ready` and sent its first command, which the executor then deleted when it reset its queues. The client now deletes the `ready`, `action` and `action-response` queues before `StartMethod` and ignores a `ready` that survives the delete (`_drain_stale_ready` and its 0.5 s grace period are removed).
- The run-message dispatcher keeps only the latest event of the `action` channel (the client's own command posts, which nothing consumes), so sessions of more than 512 commands no longer log a queue overflow warning on every command.
