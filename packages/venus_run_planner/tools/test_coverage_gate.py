"""Checks for coverage_gate.py."""

import json
from pathlib import Path

import coverage_gate
import pytest


def _report(tmp_path: Path, lines: tuple[int, int], branches: tuple[int, int]) -> Path:
    path = tmp_path / "report.json"
    totals = {
        "covered_lines": lines[0],
        "num_statements": lines[1],
        "covered_branches": branches[0],
        "num_branches": branches[1],
    }
    path.write_text(json.dumps({"totals": totals}), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("lines", "branches", "code", "text"),
    [
        ((952, 1000), (907, 1000), 0, "COVERAGE: PASS line 95.2% (min 95) branch 90.7% (min 85)"),
        ((950, 1000), (850, 1000), 0, "COVERAGE: PASS line 95.0% (min 95) branch 85.0% (min 85)"),
        ((9496, 10000), (900, 1000), 1, "COVERAGE: FAIL line 94.9% (min 95) branch 90.0% (min 85); short: line"),
        ((960, 1000), (8496, 10000), 1, "COVERAGE: FAIL line 96.0% (min 95) branch 84.9% (min 85); short: branch"),
        ((940, 1000), (900, 1000), 1, "short: line"),
        ((900, 1000), (800, 1000), 1, "short: line, branch"),
        ((1000, 1000), (0, 0), 0, "COVERAGE: PASS line 100.0% (min 95) branch 100.0% (min 85)"),
    ],
)
def test_thresholds(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    lines: tuple[int, int],
    branches: tuple[int, int],
    code: int,
    text: str,
) -> None:
    assert coverage_gate.main([str(_report(tmp_path, lines, branches))]) == code
    out = capsys.readouterr().out
    assert text in out
    assert out.count("\n") == 1


def test_custom_minimums(tmp_path: Path) -> None:
    report = str(_report(tmp_path, (90, 100), (50, 100)))
    assert coverage_gate.main([report, "--min-line", "90", "--min-branch", "50"]) == 0
    assert coverage_gate.main([report, "--min-line", "90.1", "--min-branch", "50"]) == 1


def test_nothing_measured(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert coverage_gate.main([str(_report(tmp_path, (0, 0), (0, 0)))]) == 2
    assert "nothing measured" in capsys.readouterr().out


def test_missing_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert coverage_gate.main([str(tmp_path / "nope.json")]) == 2
    assert "cannot read" in capsys.readouterr().out


def test_malformed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "bad.json"
    path.write_text('{"totals": {"covered_lines": 1}}', encoding="utf-8")
    assert coverage_gate.main([str(path)]) == 2
    assert "malformed" in capsys.readouterr().out


@pytest.mark.parametrize(("lines", "branches"), [((11, 10), (5, 10)), ((10, 10), (11, 10)), ((-1, 10), (5, 10))])
def test_impossible_counts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], lines: tuple[int, int], branches: tuple[int, int]
) -> None:
    assert coverage_gate.main([str(_report(tmp_path, lines, branches))]) == 2
    assert "malformed" in capsys.readouterr().out


@pytest.mark.parametrize("option", ["--min-line", "--min-branch"])
@pytest.mark.parametrize("value", ["nan", "-1", "100.1", "inf", "abc"])
def test_rejects_bad_minimum(tmp_path: Path, option: str, value: str) -> None:
    with pytest.raises(SystemExit) as exc:
        coverage_gate.main([str(_report(tmp_path, (10, 10), (10, 10))), option, value])
    assert exc.value.code == 2


def test_default_report_comes_from_pyproject() -> None:
    assert coverage_gate.default_report() == coverage_gate.PACKAGE_DIR / ".coverage.json"
