"""Install the optional SDK tools from the ``tools`` release asset (``--install-tools``).

The asset is extracted into the download cache and used in place: the desktop apps
(SDK Studio, Dialog Designer, Log Viewer, ...) run from there, and the SDK-only Python
packages in its ``wheels`` folder are pip-installed into the current environment. Their
third-party dependencies still come from PyPI.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger("venus_setup")

WHEELS_DIR = "wheels"


def bundled_wheels(tools_dir: Path) -> list[Path]:
    return sorted((tools_dir / WHEELS_DIR).glob("*.whl"))


def pip_install_command(tools_dir: Path, wheels: list[Path], *, offline: bool) -> list[str]:
    cmd = [sys.executable, "-m", "pip", "install", "--find-links", str(tools_dir / WHEELS_DIR)]
    if offline:
        cmd.append("--no-index")
    return cmd + [str(w) for w in wheels]


def install_tools(tools_dir: Path, *, offline: bool = False, dry_run: bool = False) -> int:
    """Pip-install the bundled wheels and report where the desktop apps are; return an exit code."""
    wheels = bundled_wheels(tools_dir)
    if not wheels:
        logger.error("No wheels found in %s; the tools asset looks incomplete.", tools_dir / WHEELS_DIR)
        return 1
    cmd = pip_install_command(tools_dir, wheels, offline=offline)
    if dry_run:
        logger.info("[DRY-RUN] Would run: %s", subprocess.list2cmdline(cmd))
    else:
        logger.info("Installing SDK tool packages: %s", ", ".join(w.name for w in wheels))
        result = subprocess.run(cmd, check=False)
        if result.returncode != 0:
            logger.error("pip install of the SDK tool packages failed with exit code %d", result.returncode)
            return result.returncode
    logger.info("SDK desktop tools are in %s", tools_dir)
    logger.info("Set HAMILTON_VENUS_ROOT=%s so exported dialogs find the Dialog Designer runtime.", tools_dir.parent)
    return 0
