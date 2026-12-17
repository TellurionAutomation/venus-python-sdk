# Hamilton VENUS Toolbox

A Visual Studio Code extension that provides a sidebar of Hamilton VENUS Python SDK commands and Hamilton color themes.

## Requirements

- Visual Studio Code **1.85 or newer**.
- To list commands: the Hamilton VENUS Python SDK installed (or its folder open in VS Code), and Python 3. Neither is needed to install the extension.
- A compatible VENUS environment is only needed to run scripts.

## Install

The VENUS Python SDK Installer can do this for you: tick **Install Hamilton VENUS Toolbox for VS Code**. The box is shown when VS Code is on the PC. To install by hand instead:

1. Get the `hamilton-venus-toolbox.vsix` file (version 0.9.6, in this folder).
2. In VS Code, open **Extensions** (`Ctrl+Shift+X`), select the **…** menu, then choose **Install from VSIX…**.
3. Select the `.vsix` file. If prompted, reload VS Code.
4. Select the **VENUS Toolbox** icon in the Activity Bar to open the toolbox.

Alternatively, install from a terminal:

```sh
code --install-extension hamilton-venus-toolbox.vsix
```

## Use the toolbox

- Open the **VENUS Toolbox** icon in the Activity Bar.
- The command views are built from the SDK folder open in VS Code, or else from the installed SDK. If it is not found, select its Python environment or use the folder button under **Labware & Liquid**.
- Browse **STAR Commands**, **Vantage Commands**, or **Devices**. Expand folders to find commands.
- Click a command to insert it at the cursor, or drag it into a Python file. Required parameters appear as snippet placeholders; fill them in. Optional parameters are shown in the command's hover information.
- Drag a folder to insert all commands inside it.
- Missing imports for the SDK classes in an inserted command (enums and settings classes) are added to the file.
- Enum arguments with a default and the `settings` argument of aspirate and dispense commands are pre-filled.
- Under **Settings Blocks**, insert an aspirate or dispense settings variable, or drag one already in the script into `settings=`.
- Under **Labware & Liquid**, browse or search the labware and liquid class catalogs and insert the constant. The lists come from the SDK the open script imports; the folder icon sets the SDK path if none is found.
- Use the search icon in a view title to filter commands and folders. Select the clear icon to remove the filter.
- Use the **+** icon in the STAR Commands or Vantage Commands view title to open a new script template.

## Themes

Choose a theme from **Preferences: Color Theme**:

- Hamilton Dark
- Hamilton Light
- Hamilton Dark High Contrast
- Hamilton Light High Contrast
