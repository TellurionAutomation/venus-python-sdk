"""Split a script into named sections in the run log, then print the section tree.

``vantage.section(name)`` marks a part of the script. Sections nest, take optional
details as keyword arguments (stored as the section's metadata), and work as a
``with`` block or as a decorator. Each one records whether it completed or failed,
how long it took and, on failure, the error and traceback.

Where they show up:

- The Log Viewer's Trace: a collapsible ``▼ name`` header per section, with its status
  and duration, and every line inside it indented. Its Commands tab groups the commands
  by section.
- The Script Manager's Terminal Trace while the script runs, as plain Info lines
  (``Section started: ...`` / ``Section completed: ...``).
- ``build_section_tree(log)``: the sections, and the SDK commands sent in each, as
  nested JSON. This script prints it at the end.

Mixing is done by the aspirate and dispense steps themselves (``mix_cycles`` /
``mix_volume`` in their settings), not by extra aspirate/dispense calls: a mix on aspirate
runs before the aspirate (pre-mix), a mix on dispense after the dispense (post-mix),
without moving the channels away in between. A mix on its own is an aspirate of 0 uL
with mix settings.

Runs in simulation. See ``docs/examples/advanced/run_log.md`` (Sections) for the reference.
"""

from __future__ import annotations

import json
from pathlib import Path

from hamilton_venus import VantageClient, build_section_tree
from hamilton_venus.catalog import LABWARE, LIQUID_CLASSES
from hamilton_venus.config import RunLogConfig
from hamilton_venus.models import AspirateSettings, DispenseSettings

OUTPUT_DIR = Path(__file__).parent.parent / "run_logs"  # example_scripts/run_logs

TIP_CARRIER = LABWARE.CARRIER.TIP_CAR_480BC
TIP_RACK = LABWARE.TIP_RACK.TIP_RACK_300UL
PLATE_CARRIER = LABWARE.CARRIER.PLT_CAR_L5MD
PLATE = LABWARE.PLATE.COS_96_DW_1ML
# Surface Empty: the dispense ends in the liquid, so the post-mix can follow it.
WATER = LIQUID_CLASSES.VANTAGE.STANDARDVOLUME_WATER_DISPENSESURFACE_EMPTY
TIP_POOL = "300uLTips"
CHANNELS = [1, 2, 3, 4, 5, 6, 7, 8]

# Mix 3 times with 150 uL: before the aspirate (pre-mix) and after the dispense (post-mix).
PRE_MIX = AspirateSettings(mix_cycles=3, mix_volume=150.0)
POST_MIX = DispenseSettings(mix_cycles=3, mix_volume=150.0)

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

with VantageClient(simulate=True, run_log=RunLogConfig(enabled=True, output_dir=str(OUTPUT_DIR))) as vantage:

    # Where this run's log really goes: the Script Manager sends every run log to its own
    # folder, whatever the script asks for.
    log_dir = Path(getattr(getattr(vantage, "_run_log", None), "output_dir", OUTPUT_DIR))
    existing = {p.name for p in log_dir.glob("*_SdkRunLog.json")}

    # As a decorator: every call of the function is recorded as its own "Mix" section.
    # A mix on its own is one aspirate of 0 uL with mix settings.
    @vantage.section("Mix")
    def mix(column: int) -> None:
        vantage.aspirate(
            channels=CHANNELS, positions=f"Plate1@col:{column}", volumes=0.0, liquid_class=WATER, settings=PRE_MIX
        )

    with vantage.section("Setup"):
        vantage.add_carrier(labware_definition=TIP_CARRIER, left_track=10, labware_id="TipCarrier")
        vantage.add_tip_rack(labware_definition=TIP_RACK, carrier_id="TipCarrier", site="1", tip_pool=TIP_POOL)
        vantage.add_carrier(labware_definition=PLATE_CARRIER, left_track=19, labware_id="PlateCarrier")
        vantage.add_plate(labware_definition=PLATE, carrier_id="PlateCarrier", site="1", plate_id="Plate1")
        vantage.instrument_init()
        if vantage.simulate:
            vantage.tip_pool_reset_tip_counter(tip_pool=TIP_POOL)
        else:
            vantage.tip_pool_show_tip_counter(tip_pool=TIP_POOL)

    # Keyword arguments are stored with the section; sections nest to any depth.
    with vantage.section("Transfer", source="Plate1@col:1", target="Plate1@col:2"):
        vantage.tip_pickup(channels=CHANNELS, tip_pool=TIP_POOL)
        with vantage.section("Move liquid"):
            # Mixes column 1 before aspirating, and column 2 after dispensing.
            vantage.aspirate(
                channels=CHANNELS, positions="Plate1@col:1", volumes=200.0, liquid_class=WATER, settings=PRE_MIX
            )
            vantage.dispense(channels=CHANNELS, positions="Plate1@col:2", volumes=200.0, settings=POST_MIX)
        # Mix both columns once more, e.g. before a later step.
        mix(1)
        mix(2)
        vantage.tip_eject(channels=CHANNELS)

# --- The finished run log, as a section tree ----------------------------------

new_logs = [p for p in log_dir.glob("*_SdkRunLog.json") if p.name not in existing]
if not new_logs:
    raise SystemExit(f"No new *_SdkRunLog.json was written to {log_dir}.")
log_path = max(new_logs, key=lambda p: p.stat().st_mtime)
tree = build_section_tree(json.loads(log_path.read_text(encoding="utf-8")))


def show(node: dict, depth: int = 0) -> None:
    indent = "    " * max(depth - 1, 0)  # depth 0 is the run itself, which isn't printed
    if node.get("type") == "command":
        print(f"{indent}- {node.get('command')}")
        return
    if depth:
        details = f"  {node['metadata']}" if node.get("metadata") else ""
        print(f"{indent}{node['name']} [{node['status']}, {node.get('duration_seconds')} s]{details}")
    for child in node.get("children", []):
        show(child, depth + 1)


print(f"Run log: {log_path}")
show(tree)
