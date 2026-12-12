"""Fails unless line and branch coverage each meet their own minimum.

pytest-cov's ``--cov-fail-under`` checks one combined number, so the two limits are checked here from coverage's
JSON report. Run from the package directory (CI uses the same commands)::

    pytest
    python tools/coverage_gate.py

``pytest`` writes the report named by ``[tool.coverage.json]`` in pyproject.toml, which is also the gate's default.
The planner conftest deletes the old report when a session starts, so a run that wrote none cannot pass. Pass another
report path as the first argument if needed. Percentages are compared exactly and displayed truncated, never rounded.
Prints one line, ``COVERAGE: PASS ...``, ``COVERAGE: FAIL ...`` or ``COVERAGE: ERROR ...``.

Exit codes: 0 pass, 1 below a minimum, 2 report missing, malformed or empty.
"""

import argparse
import json
import math
import sys
import tomllib
from fractions import Fraction
from pathlib import Path

MIN_LINE_PERCENT = "95"
MIN_BRANCH_PERCENT = "85"
PACKAGE_DIR = Path(__file__).resolve().parent.parent


def default_report() -> Path:
    """Returns the JSON report path configured under ``[tool.coverage.json]`` in pyproject.toml."""
    config = tomllib.loads((PACKAGE_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    output: str = config["tool"]["coverage"]["json"]["output"]
    return PACKAGE_DIR / output


def _minimum(text: str) -> Fraction:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if math.isnan(value) or not 0 <= value <= 100:
        raise argparse.ArgumentTypeError(f"must be between 0 and 100: {text!r}")
    return Fraction(text)


def _count(totals: dict[str, object], key: str) -> int:
    value = totals[key]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{key} must be a non-negative integer, got {value!r}")
    return value


def _meets(covered: int, total: int, minimum: Fraction) -> bool:
    return covered * 100 >= minimum * total


def _truncated_percent(covered: int, total: int) -> str:
    tenths = 1000 if total == 0 else covered * 1000 // total
    return f"{tenths // 10}.{tenths % 10}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check line and branch coverage minimums separately.")
    parser.add_argument("report", nargs="?", type=Path, help="coverage JSON report (default: from pyproject.toml)")
    parser.add_argument("--min-line", type=_minimum, default=_minimum(MIN_LINE_PERCENT))
    parser.add_argument("--min-branch", type=_minimum, default=_minimum(MIN_BRANCH_PERCENT))
    args = parser.parse_args(argv)
    report: Path = args.report or default_report()

    try:
        totals = json.loads(report.read_text(encoding="utf-8"))["totals"]
        counts = {
            key: _count(totals, key) for key in ("covered_lines", "num_statements", "covered_branches", "num_branches")
        }
        if counts["covered_lines"] > counts["num_statements"] or counts["covered_branches"] > counts["num_branches"]:
            raise ValueError("covered count exceeds total")
    except OSError as exc:
        print(f"COVERAGE: ERROR cannot read {report}: {exc.strerror or exc}")
        return 2
    except (ValueError, KeyError, TypeError) as exc:
        print(f"COVERAGE: ERROR malformed report {report}: {exc!r} (was it written with --cov-branch?)")
        return 2
    if counts["num_statements"] == 0:
        print(f"COVERAGE: ERROR nothing measured in {report} (0 statements; is --cov pointed at the right package?)")
        return 2

    checks = (
        ("line", counts["covered_lines"], counts["num_statements"], args.min_line),
        ("branch", counts["covered_branches"], counts["num_branches"], args.min_branch),
    )
    short = [name for name, covered, total, minimum in checks if not _meets(covered, total, minimum)]
    verdict = " ".join(
        f"{name} {_truncated_percent(covered, total)}% (min {float(minimum):g})"
        for name, covered, total, minimum in checks
    )
    if short:
        print(f"COVERAGE: FAIL {verdict}; short: {', '.join(short)}")
        return 1
    print(f"COVERAGE: PASS {verdict}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
