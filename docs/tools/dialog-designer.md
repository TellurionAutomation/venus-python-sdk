# Dialog Designer

Written for: script authors who want a proper operator window instead of `input()` or tkinter pop-ups.

Dialog Designer is a desktop tool for building operator dialogs. You lay a dialog out visually, export it as a Python module in the SDK, and a script shows it with one call. The call returns what the operator entered.

```python
from hamilton_venus.dialogs import Reagent_Addition_Setup

values = Reagent_Addition_Setup.show()   # dict[str, object] | None
if values is None or values["cancel_button"]:
    raise SystemExit("Operator cancelled")
```

It is installed with the SDK: the installer has no checkbox for it. It readies `tools\Hamilton Dialog Designer\` and creates the `hamilton_venus.dialogs` package.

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
2. Drag widgets from the palette onto the canvas (or double-click them): Button, CheckBox, Image, Text Block, Radio Button, Group Box, Collapsible, Text Input, Numeric Input, Path Input, Drop Down List and Deck Layout. (List and Divider widgets in older dialogs still work.) Drag a box or `Ctrl` + click to select several.
3. Select a widget and set its **Name** in the right-hand panel. For an input the name is its key in the returned dictionary, so it must be a valid Python identifier.
4. Give one button the **OK** role (returns the values) and another the **Cancel** role (see **Button roles** below). Every dialog also has a header bar and a footer bar with Cancel and Continue buttons, editable from the dialog panel.
5. Set the dialog title. The exported module is named after it: `Reagent Addition Setup` becomes `Reagent_Addition_Setup`.
6. **Test** previews the dialog and shows what it would return. **Export for VENUS SDK** writes `<title>.py` into the Python scripts folder (by default `src\hamilton_venus\dialogs\`). **File > Save** keeps an editable `.hvdialog.json` project.

Exporting a title again overwrites the module. In the module name, spaces and symbols become `_`, and a title starting with a digit gets a `dialog_` prefix. `__init__`, `runtime` and `dialog_commands` are reserved names. Export creates `runtime.py` and `__init__.py` only in the default `src\hamilton_venus\dialogs\` folder; a custom scripts folder receives just the exported module.

More on the canvas:

- **Editing:** move, resize, copy, paste, undo and redo. The right-hand panel edits the selected widget, or the dialog when nothing is selected.
- **Button roles:** **OK** submits and returns the values; **Cancel** also returns them, with the button's own key `True`; **None** does nothing on its own. The footer's Cancel and Continue buttons return `cancel_button` and `continue_button`.
- **Test** previews the dialog in the browser, not the real dialog window; run the exported `show()` to see that.
- **Rules:** **Edit rules...** in the dialog panel opens the rule editor. A rule reads "When *widget* *is / is not / is greater than / is checked / is empty ...* *value*, then ... otherwise ...". An action sets a widget to a value or a formula, or shows, hides, enables or disables a widget, Group Box or Collapsible (for example "when *Mode* is *Manual*, show *Volume*"). Rules run when the dialog opens and whenever an input they depend on changes.
- **Collapsible:** a section whose header hides the widgets inside it, moving the widgets below it up. **Start collapsed** sets the initial state.
- **Layering:** the Arrange buttons, or `Ctrl+]` / `Ctrl+[` (with `Shift` for front / back), change which widget is on top.
- **Clear backgrounds:** widgets, the header and footer and their buttons, and the canvas can be Clear, with an opacity slider (0-100); a clear fill gets a frosted-glass look. A clear Group Box keeps its outline, and a clear Collapsible keeps a faint header line.
- **Numeric Input bounds:** optional Minimum and Maximum. A value outside them is flagged, and the dialog won't close with Continue or an OK button until it is in range.
- **Placeholder text:** the **Text** of a Text Input or Path Input, and of a Drop Down List until an option is picked.
- **On top:** a dialog shown by a script opens above the VENUS window.
- **Group Box:** the header can be bold and centered. With no header text the box closes up fully.
- **Image:** pictures, GIFs, and MP4, WebM or Ogg movies up to 5 MB each (movies loop silently). The dialog panel also picks one font for the whole dialog.

## Themes, files and settings

- **Theme Designer** (left panel) sets the primary, hover, sidebar, accent and workspace colors (the workspace can be Clear) and the top-left logo. It also sets the header text color, footer background and footer button colors. Themes are saved, loaded, deleted, imported and exported as JSON files, and a dialog project keeps a copy of its theme. A dialog can use the Hamilton look or a plain one.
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

`show()` blocks until the operator submits or closes the window, then returns the result.

```python
from hamilton_venus.dialogs import deck_loading

values = deck_loading.show()
if values is None or values.get("cancel_button"):
    raise SystemExit("Operator cancelled")

sample_id = values["sample_id"]
volume_ul = float(values["volume_ul"])
```

`values` is `None` when the operator pressed Esc or closed the window. A Cancel button returns a dict instead, so also check `cancel_button` (footer Cancel) or your Cancel-role button's Name. The dict has one key per input marked *Include in result*, plus `cancel_button` and `continue_button` (both `bool`) when the footer is visible:

| Widget | Key | Value |
|---|---|---|
| Text Input, Path Input | widget Name | `str` |
| Numeric Input | widget Name | `int` or `float` |
| CheckBox | widget Name | `bool` |
| Drop Down List | widget Name | `str` (selected option) |
| List | widget Name | `str`, or `list[str]` if multi-select |
| Radio Button | **group name** | `str` (selected radio's value), or `None` if none selected |
| Button (any role) | widget Name | `bool`, `True` for the last button clicked |
| Text Block, Image, Group Box, Divider | not returned | |

Radio buttons share one key per group. A Numeric Input can also carry optional Minimum and Maximum properties: typing is never blocked, but a value outside that range is flagged with a warning (the range also shows on hover), and Continue or an OK-role button will not close the dialog until every bounded field is in range, so an out-of-range number is never returned. Cancel, Esc and the window close button still close it, so check `cancel_button` before using a number. Use `values["key"]` for required inputs and `values.get("key", default)` for optional ones. The exported file's docstring lists every key it returns.

Run an exported dialog on its own to print its result as JSON:

```sh
python -m hamilton_venus.dialogs.deck_loading
```

## Dialog variables

Give a Text Input, Text Block, Drop Down List, Image or Deck Layout an **Input variable** name and the exported `show()` takes it as an optional argument. The designer's value is the default; the argument overrides it.

```python
values = deck_loading.show(
    sample_id="S-0042",
    rack=["Rack A", "Rack B"],
    picture="C:/path/file.jpg",
    deck={"Source_Plate": "Load before start"},
)
```

- **Text Input, Text Block:** a `str`.
- **Drop Down List:** a list of option strings; the first is selected.
- **Image:** a file path (`str` or `PathLike`) to a PNG, JPEG, GIF, BMP, WebP, SVG, MP4, WebM or Ogg file. It is read and embedded when `show()` is called. An unsupported type raises `ValueError` and a missing file raises `FileNotFoundError`.
- **Deck Layout:** a dict of labware name to an optional note (see [Deck Layout](#deck-layout)).

Variable names must be valid Python identifiers, unique within the dialog, and not `show`, `HTML`, `TITLE`, `WIDTH`, `HEIGHT`, `Any`, `Sequence`, `json` or `show_custom_dialog`.

## Deck Layout

The Deck Layout widget is a live 3D view of the deck of a running VENUS instrument, read through the Vector API on port 42400. Set **VENUS PC** in its properties to show another PC's deck; blank means this PC. It needs WebGL, returns nothing, and only shows in **Test** or `show()`.

To mark labware that needs loading, give the widget an input variable and pass labware names with an optional note:

```python
values = My_Dialog.show(deck={"Source_Plate": "Load before start", "Tip_Rack_1": None})
```

Marked labware is amber until the instrument reports it loaded. Names match regardless of case, and names that are not on the deck are listed in a banner.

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

### Deck view loading

[`example_scripts/star/operator_dialog_deck_view_loading.py`](../../example_scripts/star/operator_dialog_deck_view_loading.py) adds carriers and labware, then shows `Deck_View_Loading` while connected: a Deck Layout widget with the labware to load passed in `deck`, one line of text per item (`item_1` to `item_9`) and an `all_loaded` check box. Clicking a line turns the matching labware on the deck from amber to green. Continue stays disabled until the box is ticked.

### While a dialog is open

The dialog stays on top of other windows. If the VENUS run is aborted or ends while it is open, the dialog closes and `show()` raises `VenusCommandAbortedError`.

## Using it with Script Manager and unattended runs

`show()` blocks until a person answers, and needs a desktop session. Don't call it in a script that runs unattended or in a Windows service. If a script runs from Script Manager, the window opens on the PC the script runs on.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Hamilton Dialog Designer host was not found` | `HamiltonDialogDesigner.exe` is missing from `tools\Hamilton Dialog Designer\`. In a git checkout run `git lfs pull`. Or set `HAMILTON_DIALOG_HOST_EXE` to its full path. |
| `Dialog runtime not found` | The folder is not at `<sdk>\tools\Hamilton Dialog Designer\`. Fix the location or set `HAMILTON_VENUS_ROOT`. |
| Export downloads a `.py` instead of writing it | The designer is not inside an SDK checkout. Copy the file into `src\hamilton_venus\dialogs\`. |
| Deck Layout is blank or empty | Check that VENUS is running, the **VENUS PC** property, port 42400 and WebGL. |
| Window is blank | Install the WebView2 Evergreen runtime. |
| Port in use | Change `backendPort` in `appsettings.json`. |
| `backend\server.py was not found` | The `backend` folder is missing or was moved away from the exe. |
| The exe is blocked or removed by antivirus | Unblock a downloaded zip before extracting it, or add an exclusion for the folder. |
| Settings, Save or a theme save fails | The chosen folder or the Designer folder is read-only. Pick a writable folder in Settings. |
| **Python** used by the designer is wrong | It uses the SDK's `.venv\Scripts\python.exe` (`pythonExecutable` in `appsettings.json`), else `python` on `PATH`. |
| **Browse...** says the folder picker is not available | The Python in use has no Tkinter. Type the folder path instead. |
| Export refuses a radio group | The designer reports `Return key "<group>" is used more than once` when a group has two or more radios that are included in the result. Use a Drop Down List, or one CheckBox per choice, until this is fixed. |
