# Script Manager

The Hamilton Script Manager keeps shortcuts to your Python scripts in folders and runs them from one window. You switch between simulation and the instrument with one toggle, and while a script runs you can follow it line by line, pause it, answer its prompts and instrument errors, and watch tips, reagents and samples. The scripts need no changes to run here.

Set it up with the **Install Hamilton Script Manager app** option of `VenusPythonSdkInstaller.exe`, in the repository root. Then open `HamiltonScriptManager.exe` in `tools\Hamilton Script Manager\`.

## Shortcuts

The left panel is a tree of folders and shortcuts.

- **New shortcut** points at a Python script on disk; **New folder** groups shortcuts. Shortcuts and folders can be renamed, moved and deleted.
- A shortcut stores a **read-only copy** of the script. What runs is that copy, not the file it came from, so editing the original doesn't change a shortcut until you re-sync it. Deleting a shortcut doesn't touch the original.
- **Re-sync from Source** copies the original file over the shortcut's copy.

If the original has changed since the last sync, the app warns you when you select the shortcut or press Run. **Re-sync Now** updates the copy, and **Continue** keeps the copy you have. Both behaviors can be changed in [Settings](#settings).

## Running a script

| Control | What it does |
|---|---|
| **Simulate** | On: the run uses the simulator. Off: it runs on the instrument. Applies to the next run, and is remembered. |
| **Run** | Runs the selected shortcut. |
| **Pause / Resume** | Pauses the run through VENUS, once the instrument command in progress has finished, and carries on from there on Resume. VENUS decides what the front cover does during a pause. |
| **Stop** | Ends the run. |
| **View Deck Layout** | Opens the live 3D deck view. |

The toggle overrides whatever the script says: a script with `StarClient(simulate=False)` still runs in simulation when **Simulate** is on. The app also sets VENUS's own system-wide simulation mode to match, because that setting decides whether a real or simulated instrument answers. The status bar shows the run state and the instrument's serial number, or *(simulated)*.

Both `StarClient` and `VantageClient` scripts work. If VENUS is already running a method when you press Run, the **Instrument Is Busy** prompt offers **Cancel**, which leaves it running, or **Abort Existing Run**.

### Scripts with arguments

A script that takes command-line arguments, such as `example_scripts/venus_maintenance_daily_weekly.py` with its `--run` option, opens a **Run Options** dialog when you press Run. The app finds the arguments by reading the script's `argparse` calls. It does not run the script to do this.

- Each argument gets a field: a drop-down for a fixed set of choices (with **(not set)** when the argument is optional), a tick box for a flag, a number box for a number, and a text box otherwise. The script's own defaults are filled in, and its help text is shown under the field.
- An argument marked `*` is required. **Run** stays in the dialog until it is filled in.
- An option left at its default, or left empty, is not passed, so the script behaves as if you had started it without it.
- The values you choose are remembered for that shortcut and offered again next time.
- The Terminal tab starts the run with an `Arguments:` line showing what was passed.

If a script reads its arguments in a way that cannot be listed, for example `sys.argv` directly or subcommands, the dialog has a single **Arguments** box instead. Type them as you would on a command line; quote a value that contains spaces, such as a Windows path.

A script with no arguments runs straight away, as before.

## Tabs

### Script

The read-only script. During a run the current line is highlighted. If the run ends in an error, the line that actually failed is marked, not the script's own cleanup code that ran afterwards.

### Terminal

The script's output, SDK messages and errors as they happen, with filter chips, search, word wrap and auto-scroll. Run log sections (`star.section(...)`) show as plain **Info** lines (`Section started: ...`, `Section completed: ...`) as they happen; the Log Viewer shows the finished run with collapsible sections. **Export Log** saves the finished run's log.

### Consumables

Live tip counts per tip pool, and tracked reagent reservoirs with their percent full and remaining volume.

- Each tip pool has its own low-count warning threshold. Pools you haven't set use the default from Settings.
- A reservoir appears when the run uses it. One you add by hand is shown on every run.
- Reservoir volumes come from the liquid levels measured at aspiration.

If a pickup needs more tips than remain, the **Tips Running Low** prompt pauses the run. Choose **Show Tip Counter** to reload, or **Abort**. Before VENUS's tip counter opens, the front cover is unlocked (and on a Vantage the load tray is lowered). Reload the tips and mark them in the tip counter; your edits are kept, not reset. When you close the tip counter, the run waits for the front cover to be closed, showing a prompt with only an **OK** button until it is (a simulated run assumes it is closed), locks it and raises the Vantage load tray. The run continues once there are enough tips. Compound commands make the same check before they start.

### Sample Tracking

A card for each labware that received liquid, with every well's transfers, sources and volumes. The labware report exports to CSV (one row per target well) or JSON (every transfer per well, with error and TADM data). Click any transfer for its details, aspirate beside dispense: the labware and wells, barcodes, detected liquid level, liquid class parameters, command settings, errors and recoveries, and TADM curves.

### Summary

Available once a run has finished: result, run time, mode, errors, tips used by type, labware used, reservoir volumes and TADM curves.

The [Log Viewer](log-viewer.md) shows the same Summary and Sample Tracking for any finished run, along with the full trace and an error breakdown.

## Prompts during a run

The app answers these so a script doesn't need a console:

| The script or instrument does | What appears |
|---|---|
| Calls `input()` | **Script Input Needed**, with a text field. |
| Calls a `tkinter.messagebox` or `tkinter.simpledialog` function | The same dialog, drawn in the app, with its usual buttons. `showinfo`, `showwarning`, `showerror` and `askyesno` have no Cancel, so one of the buttons must be chosen. |
| Hits an error the SDK can't recover from automatically | **Operator Action Required**. The instrument stays stopped until you answer. Channels with the same error share one list of recoveries, and channels with a different error get their own. |

## Live view (DeckWatch cameras)

If DeckWatch is enabled in VENUS and has at least one camera, a **Live view** button appears beside **View Deck Layout**. It opens a window over Script Manager with a still picture of each camera, refreshed every 0.1, 0.5, 1, 2 or 5 seconds (or paused). Click a camera to enlarge it, and click again to see them all. A camera is asked again only once its last picture has arrived, so the fast rates are as fast as the link allows.

It shows the cameras selected for this PC (all of them if none is selected). Choose them with `hamilton-deckwatch --configure`, or in SDK Studio's DeckWatch window. The live view does not start an instrument session, so it is safe to open while a script runs. The button stays hidden when DeckWatch is not set up. It looks at the local VENUS only.

## Settings

| Setting | Default | What it does |
|---|---|---|
| **Warn if a shortcut's saved copy is out of sync** | On | Shows the out-of-sync warning. |
| **Automatically re-sync a shortcut** | Off | Re-syncs instead of warning. Takes priority over the warning. |
| **Default tip pool warning threshold** | 10 tips | For pools without their own threshold. |
| **Reservoir warning threshold** | 10% | Warns below this percent full. 0% turns the warning off. |
| **Show SDK debug logging and the VENUS runtime trace in the Terminal** | Off | For troubleshooting. Slows runs. The run log is saved either way. |

## Files

| What | Where |
|---|---|
| Shortcuts, consumables configuration and settings | `backend\data\shortcuts.json`, `consumables.json`, `settings.json` in the app folder |
| The shortcuts' script copies | `backend\data\scripts\<shortcut id>\` |
| Run logs | `C:\Program Files (x86)\HAMILTON\LogFiles`, as `<method>_<runGuid>_SdkRunLog.json` with `<method>_<runGuid>_ScriptLines.json` next to it |

Consumables configuration is thresholds and which reservoirs to track. Measured tip counts and volumes exist only during a run. The `backend\data` folder belongs to this PC, so back it up if you want to keep your shortcuts.
