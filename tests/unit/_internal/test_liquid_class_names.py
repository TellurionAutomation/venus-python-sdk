"""Unit tests for finding liquid class names in command parameters."""

from __future__ import annotations

from hamilton_venus._internal._liquid_class_names import liquid_class_names, liquid_class_names_in


class TestNames:
    def test_flattens_names_and_per_channel_lists(self):
        assert liquid_class_names("A") == ["A"]
        assert liquid_class_names(["A", ["B", ""], None]) == ["A", "B"]
        assert liquid_class_names(None) == []

    def test_finds_liquid_class_values_at_any_depth(self):
        params = {"liquidClass": ["A", "B"], "steps": [{"liquidClass": "C"}], "names": ["not-a-liquid-class"]}
        assert liquid_class_names_in(params) == ["A", "B", "C"]
        assert liquid_class_names_in({"channels": [1, 2]}) == []
