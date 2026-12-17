"""Run log sections: nesting, a Python crash, a killed process and a hardware error.

    python smoke_tests/star/test_star_run_log_sections.py             # all cases, needs VENUS
    python smoke_tests/star/test_star_run_log_sections.py --offline   # everything but the hardware error

Prints the section tree of each run and checks it. The logs and trees are kept
under ``logs/section_smoke/``. The hardware error is injected into VENUS's firmware
simulator (this sets VENUS to simulation mode); no operator input is needed.
"""

import argparse
import json
import os
import subprocess
import sys
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

from hamilton_venus import StarClient, VenusError, build_section_tree, recover_run_log
from hamilton_venus.catalog import LABWARE
from hamilton_venus.config import RunLogConfig, SdkConfig
from hamilton_venus.error_handling.profile import ErrorEntry, ErrorProfile
from hamilton_venus.error_simulator import Module
from hamilton_venus.error_simulator._generated_errors import StarChannels1MlError
from hamilton_venus.error_simulator._generated_steps import StarStep
from hamilton_venus.models.error_types import RecoveryAction

# Fail at once: no retries, and no dialog waiting for an operator.
ABORT_PROFILE = ErrorProfile(
    name="abort", default=ErrorEntry(actions=(RecoveryAction.ABORT,), allow_operator=False)
)


def offline_client(directory: Path) -> StarClient:
    """A client with a real run log that never contacts VENUS (see main)."""
    return StarClient(SdkConfig(), auto_connect=False, run_log=RunLogConfig(enabled=True, output_dir=str(directory)))


def python_crash(directory: Path) -> None:
    with offline_client(directory) as star, star.section("Sample Preparation", plate_barcode="P0042"):  # noqa: SIM117
        with star.section("Lysis & Homogenization"):
            with star.section("Buffer Addition"), star.section("Sub-step"):
                print("four levels deep")
            with star.section("Mixing"):
                raise RuntimeError("pump stalled")


def killed_process(directory: Path) -> None:
    with offline_client(directory) as star, star.section("Sample Preparation"):
        with star.section("Lysis"):
            pass
        with star.section("Wash"):
            os._exit(3)  # nothing gets to clean up, like a power cut


def hardware_error(directory: Path) -> None:
    run_log = RunLogConfig(enabled=True, output_dir=str(directory))
    with StarClient(simulate=True, error_profile=ABORT_PROFILE, run_log=run_log) as star:
        with star.section("Setup"):
            star.add_carrier(
                labware_definition=LABWARE.CARRIER.TIP_CAR_480BC, left_track=20, labware_id="TipCarrier"
            )
            star.add_tip_rack(
                labware_definition=LABWARE.TIP_RACK.TIP_RACK_300UL, carrier_id="TipCarrier", site="1", tip_pool="tips"
            )
            star.instrument_init()
        try:
            with star.section("Sample Preparation"), star.section("Tip Pickup"):
                star.simulate_error(
                    Module.CHANNELS_1ML,
                    StarStep.TIP_PICK_UP,
                    StarChannels1MlError.TIP_HANDLING_NO_TIP_PICKED_UP,
                    channels=[1],
                )
                star.tip_pickup(channels=[1], tip_pool="tips")
        finally:
            with suppress(Exception):
                star.clear_simulated_errors()


def show(node: dict, depth: int = 0) -> None:
    label = node.get("name") or node.get("command") or "run"
    error = node.get("error")
    detail = f"  {error['type']}: {str(error['message'])[:80]}" if error else ""
    print(f"  {'    ' * depth}{label} [{node['status']}]{detail}")
    for child in node.get("children", []):
        show(child, depth + 1)


def find(node: dict, name: str) -> dict:
    """The section called *name*, anywhere under *node*; empty when there is none."""
    for child in node.get("children", []):
        match = child if child.get("name") == name else find(child, name)
        if match:
            return match
    return {}


def check(ok: object, text: str) -> bool:
    print(f"  {'PASS' if ok else 'FAIL'}  {text}")
    return bool(ok)


def load_tree(directory: Path) -> dict:
    (path,) = [p for p in directory.glob("*.json") if not p.name.endswith(".meta.json")]
    tree = build_section_tree(json.loads(path.read_text(encoding="utf-8")))
    (directory / "section_tree.txt").write_text(json.dumps(tree, indent=2), encoding="utf-8")
    show(tree)
    return tree


def check_failed(tree: dict, outer: str, inner: str) -> list[bool]:
    section = find(tree, inner)
    traceback = section.get("error", {}).get("traceback")
    return [
        check(tree["status"] == "failed", "the run is 'failed'"),
        check(find(tree, outer).get("status") == "failed", f"{outer!r} is 'failed'"),
        check(section.get("status") == "failed", f"{inner!r} is 'failed'"),
        check(section.get("error", {}).get("type"), f"{inner!r} has the exception type"),
        check(traceback and any(Path(__file__).name in frame for frame in traceback), f"{inner!r} has the traceback"),
    ]


def run_crash_case(directory: Path) -> list[bool]:
    print("\n[1] Python crash, sections nested 4 deep")
    try:
        python_crash(directory)
    except RuntimeError as exc:
        print(f"  raised: {exc}")
    tree = load_tree(directory)
    prep = find(tree, "Sample Preparation")
    deepest = find(find(find(prep, "Lysis & Homogenization"), "Buffer Addition"), "Sub-step")
    sections = [prep, find(tree, "Buffer Addition"), deepest, find(tree, "Mixing")]
    common = {"type", "section_id", "name", "status", "start_time", "end_time", "duration_seconds", "children"}
    return [
        *check_failed(tree, "Sample Preparation", "Mixing"),
        check(deepest.get("status") == "completed", "'Sub-step' is 'completed', four levels deep"),
        check(all(common <= section.keys() for section in sections), "every level has the same fields"),
    ]


def run_kill_case(directory: Path) -> list[bool]:
    print("\n[2] Process killed inside a section")
    command = [sys.executable, str(Path(__file__).resolve()), "--kill-child", str(directory)]
    exit_code = subprocess.run(command, check=False).returncode
    results = [check(exit_code == 3, "the child process was killed")]
    (crash_file,) = directory.glob("*.jsonl")
    recover_run_log(str(crash_file))
    tree = load_tree(directory)
    return [
        *results,
        check(find(tree, "Lysis").get("status") == "completed", "'Lysis', finished before the kill, is 'completed'"),
        check(find(tree, "Wash").get("status") == "incomplete", "'Wash', open at the kill, is 'incomplete'"),
    ]


def run_hardware_case(directory: Path) -> list[bool]:
    print("\n[3] Hardware error (simulated: no tip picked up)")
    raised: VenusError | None = None
    try:
        hardware_error(directory)
    except VenusError as exc:
        raised = exc
        print(f"  raised: {type(exc).__name__}: {str(exc)[:100]}")
    results = [check(raised is not None, "the hardware error reached the script")]
    if not list(directory.glob("*_SdkRunLog.json")):
        return [*results, check(False, "a run log was written")]
    tree = load_tree(directory)
    (path,) = directory.glob("*_SdkRunLog.json")
    entries = json.loads(path.read_text(encoding="utf-8"))["log"]
    commands = [c for c in find(tree, "Tip Pickup").get("children", []) if c["type"] == "command"]
    return [
        *results,
        check(any(e["type"] == "instrument_error" for e in entries), "VENUS reported the injected error"),
        *check_failed(tree, "Sample Preparation", "Tip Pickup"),
        check(commands, "'Tip Pickup' contains the failing command"),
        check(find(tree, "Setup").get("status") == "completed", "'Setup' is 'completed'"),
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true", help="skip the case that needs VENUS")
    parser.add_argument("--kill-child", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()

    # Cases 1 and 2 are about the log, so their connection to VENUS is stubbed out.
    with patch("hamilton_venus._internal._base_instrument_client._AsyncInstrumentClient") as connection:
        connection.return_value.start = AsyncMock()
        connection.return_value.stop = AsyncMock()
        if args.kill_child:
            killed_process(args.kill_child)
        output = Path("logs/section_smoke").resolve() / datetime.now().strftime("%Y%m%d_%H%M%S")
        for name in ("crash", "killed", "hardware"):
            (output / name).mkdir(parents=True)
        results = run_crash_case(output / "crash") + run_kill_case(output / "killed")

    if args.offline:
        print("\n[3] Hardware error: skipped (--offline)")
    else:
        results += run_hardware_case(output / "hardware")

    print(f"\n{sum(results)} of {len(results)} checks passed. Logs and trees: {output}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
