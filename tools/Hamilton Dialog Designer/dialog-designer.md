# Dialog Designer

The Hamilton Dialog Designer builds custom operator dialogs for VENUS Python scripts. You lay a dialog out visually, export it as a Python module, and call it from a script with one line. The call returns what the operator entered, or `None` if they cancelled.

```python
from hamilton_venus.dialogs import deck_loading

values = deck_loading.show()   # dict[str, object] | None
```

Open `HamiltonDialogDesigner.exe` in this folder to design a dialog. The SDK runs the same exe in dialog mode to show an exported dialog, so it has to stay here.

## Requirements and setup

- Windows 10 or 11, 64-bit, with the Microsoft WebView2 runtime (included with Windows 11; on Windows 10 install the Evergreen runtime). The exe is self-contained, so no .NET install is needed.
- This folder must stay at `<sdk root>\tools\Hamilton Dialog Designer\` in an SDK checkout (with `pyproject.toml` and `src\hamilton_venus\`): the exporter and the runtime find the SDK from here. Don't rename the folder or move the exe.
- Python 3.11 or later; the backend uses only the standard library.
- The folder must be writable: the Designer creates `dialogs\`, `themes\` and `settings.json` here when it first needs them.

`appsettings.json`:

| Setting | Default | Meaning |
|---|---|---|
| `backendPort` | `8765` | Local port of the designer backend. |
| `pythonExecutable` | `..\..\.venv\Scripts\python.exe` | Relative to this folder: the SDK's `.venv`. If it doesn't exist, `python` on `PATH` is used. |
| `windowTitle` | `Hamilton Dialog Designer` | The window title. |

Starting the exe starts the backend (`backend\server.py`) and stops it when the window closes. At run time a script's `show()` starts the same exe in dialog mode (`--dialog`), passes the dialog over stdin and reads the result as JSON from stdout, so every PC that runs such a script needs this folder and WebView2.

## Designing a dialog

- **Widgets:** Button, CheckBox, Image, Text Block, Radio Button, Group Box, Collapsible, Text Input, Numeric Input, Path Input, Drop Down List, List and Divider. Drag one from the palette onto the canvas, or double-click it. Image shows pictures, GIFs and short movies (MP4, WebM or Ogg, up to 5 MB, played silently on a loop).
- **Edit:** select, move, resize, copy and paste, and undo and redo on the canvas. Drag a box or `Ctrl` + click to select several widgets. The right-hand panel edits the selected widget's text, colors, font, alignment, position and size. With nothing selected it edits the dialog's title, size, font and background.
- **Layering:** the Arrange buttons (or `Ctrl+]`, `Ctrl+[`, and the same with `Shift`) move a widget forward, backward, to the front or to the back.
- **Clear backgrounds:** widgets, the header and footer and their buttons, and the canvas can be set to Clear, with an opacity slider (0-100). Clear fills get a frosted-glass look. A clear Group Box keeps its outline, and a clear Collapsible keeps a faint header line.
- **Group Box:** the header can be bold and centered. With no header text the box closes up fully.
- **Header and footer:** every dialog has a header bar and a footer bar with Cancel and Continue buttons, each editable from the dialog panel.
- **Collapsible:** a section with a clickable header. In Test and in the exported dialog, clicking it hides the widgets inside and moves the widgets below it up. **Start collapsed** sets the initial state.
- **Rules:** **Edit rules...** in the dialog panel opens the rule editor. A rule reads "When *widget* *is / is not / is greater than / is checked / is empty ...* *value*, then ... otherwise ...". An action sets a widget to a value or a formula, or shows, hides, enables or disables a widget, Group Box or Collapsible (for example "when *Mode* is *Manual*, show *Volume*"). Rules run when the dialog opens and whenever an input they depend on changes. Hidden and disabled widgets are still returned by `show()`.
- **Name your inputs:** a widget's **Name** is its key in the returned dictionary. Names must be valid Python identifiers and not Python keywords; the designer blocks Test and Export until they are.
- **Button roles:** **OK** submits and returns the values, **Cancel** closes and returns `None`, **None** does nothing on its own. A dialog with no OK button gets the footer's Cancel and Continue buttons.
- **Include in result:** each input has a checkbox for whether it is returned.
- **Test** previews the dialog in the editor and shows the values it would return.

## Themes

**Theme Designer** (left panel) sets the primary, hover, sidebar, accent and workspace colors and the top-left logo; the workspace color can be Clear. Save, load, delete, import and export themes as JSON files, or choose the built-in Plain dialog or Hamilton look.

## Files and settings

- **File menu:** **New**, **Open...** and **Save** (`Ctrl+S`). Projects are `.hvdialog.json` files in the dialog projects folder. **Open** lists them with their modified time, can delete one, and **Open file...** opens one from anywhere.
- **Zip menu:** **Import zip...** and **Export zip** exchange a zip of the `.py` dialog scripts in the default Python scripts folder.
- **Settings (gear icon):** change the default folders for Python scripts, dialog projects and themes. **Browse...** opens a folder picker at the current folder and **Default** restores the built-in one. Changes apply immediately and existing files are not moved. Choices are stored in `settings.json` next to the exe.

| Folder | Default |
|---|---|
| Python scripts | `src\hamilton_venus\dialogs` in the SDK |
| Dialog projects | `dialogs\` next to the exe |
| Themes | `themes\` next to the exe |

## Exporting

**Export for VENUS SDK** writes `<title>.py` into the Python scripts folder (by default `src/hamilton_venus/dialogs/`). The module is named after the dialog's title: spaces and symbols become `_`, and a title starting with a digit gets a `dialog_` prefix. `__init__`, `runtime` and `dialog_commands` are reserved. Exporting the same title again overwrites the module.

The export only writes inside the SDK. If the Designer is not at `tools/Hamilton Dialog Designer/` in an SDK checkout (with `pyproject.toml` and `src/hamilton_venus/` present), nothing is created and the `.py` is downloaded instead. Copy it into `src/hamilton_venus/dialogs/` yourself.

## Calling a dialog

`show()` blocks until the operator submits or closes the window, then returns the result.

```python
from hamilton_venus.dialogs import deck_loading

values = deck_loading.show()
if values is None:
    raise SystemExit("Operator cancelled")

sample_id = values["sample_id"]
volume_ul = float(values["volume_ul"])
```

`values` is `None` when the operator pressed a Cancel-role button, pressed Esc or closed the window. Otherwise it is a dict with one key per input marked *Include in result*:

| Widget | Key | Value |
|---|---|---|
| Text Input, Path Input | widget Name | `str` |
| Numeric Input | widget Name | `int` or `float` |
| CheckBox | widget Name | `bool` |
| Drop Down List | widget Name | `str` (selected option) |
| List | widget Name | `str`, or `list[str]` if multi-select |
| Radio Button | **group name** | `str` (selected radio's value), or `None` if none selected |
| Button (non-Cancel) | widget Name | `bool`, `True` for the last button clicked |
| Text Block, Image, Group Box, Divider | not returned | |

Radio buttons share one key per group. Use `values["key"]` for required inputs and `values.get("key", default)` for optional ones. The exported file's docstring lists every key it returns.

Run an exported dialog on its own to print its result as JSON:

```sh
python -m hamilton_venus.dialogs.deck_loading
```

## Dialog variables

Give a Text Input, Text Block or Drop Down List a **Variable** name and the exported `show()` takes it as an optional argument. The designer's value is the default; the argument overrides it.

```python
values = deck_loading.show(sample_id="S-0042", rack=["Rack A", "Rack B"])
```

Text variables take a `str`; Drop Down List variables take a list of option strings, and the first is selected. Variable names must be valid Python identifiers, unique within the dialog, and not `show`, `HTML`, `TITLE`, `WIDTH`, `HEIGHT`, `Any`, `Sequence`, `json` or `show_custom_dialog`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Window does not open, or opens blank | Install the WebView2 runtime, and check the `backendPort` in `appsettings.json` is free. |
| `Hamilton Dialog Designer host was not found` when calling `show()` | `HamiltonDialogDesigner.exe` is missing from `tools\Hamilton Dialog Designer\` (in a git checkout run `git lfs pull`), or set `HAMILTON_DIALOG_HOST_EXE` to its full path. |
| `Dialog runtime not found` | This folder is not at `<sdk root>\tools\Hamilton Dialog Designer\`. Move it there, or set `HAMILTON_VENUS_ROOT` to the SDK root. |
| Export downloads a `.py` instead of writing it | The Designer is not in an SDK checkout. Copy the file into `src\hamilton_venus\dialogs\`. |
| `backend\server.py was not found` | The `backend` folder is missing or was moved away from the exe. |
| The exe is blocked or removed by antivirus | Unblock a downloaded zip before extracting it (`Unblock-File`, or Properties > Unblock), or add an exclusion for this folder. |
| Settings, Save or a theme save fails | The chosen folder or this folder is read-only. Pick a writable folder in Settings. |
| **Browse...** says the folder picker is not available | The Python in use has no Tkinter. Type the folder path instead. |
