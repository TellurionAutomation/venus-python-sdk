"""Find out whether the operator selected Cancel in the tip counter dialog.

``tip_pool_show_tip_counter`` (one pool) and ``tip_pool_show_tip_counters``
(several pools, or every pool) open VENUS's tip counter dialog and block until
someone at the instrument closes it. Closing it with Cancel is **not** an error:
the command succeeds, so a script has to check
``response.return_parameters.cancel_selected``:

* ``False`` -- the operator accepted the tip counters; carry on.
* ``True``  -- the operator selected Cancel; stop before picking up any tips.

The example shows both calls and stops at the first Cancel. Run it twice, once
selecting OK and once Cancel, to see both paths.
"""

from __future__ import annotations

from hamilton_venus import VantageClient
from hamilton_venus.catalog import LABWARE

TIP_CARRIER = LABWARE.CARRIER.TIP_CAR_480BC
TIP_RACK_300UL = LABWARE.TIP_RACK.TIP_RACK_300UL
TIP_RACK_50UL = LABWARE.TIP_RACK.TIP_RACK_50UL

TIP_POOL_300 = "300 uL Tips"
TIP_POOL_50 = "50 uL Tips"


def main() -> None:
    with VantageClient(simulate=True) as vantage:
        vantage.add_carrier(labware_definition=TIP_CARRIER, left_track=10, labware_id="TipCarrier")
        vantage.add_tip_rack(
            labware_definition=TIP_RACK_300UL, carrier_id="TipCarrier", site="1", tip_pool=TIP_POOL_300
        )
        vantage.add_tip_rack(
            labware_definition=TIP_RACK_50UL, carrier_id="TipCarrier", site="2", tip_pool=TIP_POOL_50
        )

        vantage.instrument_init()

        # One tip pool.
        print(f"Showing the {TIP_POOL_300!r} tip counter (select OK or Cancel in VENUS)...")
        one = vantage.tip_pool_show_tip_counter(TIP_POOL_300)
        if one.return_parameters.cancel_selected:
            print("Cancel selected - stopping before any pipetting.")
            return
        print(f"OK selected - {one.return_parameters.total_available_tips} tip(s) available.")

        # Several tip pools in one dialog (omit tip_pools to show every pool).
        print("\nShowing both tip counters (select OK or Cancel in VENUS)...")
        several = vantage.tip_pool_show_tip_counters(tip_pools=[TIP_POOL_300, TIP_POOL_50])
        if several.return_parameters.cancel_selected:
            print("Cancel selected - stopping before any pipetting.")
            return
        print("OK selected - continuing.")
        for counter in several.return_parameters.tip_counters:
            print(f"  {counter.tip_counter}: {counter.total_available_tips} available tip(s)")

        # Tip pickups and the rest of the method go here.


if __name__ == "__main__":
    main()
    print("Done")
