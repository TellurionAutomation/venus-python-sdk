"""The stateless normalize_positions MCP tool."""

from __future__ import annotations

import unittest

from hamilton_venus_mcp import server


class NormalizePositionsToolTests(unittest.TestCase):
    def test_rectangle_on_default_96_grid(self) -> None:
        result = server.normalize_positions("Plate1@A1:B2")
        self.assertEqual(result["count"], 4)
        self.assertEqual([p["well"] for p in result["positions"]], ["A1", "B1", "A2", "B2"])
        self.assertTrue(all(p["labware"] == "Plate1" for p in result["positions"]))

    def test_per_labware_layout_for_384(self) -> None:
        result = server.normalize_positions("P@col:2", labware_layouts={"P": {"rows": 16, "cols": 24}})
        self.assertEqual(result["count"], 16)

    def test_total_wells_cap_and_row_order(self) -> None:
        result = server.normalize_positions("P@all", well_order="row-asc", total_wells=3)
        self.assertEqual([p["well"] for p in result["positions"]], ["A1", "A2", "A3"])

    def test_bad_well_order(self) -> None:
        with self.assertRaises(ValueError):
            server.normalize_positions("P@A1", well_order="sideways")


if __name__ == "__main__":
    unittest.main()
