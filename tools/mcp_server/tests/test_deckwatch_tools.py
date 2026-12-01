"""The spoke's session-free DeckWatch tools: a status probe and camera stills for apps."""

from __future__ import annotations

import asyncio
import base64
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import hamilton_venus_mcp.server as srv


class DeckWatchStatusTests(unittest.TestCase):
    def test_reports_what_the_sdk_probe_found(self) -> None:
        found = {"enabled": True, "configured": True, "cameras": [{"id": "c1", "name": "LHS", "selected": True}]}
        with patch("hamilton_venus.deckwatch_setup.deckwatch_status", return_value=found) as probe, \
                patch.object(srv, "_session", SimpleNamespace()):  # no .star: no session
            result = asyncio.run(srv.deckwatch_status())
        self.assertEqual(result, found)
        self.assertIsNone(probe.call_args.args[1])  # no session: the machine's selection applies

    def test_uses_the_session_selection_when_a_session_is_open(self) -> None:
        picked: list = []

        class _Star:
            def _deckwatch_selection(self, cameras):
                picked.append(cameras)
                return "session", cameras[:1], []

        def fake_probe(config, selector):
            return {"enabled": True, "configured": True, "cameras": selector(["a", "b"])}

        with patch("hamilton_venus.deckwatch_setup.deckwatch_status", side_effect=fake_probe), \
                patch.object(srv, "_session", SimpleNamespace(star=_Star())):
            result = asyncio.run(srv.deckwatch_status())
        self.assertEqual(result["cameras"], ["a"])
        self.assertEqual(picked, [["a", "b"]])

    def test_a_pc_without_deckwatch_is_not_configured(self) -> None:
        none = {"enabled": False, "cameras": [], "configured": False}
        with patch("hamilton_venus.deckwatch_setup.deckwatch_status", return_value=none), \
                patch.object(srv, "_session", SimpleNamespace()):
            self.assertFalse(asyncio.run(srv.deckwatch_status())["configured"])


class DeckWatchSnapshotTests(unittest.TestCase):
    def test_returns_the_image_base64_encoded(self) -> None:
        with patch("hamilton_venus.deckwatch_setup.deckwatch_snapshot", return_value=(b"\xff\xd8jpeg", "image/jpeg")):
            result = asyncio.run(srv.deckwatch_snapshot("c1"))
        self.assertEqual(result["cameraId"], "c1")
        self.assertEqual(result["contentType"], "image/jpeg")
        self.assertEqual(base64.b64decode(result["imageBase64"]), b"\xff\xd8jpeg")

    def test_a_camera_that_cannot_be_reached_is_an_error(self) -> None:
        with patch("hamilton_venus.deckwatch_setup.deckwatch_snapshot", side_effect=RuntimeError("no camera")):
            with self.assertRaises(RuntimeError):
                asyncio.run(srv.deckwatch_snapshot("c1"))

    def test_the_tools_are_registered(self) -> None:
        names = {tool.name for tool in asyncio.run(srv.mcp.list_tools())}
        self.assertIn("deckwatch_status", names)
        self.assertIn("deckwatch_snapshot", names)


if __name__ == "__main__":
    unittest.main()
