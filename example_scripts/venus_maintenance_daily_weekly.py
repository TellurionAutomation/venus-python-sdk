"""VENUS daily / weekly maintenance: check the status, run it, check the result (STAR and Vantage).

Maintenance of the instrument itself is run by VENUS, not by a ``StarClient`` / ``VantageClient``.
``VenusMaintenanceClient`` talks straight to the VENUS WebAPI, so it is the same client for a STAR
and a Vantage (VENUS picks the right maintenance method for the instrument it is connected to) and
it never starts a session. It is **live only**: there is no simulation.

Rules to know before running it:

  * ``venus_maintenance_get_procedures`` (the status) can be called at any time, with or without a
    session.
  * ``venus_maintenance_run_daily`` / ``venus_maintenance_run_weekly`` need VENUS **idle**: no
    session open and no method loaded or running. A ``StarClient`` / ``VantageClient`` starts a
    VENUS method of its own, so end that session first (leave its ``with`` block) and run the
    maintenance before you open the next one.
  * The run moves the instrument and blocks until the maintenance method ends. The maintenance
    method shows VENUS dialogs that a person must answer, so there is no timeout unless you pass
    ``timeout_s``. Stay at the instrument.
  * The run switches VENUS's system-wide simulation off for the run and puts the setting back.
  * Whether a maintenance is needed comes from the same status call: it is needed when the status
    is ``EXPIRED`` or ``FAILED`` and the severity is ``warning`` or ``mandatory`` (an ``optional``
    one is not required). See ``needs_maintenance``.

Run from the SDK folder. With no options it only reads the status, which moves nothing:

  python example_scripts\\venus_maintenance_daily_weekly.py                          status only
  python example_scripts\\venus_maintenance_daily_weekly.py --run daily              run daily
  python example_scripts\\venus_maintenance_daily_weekly.py --run weekly             run weekly
  python example_scripts\\venus_maintenance_daily_weekly.py --run both               daily, then weekly
  python example_scripts\\venus_maintenance_daily_weekly.py --run needed             only what the status says is needed

Exit code 0 = every maintenance that was run passed, 1 = one failed or could not be checked.
"""

from __future__ import annotations

import argparse
import logging
import sys

from hamilton_venus import MaintenanceError, VenusError, VenusMaintenanceClient
from hamilton_venus.models import MaintenanceProcedure, MaintenanceRunReturnParameters

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("venus_maintenance_daily_weekly")


def needs_maintenance(procedure: MaintenanceProcedure) -> bool:
    """True when VENUS says this maintenance is needed: it is EXPIRED or FAILED and its severity is
    warning or mandatory. (An "optional" one is not required even when it has expired.)"""
    return procedure.status in ("EXPIRED", "FAILED") and procedure.severity_level in ("warning", "mandatory")


def print_status(maintenance: VenusMaintenanceClient) -> list[str]:
    """Print the status of the daily and weekly maintenance (read live from VENUS) and return which
    of them are needed (``"daily"`` / ``"weekly"``)."""
    needed: list[str] = []
    for procedure in maintenance.venus_maintenance_get_procedures().return_parameters.procedures:
        # status: VALID | EXPIRED | FAILED. severity_level: optional | warning | mandatory.
        # due_date is empty when VENUS has no due date for it.
        is_needed = needs_maintenance(procedure)
        logger.info(
            "%-20s status=%-8s severity=%-10s last run=%s due=%s -> %s",
            procedure.procedure_name,
            procedure.status,
            procedure.severity_level,
            procedure.last_run_date or "-",
            procedure.due_date or "-",
            "NEEDED" if is_needed else "not required",
        )
        if is_needed:
            # The ids differ between a STAR and a Vantage, so go by the name.
            needed.append("weekly" if "weekly" in procedure.procedure_name.lower() else "daily")
    return needed


def report(result: MaintenanceRunReturnParameters) -> bool:
    """Print what a run returned; True if the maintenance passed."""
    logger.info(
        "%s: completed=%s status=%s (before: %s, last run %s -> %s)",
        result.procedure_name,
        result.completed,
        result.status,
        result.previous_status,
        result.previous_run_date,
        result.last_run_date,
    )
    # completed: the maintenance method ran to its end.
    # status:    "pass" or "fail", read from VENUS again after the run ("pass" needs VENUS to report
    #            VALID with a newer last run date); "unknown" if VENUS could not be read afterwards.
    return result.completed and result.status == "pass"


def run(maintenance: VenusMaintenanceClient, which: str) -> bool:
    logger.info("Running the %s maintenance -- answer the dialogs in VENUS ...", which)
    if which == "daily":
        result = maintenance.venus_maintenance_run_daily()  # no timeout: it waits for the dialogs
    else:
        result = maintenance.venus_maintenance_run_weekly()
    return report(result.return_parameters)


def main() -> int:
    parser = argparse.ArgumentParser(description="VENUS daily / weekly maintenance: status, run, result (STAR and Vantage)")
    parser.add_argument("--run", choices=["daily", "weekly", "both", "needed"],
                        help="run the maintenance (moves the instrument); 'needed' runs what the status says is needed")
    args = parser.parse_args()

    passed = True
    try:
        # No session, no simulate argument: this client only ever talks to the real VENUS.
        with VenusMaintenanceClient() as maintenance:
            logger.info("Maintenance status:")
            needed = print_status(maintenance)

            to_run = {"daily": ["daily"], "weekly": ["weekly"], "both": ["daily", "weekly"], "needed": needed}
            for which in to_run.get(args.run, []):
                # The result already holds the status read live after the run (status, last run date).
                passed = run(maintenance, which) and passed
            if args.run == "needed" and not needed:
                logger.info("No maintenance is needed.")
    except MaintenanceError as exc:  # VENUS busy (a session or method is open), unknown procedure, ...
        logger.error("maintenance: %s", exc)
        return 1
    except VenusError as exc:
        logger.error("VENUS: %s", exc)
        return 1

    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
