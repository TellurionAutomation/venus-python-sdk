"""Gripper clearance from a deck layout, and the advice given with a failed command."""

from __future__ import annotations

import unittest
from typing import Any
from unittest import mock

from hamilton_venus_mcp import error_advice, simulation_steps
from hamilton_venus_mcp import server as srv
from hamilton_venus_mcp import transport_clearance as tc


def _definition(fields: dict[str, Any]) -> dict[str, Any]:
    return {"dataDefs": [{"fields": fields}]}


def _layout(tall_x: float, *, portrait: bool = False, tall_dz: float = 130.0, angle: int = 0) -> dict[str, Any]:
    """A plate carrier at x=370 holding a short plate in its site 1 (site 2 free), and a tall
    empty carrier whose left edge is at *tall_x*."""
    plate = {"Dx": 86, "Dy": 127} if portrait else {"Dx": 127, "Dy": 86}
    x = (135 - plate["Dx"]) / 2  # centred on the carrier
    sites = [{"Id": 1, "X": x, "Y": 393, "Z": 81.77, **plate}, {"Id": 2, "X": x, "Y": 200, "Z": 81.77, **plate}]

    def placed(name: str, x: float, y: float, z: float) -> dict[str, Any]:
        return {"Id": name, "ZTrans": z, "TForm": [{}, {}, {"X": x, "Y": y}]}

    mtp = {**placed("mtp", 388, 530, 181.77), "Angle": angle or (90 if portrait else 0)}
    return {
        "Layout": _definition({"Labware": [placed("platecar", 370, 63, 100), placed("tallcar", tall_x, 63, 100),
                                           mtp]}),
        "Carriers": {"platecar": _definition({"Dim.Dx": 135, "Dim.Dy": 497, "Dim.Dz": 91.57, "Site": sites}),
                     "tallcar": _definition({"Dim.Dx": 135, "Dim.Dy": 497, "Dim.Dz": tall_dz, "Site": []})},
        "CarrierTracking": {
            "platecar": {"portrait": portrait, "1": {"labware": [{"ID": "mtp", "height": 14.5}]}, "2": {"labware": []}},
            "tallcar": {"portrait": False},
        },
    }


def _check(layout: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    return tc.check(layout, "mtp", 8.0, **{"grip_width": 80.0, **kwargs})


def _clear_grips(result: dict[str, Any]) -> set[tuple[str, str]]:
    return {(o["grip"], o["facing"]) for o in result["safe_options"]}


class ClearanceTests(unittest.TestCase):
    def test_tall_carrier_beside_the_plate_on_the_left(self) -> None:
        layout = _layout(370 - 135)
        self.assertTrue(_check(layout)["safe"])
        wrong_way = _check(layout, grip_inverse=True)
        self.assertEqual({(c["item"], c["side"], c["part"]) for c in wrong_way["conflicts"]},
                         {("tallcar", "left", "wrist")})
        wide = _check(layout, grip_width=124.0)
        self.assertIn(("tallcar", "left", "fingers"), {(c["item"], c["side"], c["part"]) for c in wide["conflicts"]})
        self.assertEqual(_clear_grips(wide), {("narrow", "left")})

    def test_the_wrist_reaches_three_tracks(self) -> None:
        right_edge = 370 + 135
        for tracks, safe in ((1, False), (3, True), (4, True)):
            result = _check(_layout(right_edge + tracks * tc.TRACK_MM))
            self.assertEqual(result["safe"], safe, tracks)
        self.assertFalse(_check(_layout(right_edge + 2.9 * tc.TRACK_MM))["safe"])

    def test_a_low_neighbour_is_not_in_the_way(self) -> None:
        self.assertTrue(_check(_layout(370 - 135, tall_dz=91.57), grip_inverse=True)["safe"])

    def test_portrait_carriers_turn_the_grip(self) -> None:
        layout = _layout(370 - 135, portrait=True)
        # The narrow grip's wrist is now in front or behind, so the carrier beside is clear of it ...
        self.assertTrue(_check(layout)["safe"])
        self.assertTrue(_check(layout, grip_inverse=True)["safe"])
        # ... and the wide grip's wrist is left or right.
        self.assertIn(("wide", "left"), _clear_grips(_check(layout)))
        self.assertNotIn(("wide", "right"), _clear_grips(_check(layout)))  # wrist on the left

    def test_the_grip_turns_with_the_plate(self) -> None:
        layout = _layout(370 - 135, angle=180)
        # "Facing left" on a plate turned round is the deck's right: the wrist swings to the left.
        self.assertFalse(_check(layout)["safe"])
        self.assertTrue(_check(layout, grip_inverse=True)["safe"])
        self.assertEqual([(o["facing"], o["grip_inverse"]) for o in _check(layout)["safe_options"]], [("left", True)])
        # Moving along the same carrier turns nothing, so the destination is checked the same way.
        self.assertTrue(_check(layout, grip_inverse=True, carrier="platecar", site="2")["safe"])

    def test_error_text_is_the_instruments_own_words(self) -> None:
        raw = ("Command failed: returnParameters={'message': 'An error occurred.\\n\\nThe error description is:"
               "\\nStep canceled.\\r\\n([R0: Gripper drive, Gripped object lost.])\\n(0x28 - 0x1)\\n'}")
        self.assertEqual(error_advice.readable(raw), "[R0: Gripper drive, Gripped object lost.]")

    def test_unknown_width_checks_both_grips(self) -> None:
        result = _check(_layout(370 - 135), grip_width=None)
        self.assertFalse(result["safe"])
        self.assertIn("grip_inverse=false", result["message"])

    def test_core_grips_are_not_checked(self) -> None:
        self.assertNotIn("core_transport", srv._CLEARANCE_COMMANDS)

    def test_labware_not_on_a_site_is_not_checked(self) -> None:
        self.assertFalse(tc.check(_layout(235), "nothing", 8.0)["checked"])


class EnforcementTests(unittest.IsolatedAsyncioTestCase):
    async def _call(self, name: str, kwargs: dict[str, Any], **extra: Any) -> Any:
        star = mock.Mock()
        star.deck_get_current_layout.return_value = _layout(370 - 135)
        sent = mock.AsyncMock(return_value={"command": name, "status": "success"})
        with mock.patch.object(srv, "_prepare_sdk_command", lambda n, k: (None, dict(k or {}))), \
                mock.patch.object(srv, "_active_star", lambda: star), \
                mock.patch.object(srv, "_dispatch_sdk_command", sent), \
                mock.patch.object(srv, "_ensure_status_watcher", lambda: None), \
                mock.patch.object(srv._status_light, "running", mock.AsyncMock()), \
                mock.patch.object(srv._status_light, "schedule_idle", lambda: None):
            srv._run_control.reset()
            return await srv.call_sdk_command(name, kwargs, **extra)

    async def test_a_move_that_would_hit_is_refused_unless_overridden(self) -> None:
        kwargs = {"labware_name": "mtp", "grip_height_above_bottom": 8.0, "grip_width": 80.0,
                  "grip_inverse": True}
        with self.assertRaisesRegex(ValueError, "tallcar on the left"):
            await self._call("iswap_get_labware", kwargs)
        result = await self._call("iswap_get_labware", kwargs, ignore_clearance_warning=True)
        self.assertEqual(result["status"], "success")
        self.assertIn("tallcar", result["clearance_warning"])


class RecheckTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_deck_change_withdraws_an_earlier_safe_answer(self) -> None:
        # Asked while nothing was beside the plate carrier, then a carrier goes one track to its right.
        star = mock.Mock()
        star.deck_get_current_layout.return_value = _layout(370 + 135 + 4 * tc.TRACK_MM)
        sent = mock.AsyncMock(return_value={"command": "add_carrier", "status": "success"})
        with mock.patch.object(srv, "_prepare_sdk_command", lambda n, k: (None, dict(k or {}))), \
                mock.patch.object(srv, "_active_star", lambda: star), \
                mock.patch.object(srv, "_dispatch_sdk_command", sent), \
                mock.patch.object(srv.deck_tracks, "check", lambda n, k: (None, None)), \
                mock.patch.object(srv, "_ensure_status_watcher", lambda: None), \
                mock.patch.object(srv._status_light, "running", mock.AsyncMock()), \
                mock.patch.object(srv._status_light, "schedule_idle", lambda: None), \
                mock.patch.dict(srv._clearance_plans, clear=True):
            srv._run_control.reset()
            self.assertTrue((await srv.check_transport_clearance("mtp", 8.0, grip_width=80.0))["safe"])
            unchanged = await srv.call_sdk_command("add_carrier", {})
            self.assertNotIn("clearance_warning", unchanged)

            star.deck_get_current_layout.return_value = _layout(370 + 135 + tc.TRACK_MM)
            sent.return_value = {"command": "add_carrier", "status": "success"}
            changed = await srv.call_sdk_command("add_carrier", {})
            self.assertIn("no longer holds", changed["clearance_warning"])
            self.assertIn("tallcar on the right", changed["clearance_warning"])


    async def test_a_put_forgets_the_plan_for_the_plate_it_put_down(self) -> None:
        star = mock.Mock()
        star.deck_get_current_layout.return_value = _layout(370 + 135 + 4 * tc.TRACK_MM)
        sent = mock.AsyncMock(side_effect=lambda name, kwargs: {"command": name, "status": "success"})
        with mock.patch.object(srv, "_prepare_sdk_command", lambda n, k: (None, dict(k or {}))), \
                mock.patch.object(srv, "_active_star", lambda: star), \
                mock.patch.object(srv, "_dispatch_sdk_command", sent), \
                mock.patch.object(srv.deck_tracks, "check", lambda n, k: (None, None)), \
                mock.patch.object(srv, "_ensure_status_watcher", lambda: None), \
                mock.patch.object(srv._status_light, "running", mock.AsyncMock()), \
                mock.patch.object(srv._status_light, "schedule_idle", lambda: None), \
                mock.patch.object(srv, "_held_grip", None), \
                mock.patch.dict(srv._clearance_plans, clear=True):
            srv._run_control.reset()
            grip = {"labware_name": "mtp", "grip_height_above_bottom": 8.0, "grip_width": 80.0}
            await srv.call_sdk_command("iswap_get_labware", grip)
            # Checked again while the plate is held, before it is put down.
            await srv.check_transport_clearance("mtp", 8.0, grip_width=80.0)
            self.assertIn("mtp", srv._clearance_plans)
            await srv.call_sdk_command("iswap_put_labware", {"carrier": "car", "site": "1"})
            self.assertNotIn("mtp", srv._clearance_plans)

            star.deck_get_current_layout.return_value = _layout(370 + 135 + tc.TRACK_MM)
            later = await srv.call_sdk_command("add_carrier", {})
            self.assertNotIn("clearance_warning", later)

class SimulatedErrorTests(unittest.TestCase):
    STEPS = ["Initialize", "Park", "Get Plate", "Place Plate", "Move Plate"]
    ERRORS = ["Z drive: Step lost.", "Z drive: Position not reachable."]

    def test_the_step_comes_from_the_command(self) -> None:
        self.assertEqual(simulation_steps.choose_step("iswap_transport", None, self.STEPS), "Get Plate")
        self.assertEqual(simulation_steps.choose_step("iswap_transport", "place plate", self.STEPS), "Place Plate")
        with self.assertRaisesRegex(ValueError, "never sends 'Move Plate'"):
            simulation_steps.choose_step("iswap_transport", "Move Plate", self.STEPS)
        with self.assertRaisesRegex(ValueError, "Give the step"):
            simulation_steps.choose_step("unheard_of", None, self.STEPS)

    def test_error_text_must_be_the_constant(self) -> None:
        self.assertEqual(simulation_steps.choose_error("Z drive: Step lost", self.ERRORS), self.ERRORS[0])
        self.assertEqual(simulation_steps.choose_error("1.Z drive: Step lost;2.Z drive: Position not reachable",
                                                       self.ERRORS), f"1.{self.ERRORS[0]};2.{self.ERRORS[1]}")
        with self.assertRaisesRegex(ValueError, "Use one of these exactly"):
            simulation_steps.choose_error("Z stall", self.ERRORS)

    def test_mapped_commands_exist(self) -> None:
        for name in simulation_steps.COMMAND_STEPS:
            self.assertTrue(any(name in catalog for catalog in srv.CATALOG_BY_INSTRUMENT.values()), name)


class HardwareOnlyTests(unittest.IsolatedAsyncioTestCase):
    def test_which_commands_are_hardware(self) -> None:
        for name in ("add_carrier", "add_plate", "tip_pool_reset_tip_counter", "get_added_carriers"):
            self.assertFalse(error_advice.is_hardware_command(name), name)
        for name in ("aspirate", "tip_pickup", "iswap_transport", "autoload_load_carrier_by_track", "iswap_get_labware", "unheard_of"):
            self.assertTrue(error_advice.is_hardware_command(name), name)

    async def test_a_failed_layout_command_is_not_held(self) -> None:
        run_control = srv.RunControl()
        run_control.reset(hold_on_error=True)

        async def execute(name: str, kwargs: dict[str, Any]) -> dict[str, Any]:
            return {"command": name, "status": "error", "error_type": "VenusCommandFailedError", "hardware": False}

        result = await run_control.submit("add_carrier", {}, execute)
        self.assertEqual((result["status"], run_control.state), ("error", "running"))

    def test_a_labware_constant_becomes_its_name(self) -> None:
        resolved = srv.resolve_labware_constants("add_carrier", {"labware_definition": "LABWARE.CARRIER.TIP_CAR_480BC"})
        self.assertEqual(resolved, {"labware_definition": "TIP_CAR_480BC"})
        with self.assertRaisesRegex(ValueError, "no such labware"):
            srv.resolve_labware_constants("add_carrier", {"labware_definition": "LABWARE.CARRIER.NOPE"})


class AdviceTests(unittest.TestCase):
    def test_transport_step_loss_suggests_cancel_and_asks_about_tall_labware(self) -> None:
        advice = error_advice.advise("iswap_get_labware", "VenusCommandFailedError", "Z-drive: step lost")
        self.assertEqual(advice["suggested_action"], "cancel")
        self.assertIn("tall labware", " ".join(advice["ask_user"]))
        self.assertEqual(advice["options"][0]["tool"], "release_command_hold")

    def test_an_abort_cannot_be_retried(self) -> None:
        advice = error_advice.advise("aspirate", "VenusCommandAbortedError", "aborted")
        self.assertEqual([o["id"] for o in advice["options"]], ["restart"])


if __name__ == "__main__":
    unittest.main()
