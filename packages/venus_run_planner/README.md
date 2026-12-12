# venus_run_planner

`venus_run_planner` plans and simulates Hamilton VENUS protocol scripts offline. `OfflineVenus` replaces the SDK's
transport in-process, so scripts that use `hamilton_venus` clients run without VENUS or an instrument, on macOS,
Linux or Windows. It tracks deck, tip and liquid state and records the commands sent.

```python
from hamilton_venus import StarClient
from venus_run_planner import OfflineVenus

offline = OfflineVenus(well_volumes={"Source@A1": 100.0}, tip_pool_counts={"Tips": 96})

with offline, StarClient(auto_connect=False) as star:
    star.tip_pickup(channels=[1], tip_pool="Tips")
    star.aspirate(
        channels=[1],
        positions=[{"labwareId": "Source", "wellId": "A1"}],
        volumes=40.0,
        liquid_class="Water",
    )
```

For more usage, see `planner_tests/test_offline_simulation.py` and `docs/offline_simulator_spec.md` in the SDK
repository.

## Install

Python 3.11 or newer.

**Inside an SDK checkout.** From the repository root:

```
pip install -e '.[dev]' -e 'packages/venus_run_planner[dev]'
```

**Standalone.** Install the SDK first, from a checkout or a wheel, then the planner:

```
pip install /path/to/venus-python-sdk      # or: pip install /path/to/<sdk wheel>.whl
pip install -e '.[dev]'                    # run in the planner directory; use plain `pip install .` to just use it
```

The planner depends on `hamilton-venus-sdk` without a version pin, on purpose. The SDK comes from your own checkout
or wheel, and an untagged SDK checkout reports version `0.0.0`, which a pin would reject.

## SDK compatibility

You don't need to do anything. Entering `with OfflineVenus(...)` checks the installed SDK version.

- A known release older than the minimum (`MINIMUM_SDK_VERSION` in
  `src/venus_run_planner/_offline_simulation/_sdk_version.py`) raises a `SdkVersionWarning`. Upgrade the SDK.
- An unknown version gives no warning. Unknown means missing package metadata, an unparseable version, or a
  placeholder such as `0.0.0` (first component 0; real releases are calendar versions). The seam check covers this
  case: if the SDK no longer matches what the planner patches, it raises `OfflineSeamError`, and the message names
  the installed and minimum supported versions.

To silence the warning:

```python
import warnings
from venus_run_planner import SdkVersionWarning

warnings.filterwarnings("ignore", category=SdkVersionWarning)
```

## Environment variables

Both matter only when the SDK is installed non-editable (a wheel or `pip install .`), because the SDK's repository
files are then not next to its source.

- `HAMILTON_VENUS_ROOT`: path to an SDK checkout. The SDK's dialog runtime looks for
  `tools/Hamilton Dialog Designer/...` under it. Without it, code that loads SDK dialogs fails with
  `FileNotFoundError` when the SDK isn't an editable checkout.
- `VENUS_SDK_EXAMPLES`: path to the SDK's `example_scripts` directory. Only
  `planner_tests/test_offline_examples.py` reads it. If unset, that test looks next to an editable SDK checkout and
  skips itself when the directory isn't there.

## Development

Run these from `packages/venus_run_planner`, with the dev extras installed:

```
pytest                           # tests with coverage; writes .coverage.json
python tools/coverage_gate.py    # fails below 95% line or 85% branch coverage
ruff check src/ planner_tests/ tools/
mypy src/ tools/
```

Run `pytest` first: the gate reads the report it writes. From the SDK repository root,
`scripts/verify.sh planner` runs all four, and `scripts/verify.sh sdk` runs the SDK's checks.

CI (`.github/workflows/ci.yml`) runs the planner job on every push: ubuntu, macOS and Windows, each with Python 3.11
and 3.12. It installs the SDK non-editable (`pip install .`) and the planner editable, sets `HAMILTON_VENUS_ROOT` to
the checkout and `VENUS_SDK_EXAMPLES` to `example_scripts`, then runs ruff, mypy, pytest and the coverage gate.
