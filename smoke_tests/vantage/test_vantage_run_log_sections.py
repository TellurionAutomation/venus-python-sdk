"""Run log sections on a simulated Vantage: a real pipetting run that ends in a hardware error.

The deck and the pipetting are those of ``test_vantage_1ml_pipetting.py``, split into nested
sections. A second tip pickup then fails with an injected firmware error ("no tip picked up",
see ``example_scripts/vantage/simulate_firmware_error.py``), and the test's own
error handler aborts the run, so no operator input is needed. The run log is checked afterwards
and kept under ``logs/section_smoke/``.

Sets VENUS to simulation mode. The simulator configuration is put back when the test ends.
"""

import json
import threading
from datetime import datetime
from pathlib import Path

from hamilton_venus import OperatorEscalationContext, VantageClient, VenusError, build_section_tree
from hamilton_venus.catalog import LABWARE, LIQUID_CLASSES
from hamilton_venus.config import RunLogConfig
from hamilton_venus.error_handling.profile import ErrorEntry, ErrorProfile
from hamilton_venus.error_simulator import Module
from hamilton_venus.error_simulator._generated_errors import VantageChannels1MlError
from hamilton_venus.error_simulator._generated_steps import VantageStep

TIP_POOL = "transfer_tips_1ml"
CHANNELS = [1]
VOLUME_UL = 100.0
LIQUID_CLASS = LIQUID_CLASSES.STAR.SYSTEM.CHANNELS_1000UL.TIP_1000UL.WATER.JET_EMPTY.HIGHVOLUME_WATER_DISPENSEJET_EMPTY

# Straight to on_error below: no automatic recovery. (Excluding the channel would recover the
# command, and VENUS does not offer Abort as a recovery for this error.)
ASK_PROFILE = ErrorProfile(name="ask", default=ErrorEntry(actions=(), allow_operator=True))
WATCHDOG_SECONDS = 60.0


def abort_run(vantage: VantageClient) -> None:
    """Abort the VENUS method, as an operator would."""
    vantage._run(vantage._connected_instrument.venus.abort_method())


def abort_venus(vantage: VantageClient) -> None:
    """Watchdog: a run left waiting on an error would otherwise hang VENUS."""
    print(f"  WATCHDOG: no result after {WATCHDOG_SECONDS:.0f} s, aborting the run")
    abort_run(vantage)


def run_protocol(output: Path) -> None:
    run_log = RunLogConfig(enabled=True, output_dir=str(output))
    clients: list[VantageClient] = []

    def on_error(context: OperatorEscalationContext) -> None:
        print(f"  Error handler: {context.error.code}, aborting the run")
        abort_run(clients[0])

    saved_config: tuple[Path, bytes] | None = None
    try:
        with VantageClient(
            simulate=True, error_profile=ASK_PROFILE, on_operator_error_escalation=on_error, run_log=run_log
        ) as vantage:
            clients.append(vantage)
            config_path = vantage._get_error_simulator().run_info.config_path
            saved_config = (config_path, config_path.read_bytes())

            with vantage.section("Setup"):
                with vantage.section("Initialize"):
                    vantage.instrument_init()
                with vantage.section("Build deck"):
                    # Tracks 1-6 are outside the pipetting arm's reach.
                    vantage.add_carrier(
                        labware_definition=LABWARE.CARRIER.TIP_CAR_480BC, left_track=7, labware_id="tip_carrier"
                    )
                    vantage.add_tip_rack(
                        tip_pool=TIP_POOL,
                        labware_definition=LABWARE.TIP_RACK.TIP_RACK_1000UL,
                        carrier_id="tip_carrier",
                        site="1",
                    )
                    vantage.add_carrier(
                        labware_definition=LABWARE.CARRIER.PLT_CAR_L5_MTP, left_track=13, labware_id="plate_carrier"
                    )
                    for site, plate in (("1", "source_plate"), ("2", "dest_plate")):
                        vantage.add_plate(
                            labware_definition=LABWARE.PLATE.NUN_96_FL,
                            carrier_id="plate_carrier",
                            site=site,
                            plate_id=plate,
                        )
                    vantage.add_liquid_waste(track=35)
                    vantage.tip_pool_initialize_tip_counter(TIP_POOL)
                    vantage.tip_pool_reset_tip_counter(TIP_POOL)

            with vantage.section("Sample Preparation", plate_barcode="P0042"):
                with vantage.section("Lysis & Homogenization"):  # noqa: SIM117
                    with vantage.section("Buffer Addition"):
                        vantage.tip_pickup(channels=CHANNELS, tip_pool=TIP_POOL)
                        with vantage.section("Transfer"):
                            vantage.aspirate(
                                channels=CHANNELS,
                                positions="source_plate@col:1",
                                volumes=VOLUME_UL,
                                liquid_class=LIQUID_CLASS,
                            )
                            vantage.dispense(channels=CHANNELS, positions="dest_plate@col:1", volumes=VOLUME_UL)
                        vantage.tip_eject(channels=CHANNELS)

                with vantage.section("Magnetic Bead Binding"):
                    vantage.simulate_error(
                        Module.CHANNELS_1ML,
                        VantageStep.TIP_PICK_UP,
                        VantageChannels1MlError.TIP_HANDLING_NO_TIP_PICKED_UP,
                        channels=CHANNELS,
                    )
                    watchdog = threading.Timer(WATCHDOG_SECONDS, abort_venus, [vantage])
                    watchdog.start()
                    try:
                        vantage.tip_pickup(channels=CHANNELS, tip_pool=TIP_POOL)
                    finally:
                        watchdog.cancel()
    finally:
        if saved_config is not None:
            path, content = saved_config
            path.write_bytes(content)


def show(node: dict, depth: int = 0) -> None:
    error = node.get("error")
    detail = f"  {error['type']}" if error else ""
    print(f"  {'    ' * depth}{node.get('name') or node.get('command') or 'run'} [{node['status']}]{detail}")
    for child in node.get("children", []):
        show(child, depth + 1)


def find(node: dict, *names: str) -> dict:
    """The section reached by following *names* down from *node*; empty when there is none."""
    for name in names:
        node = next((c for c in node.get("children", []) if c.get("name") == name), {})
    return node


def check(ok: object, text: str) -> bool:
    print(f"  {'PASS' if ok else 'FAIL'}  {text}")
    return bool(ok)


def commands(section: dict) -> list[tuple[str, str]]:
    return [(c["command"], c["status"]) for c in section.get("children", []) if c["type"] == "command"]


def main() -> int:
    output = Path("logs/section_smoke").resolve() / f"vantage_{datetime.now():%Y%m%d_%H%M%S}"
    raised: VenusError | None = None
    try:
        run_protocol(output)
    except VenusError as exc:
        raised = exc
        print(f"Raised: {type(exc).__name__}: {exc}")

    (path,) = output.glob("*_SdkRunLog.json")
    log = json.loads(path.read_text(encoding="utf-8"))
    tree = build_section_tree(log)
    (output / "section_tree.txt").write_text(json.dumps(tree, indent=2), encoding="utf-8")
    show(tree)

    prep = find(tree, "Sample Preparation")
    buffer = find(prep, "Lysis & Homogenization", "Buffer Addition")
    transfer = find(buffer, "Transfer")
    binding = find(prep, "Magnetic Bead Binding")
    error = binding.get("error") or {}
    ends = [e["sequence"] for e in log["log"] if e["type"] == "section_end"]
    injected = [e for e in log["log"] if e["type"] == "instrument_error"]
    sections = [find(tree, "Setup"), prep, buffer, transfer, binding]
    common = {"type", "section_id", "name", "status", "start_time", "end_time", "duration_seconds", "children"}
    results = [
        check(raised is not None, "the error reached the script"),
        check(injected, "VENUS reported an instrument error"),
        check(any("08/75" in json.dumps(e["payload"]) for e in injected), "it is the injected one (08/75, no tip)"),
        check(injected and injected[0]["sequence"] < ends[-2], "it happened inside 'Magnetic Bead Binding'"),
        check(tree["status"] == "failed", "the run is 'failed'"),
        check(prep.get("status") == "failed", "'Sample Preparation' is 'failed'"),
        check(binding.get("status") == "failed", "'Magnetic Bead Binding' is 'failed'"),
        check(raised and error.get("type") == type(raised).__name__, "it has the exception type"),
        check(
            any(Path(__file__).name in frame for frame in error.get("traceback") or []),
            "it has the traceback",
        ),
        check(any("tipPickup" in c for c, _ in commands(binding)), "it contains the tip pickup that failed"),
        check(find(tree, "Setup").get("status") == "completed", "'Setup' is 'completed'"),
        check(find(prep, "Lysis & Homogenization").get("status") == "completed", "'Lysis' is 'completed'"),
        check(
            {("channels.1mL.aspirate", "completed"), ("channels.1mL.dispense", "completed")} <= set(commands(transfer)),
            "'Transfer', four levels deep, contains its aspirate and dispense",
        ),
        check(all(common <= s.keys() for s in sections), "every level has the same fields"),
    ]
    print(f"\n{sum(results)} of {len(results)} checks passed.\nRun log: {path}\nTree:    {output / 'section_tree.txt'}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
