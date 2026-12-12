"""Run every STAR/Vantage SDK example against the isolated offline simulator."""

from __future__ import annotations

import builtins
import os
import runpy
import sys
import time
import tkinter
import tkinter.filedialog
import tkinter.simpledialog
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import hamilton_venus
import pytest
from hamilton_venus import StarClient, VantageClient
from hamilton_venus.catalog import LABWARE
from hamilton_venus.dialogs import Deck_Loading_Checklist, Reagent_Addition_Setup

from venus_run_planner import OfflineVenus

EXAMPLES_ENV_VAR = "VENUS_SDK_EXAMPLES"
# Floor at the current count: a layout change that makes the glob find fewer scripts must not pass silently.
MIN_EXAMPLE_SCRIPTS = 61

EXAMPLE_ROOT = Path(
    os.environ.get(EXAMPLES_ENV_VAR) or Path(hamilton_venus.__file__).parents[2] / "example_scripts"
)
if not EXAMPLE_ROOT.is_dir():
    pytest.skip(
        f"SDK example scripts not found at {EXAMPLE_ROOT}; set {EXAMPLES_ENV_VAR} to the SDK's example_scripts "
        "directory, or run against an SDK source checkout",
        allow_module_level=True,
    )
EXAMPLE_SCRIPTS = sorted(
    [
        *sorted((EXAMPLE_ROOT / "star").glob("*.py")),
        *sorted((EXAMPLE_ROOT / "vantage").glob("*.py")),
    ]
)
if len(EXAMPLE_SCRIPTS) < MIN_EXAMPLE_SCRIPTS:
    raise AssertionError(
        f"found {len(EXAMPLE_SCRIPTS)} example scripts under {EXAMPLE_ROOT}, expected {MIN_EXAMPLE_SCRIPTS}+; "
        f"check {EXAMPLES_ENV_VAR} or the star/ and vantage/ layout"
    )


def _run_example(
    path: Path,
    offline: OfflineVenus,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    original_is_file = Path.is_file
    fake_lay = tmp_path / "offline.lay"
    fake_lay.write_text("offline fixture", encoding="utf-8")

    def is_file(value: Path) -> bool:
        return value.suffix.lower() == ".lay" or original_is_file(value)

    monkeypatch.setattr(Path, "is_file", is_file)
    monkeypatch.setattr(tkinter, "Tk", MagicMock)
    monkeypatch.setattr(tkinter.filedialog, "askopenfilename", lambda **_kwargs: str(fake_lay))
    monkeypatch.setattr(tkinter.simpledialog, "askinteger", lambda **_kwargs: 1)
    monkeypatch.setattr(builtins, "input", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(time, "sleep", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(sys, "argv", [str(path)])
    monkeypatch.setattr(StarClient, "simulate_error", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(StarClient, "clear_simulated_errors", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(VantageClient, "simulate_error", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(VantageClient, "clear_simulated_errors", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        Reagent_Addition_Setup,
        "show",
        lambda **_kwargs: {
            "run_name": "Offline reagent addition",
            "volume_ul": 50,
            "plate_type": "COS_96_DW_1ML",
            "worksheet_path": "",
            "fresh_tips": False,
            "mix_after": True,
            "num_columns": 1,
            "cancel_button": False,
            "start_button": True,
        },
    )
    monkeypatch.setattr(
        Deck_Loading_Checklist,
        "show",
        lambda **_kwargs: {f"load_{index}": True for index in range(1, 9)},
    )

    if path.name == "deck_positions.py":
        with StarClient(auto_connect=False) as star:
            star.add_carrier(
                labware_definition=LABWARE.CARRIER.PLT_CAR_L5_MTP,
                left_track=1,
                labware_id="PositionCarrier",
            )
            star.add_plate(
                labware_definition=LABWARE.PLATE.NUN_96_FL,
                carrier_id="PositionCarrier",
                site="1",
                plate_id="PositionPlate",
            )
            star.deck_save("OfflineDeck")

    try:
        runpy.run_path(str(path), run_name="__main__")
    except SystemExit as error:
        if error.code not in (None, 0):
            raise
    assert all(command["action"] for command in offline.commands)


@pytest.fixture
def run_log_files() -> Iterator[None]:
    output_dir = EXAMPLE_ROOT / "run_logs"
    before = set(output_dir.glob("*_SdkRunLog.json")) if output_dir.exists() else set()
    yield
    for path in output_dir.glob("*_SdkRunLog.json") if output_dir.exists() else []:
        if path not in before:
            path.unlink()
    if output_dir.exists() and not any(output_dir.iterdir()):
        output_dir.rmdir()


@pytest.mark.parametrize(
    "example_path",
    EXAMPLE_SCRIPTS,
    ids=lambda path: f"{path.parent.name}/{path.name}",
)
def test_example_runs_offline(
    example_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    run_log_files: None,
) -> None:
    if example_path.name == "normalize_samples_pandas.py":
        pytest.importorskip("numpy")
        pytest.importorskip("pandas")
    monkeypatch.chdir(tmp_path)
    with OfflineVenus(strict=True) as offline:
        _run_example(example_path, offline, monkeypatch, tmp_path)
