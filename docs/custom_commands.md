# Custom commands

A custom command runs your own VENUS (HSL) code from Python.

## 1. Register it

Add an entry to `Config\Custom.json` in the SDK folder:

```json
{
  "mylab.shake": {
    "nameSpace": "Custom",
    "description": "Shake the plate on my device.",
    "enabled": true,
    "requireDevice": true,
    "controller": "CustomController.smt"
  }
}
```

`setup-venus-sdk --force` keeps your entries and your `CustomController` files.

Use one controller file per `nameSpace`. A namespace loads only once, so if two files share one (for
example both under `Custom`), commands in the second file report "command is unknown". The same
happens to the other files of a namespace after one of them fails to load. If you add your own
controller file, give it its own namespace, in both `Custom.json` and the HSL.

## 2. Write the action

Add the action to `Library\Controllers\CustomController.hsi` in the VENUS editor, following the
`template.example` submethod. If it fails to compile, Python reports "command is unknown"; the cause
is in the run trace (`.trc`) in the VENUS `Logfiles` folder.

### Parameter case

| Variable | Contents |
| --- | --- |
| `SDK::CurrentParams` | The command's JSON, **lower-cased**, values included |
| `SDK::CurrentParamsOriginal` | The JSON exactly as sent |

Parse `SDK::CurrentParamsOriginal` for free text, paths, barcodes and anything else where case matters,
and pass `API_Helper::QueryParameter2` the key as you send it, with its make-lower flag off (that flag
changes the key only, never the value). The shipped template parses the lower-cased copy.

## 3. Call it

```python
with StarClient() as star:
    response = star.send_command(category="Custom", action_name="mylab.shake", parameters={"seconds": 10})
    print(response.return_parameters)
```

The template calls `CheckForConnection()`, so a custom command needs a connected instrument: the default
`auto_connect=True` does this, otherwise call `instrument_connect()` first. A command that uses no
instrument can drop that call and set `"requireDevice": false`.
