# Dialog Designer

Written for: script authors who want a proper operator window instead of `input()` or tkinter pop-ups.

Dialog Designer is a desktop tool for building operator dialogs. You lay a dialog out visually, export it as a Python module in the SDK, and a script shows it with one call. The call returns what the operator entered, or `None` if they cancelled.

```python
from hamilton_venus.dialogs import Reagent_Addition_Setup

values = Reagent_Addition_Setup.show()   # dict[str, object] | None
if values is None:
    raise SystemExit("Operator cancelled")
```

It is installed with the SDK: the installer has no checkbox for it. It readies `tools\Hamilton Dialog Designer\` and creates the `hamilton_venus.dialogs` package. The tool's own folder has a shorter reference, `dialog-designer.md`.

## How it works

| Piece | Role |
|---|---|
| `HamiltonDialogDesigner.exe` | Opens the designer window. Also, when a script calls `show()`, the same exe runs in dialog mode (`--dialog`) to display the dialog and print the result as JSON. |
| `backend\server.py` | Started by the exe in designer mode. Writes exported modules to `src\hamilton_venus\dialogs\`. |
| `backend\dialog_runtime.py` | `show_custom_dialog()`: runs the exe in dialog mode and parses its answer. |
| `src\hamilton_venus\dialogs\runtime.py` | A small loader that finds the runtime above. Exported modules import it through `hamilton_venus.dialogs`. |

Every machine that runs a script calling `show()` needs the exe, the Microsoft WebView2 runtime (included in Windows 11) and the folder layout `<sdk>\tools\Hamilton Dialog Designer\`. Don't move or rename the folder.

## Design a dialog

1. Start `HamiltonDialogDesigner.exe`.
2. Drag widgets from the palette onto the canvas (or double-click them): Button, CheckBox, Image, Text Block, Radio Button, Group Box, Collapsible, Text Input, Numeric Input, Path Input and Drop Down List. Drag a box or `Ctrl` + click to select several.
3. Select a widget and set its **Name** in the right-hand panel. For an input the name is its key in the returned dictionary, so it must be a valid Python identifier.
4. Give one button the **OK** role (returns the values) and another the **Cancel** role (returns `None`). Every dialog also has a header bar and a footer bar with Cancel and Continue buttons, editable from the dialog panel.
5. Set the dialog title. The exported module is named after it: `Reagent Addition Setup` becomes `Reagent_Addition_Setup`.
6. **Test** previews the dialog and shows what it would return. **Export for VENUS SDK** writes `<title>.py` into the Python scripts folder (by default `src\hamilton_venus\dialogs\`). **File > Save** keeps an editable `.hvdialog.json` project.

Exporting a title again overwrites the module. `__init__`, `runtime` and `dialog_commands` are reserved names.

More on the canvas:

- **Rules:** **Edit rules...** in the dialog panel opens the rule editor. A rule reads "When *widget* *is / is not / is greater than / is checked / is empty ...* *value*, then ... otherwise ...". An action sets a widget to a value or a formula, or shows, hides, enables or disables a widget, Group Box or Collapsible (for example "when *Mode* is *Manual*, show *Volume*"). Rules run when the dialog opens and whenever an input they depend on changes.
- **Collapsible:** a section whose header hides the widgets inside it, moving the widgets below it up. **Start collapsed** sets the initial state.
- **Layering:** the Arrange buttons, or `Ctrl+]` / `Ctrl+[` (with `Shift` for front / back), change which widget is on top.
- **Clear backgrounds:** widgets, the header and footer and their buttons, and the canvas can be Clear, with an opacity slider (0-100); a clear fill gets a frosted-glass look. A clear Group Box keeps its outline, and a clear Collapsible keeps a faint header line.
- **Group Box:** the header can be bold and centered. With no header text the box closes up fully.
- **Image:** pictures, GIFs, and MP4, WebM or Ogg movies up to 5 MB each (movies loop silently). The dialog panel also picks one font for the whole dialog.

## Themes, files and settings

- **Theme Designer** (left panel) sets the primary, hover, sidebar, accent and workspace colors (the workspace can be Clear) and the top-left logo. Themes are saved, loaded, deleted, imported and exported as JSON files. A dialog can use the Hamilton look or a plain one.
- **File** menu: **New**, **Open...** and **Save** (`Ctrl+S`). **Open** lists the projects in the dialog projects folder with their modified time and can delete one; **Open file...** opens a project from anywhere.
- **Zip** menu: import or export a zip of the `.py` dialog scripts in the Python scripts folder.
- **Settings** (gear icon): change the default folders below. **Browse...** opens a folder picker and **Default** restores the built-in location. Changes apply at once, existing files are not moved, and they are kept in `settings.json` next to the exe.

| Folder | Default |
|---|---|
| Python scripts | `src\hamilton_venus\dialogs` in the SDK |
| Dialog projects | `dialogs\` next to the exe |
| Themes | `themes\` next to the exe |

The dialog projects, themes and `settings.json` are per-PC files, so git ignores them.

## What `show()` returns

`None` if the operator pressed a Cancel button, pressed Esc or closed the window. Otherwise a dict with one key per input marked **Include in result**:

| Widget | Value |
|---|---|
| Text Input, Path Input | `str` (`""` if empty) |
| Numeric Input | `int` or `float` |
| CheckBox | `bool` |
| Drop Down List | `str`, the selected option |
| Button (not Cancel) | `bool`, `True` for the last button clicked |
| Radio Button | `str` under the **group** name, or `None` if none is selected |

The docstring of every exported module lists its keys and types. The values are whatever was typed, so check ranges in the script before the instrument moves.

## Pre-filling a dialog

Give a Text Input, Text Block or Drop Down List a **Variable** name and `show()` takes it as an optional argument. The designer's value is the default.

```python
values = Reagent_Addition_Setup.show(
    suggested_run="Reagent-2026-11-13",
    plate_types=["COS_96_DW_1ML", "COS_96_DW_2ML"],   # first one is selected
)
```

## Example

[`example_scripts/star/operator_dialog_reagent_addition.py`](../../example_scripts/star/operator_dialog_reagent_addition.py) uses a dialog with a text field, numbers, a drop-down, a file picker, two check boxes and Cancel/Start buttons. It checks the values, builds a deck from them and adds a reagent to the chosen number of plate columns with `add_reagent`, in simulation.

| Control | Name (return key) | Variable |
|---|---|---|
| Text Input | `run_name` | `suggested_run` |
| Numeric Input | `volume_ul` | |
| Drop Down List | `plate_type` | `plate_types` |
| Path Input | `worksheet_path` | |
| CheckBox | `fresh_tips` | |
| Numeric Input | `num_columns` | |
| CheckBox | `mix_after` | |
| Button, role Cancel / OK | `cancel_button` / `start_button` | |

To change the dialog, open the designer, rebuild it with these names and export it again under the title `Reagent Addition Setup`.

You can also run an exported dialog on its own to see its JSON result: `python -m hamilton_venus.dialogs.Reagent_Addition_Setup`.

### Deck loading checklist

[`example_scripts/star/operator_dialog_deck_loading_checklist.py`](../../example_scripts/star/operator_dialog_deck_loading_checklist.py) shows `Deck_Loading_Checklist`: a navy Hamilton header with the logo (an Image widget with the white logo embedded) and eight rows of tick box, carrier, track and labware/position. The row texts are Text Block variables (`carrier_1`, `track_1`, `labware_1`, ... plus `subtitle`, `intro` and `footer`), so the script fills them from the deck plan. The exported file carries a few post-export additions the Designer can't make (no border around the logo, unused rows disabled, and a footer that counts ticks live); exporting the dialog again from the Designer removes them. The ticks come back as `load_1` to `load_8`. The dialog can't refuse OK with unticked rows, so the script shows it again with the unticked items until all are loaded, and pages through more than eight items.

## Using it with Script Manager and unattended runs

`show()` blocks until a person answers, and needs a desktop session. Don't call it in a script that runs unattended or in a Windows service. If a script runs from Script Manager, the window opens on the PC the script runs on.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Hamilton Dialog Designer host was not found` | `HamiltonDialogDesigner.exe` is missing from `tools\Hamilton Dialog Designer\`. In a git checkout run `git lfs pull`. Or set `HAMILTON_DIALOG_HOST_EXE` to its full path. |
| `Dialog runtime not found` | The folder is not at `<sdk>\tools\Hamilton Dialog Designer\`. Fix the location or set `HAMILTON_VENUS_ROOT`. |
| Export downloads a `.py` instead of writing it | The designer is not inside an SDK checkout. Copy the file into `src\hamilton_venus\dialogs\`. |
| Window is blank | Install the WebView2 Evergreen runtime. |
| Port in use | Change `backendPort` in `appsettings.json`. |
| `backend\server.py was not found` | The `backend` folder is missing or was moved away from the exe. |
| The exe is blocked or removed by antivirus | Unblock a downloaded zip before extracting it, or add an exclusion for the folder. |
| Settings, Save or a theme save fails | The chosen folder or the Designer folder is read-only. Pick a writable folder in Settings. |
| **Browse...** says the folder picker is not available | The Python in use has no Tkinter. Type the folder path instead. |
| Export refuses a radio group | The designer reports `Return key "<group>" is used more than once` when a group has two or more radios that are included in the result. Use a Drop Down List, or one CheckBox per choice, until this is fixed. |
