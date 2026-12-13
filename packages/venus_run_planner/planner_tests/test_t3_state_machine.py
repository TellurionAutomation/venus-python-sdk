"""T3 property-based invariants (spec 6.5): T3-TIPS, T3-UNIQUE-PLACEMENT, T3-QUERY-CONSISTENCY and T3-ATOMIC.

A stateful machine drives random valid and invalid commands through a real ``StarClient`` over a small deck.
Error codes are provisional, so the machine only checks that a failing command leaves the simulator untouched.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import Any

from hamilton_venus import StarClient
from hamilton_venus.exceptions import VenusCommandFailedError
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from venus_run_planner._offline_simulation._deck_model import Held, On, Site
from venus_run_planner._offline_simulation._snapshot import SimulatorSnapshot
from venus_run_planner.offline import OfflineVenus

RACK = "Tip_Rack_300uL"
CARRIER = "Source"
SITES = ["1", "2", "3", "4", "5"]
LABWARE = ["Plate1", "Plate2", "Trough", "Lid", "Ghost"]
ISWAP = "transport.iswap"
CHANNELS = st.lists(st.integers(1, 8), min_size=1, max_size=8, unique=True)


class DeckMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.offline = OfflineVenus()
        self.offline.__enter__()
        self.star = StarClient(auto_connect=False)
        self.star.__enter__()
        star = self.star
        star.add_carrier("PLT_CAR_L3", 5, labware_id=CARRIER)
        star.add_plate("Nun_96_Fl", CARRIER, "1", plate_id="Plate1")
        star.add_plate("Nun_96_Fl", CARRIER, "2", plate_id="Plate2")
        star.add_reservoir("Reservoir", CARRIER, "3", labware_id="Trough")
        star.add_lid("Nun_96_Fl_lid", CARRIER, "1", lid_id="Lid")
        star.add_carrier("TipCarrier", 1, labware_id="TipCar")
        star.add_tip_rack(RACK, "TipCar", "1", "Tips", "Rack")
        self.waste = 0
        self.initial_tips = self._tips_now()
        self.saved = False

    def teardown(self) -> None:
        self.star.__exit__(None, None, None)
        self.offline.__exit__(None, None, None)

    # Helpers

    def _slot_tips(self) -> int:
        tips = self.offline.tips
        return sum(len(rack.wells_with_tips()) for pool in tips.pool_names() for rack in tips.racks_in(pool))

    def _channel_tips(self) -> int:
        return sum(self.offline.get_channel(n).tip_loaded for n in range(1, 9))

    def _tips_now(self) -> int:
        return self._slot_tips() + self._channel_tips() + self.waste

    def _attempt(self, command: Callable[[], Any]) -> bool:
        """Run a command. A failed one must leave the whole simulator unchanged (T3-ATOMIC)."""
        before = SimulatorSnapshot.capture(self.offline)
        try:
            command()
        except VenusCommandFailedError:
            assert SimulatorSnapshot.capture(self.offline) == before
            return False
        return True

    def _instrument(self, action: str, **parameters: Any) -> bool:
        return self._attempt(lambda: self.star.send_command("Instrument", action, parameters))

    # Rules

    @rule(channels=CHANNELS)
    def pickup(self, channels: list[int]) -> None:
        self._instrument("channels.1mL.tipPickup", channels=channels, tipPool="Tips")

    @rule(channels=CHANNELS)
    def eject_to_waste(self, channels: list[int]) -> None:
        loaded = self._channel_tips()
        if self._instrument("channels.1mL.tipEject", channels=channels, ejectMode="waste"):
            self.waste += loaded - self._channel_tips()

    @rule(channels=CHANNELS, mode=st.sampled_from(["return", "tipPool"]))
    def eject_back(self, channels: list[int], mode: str) -> None:
        self._instrument("channels.1mL.tipEject", channels=channels, ejectMode=mode, tipPool="Tips")

    @rule(
        action=st.sampled_from(["aspirate", "dispense"]),
        labware=st.sampled_from(["Plate1", "Plate2", "Trough", "Ghost"]),
        well=st.sampled_from(["A1", "H12", "Z99"]),
    )
    def pipette(self, action: str, labware: str, well: str) -> None:
        self._instrument(
            f"channels.1mL.{action}",
            channels=[1],
            positions=[{"labwareId": labware, "wellId": well}],
            volumes=10.0,
        )

    @rule(name=st.sampled_from(LABWARE))
    def iswap_get(self, name: str) -> None:
        self._attempt(lambda: self.star.iswap_get_labware(name, 5.0))

    @rule(site=st.sampled_from(SITES))
    def iswap_put(self, site: str) -> None:
        self._attempt(lambda: self.star.iswap_put_labware(CARRIER, site))

    @rule(name=st.sampled_from(LABWARE), site=st.sampled_from(SITES))
    def iswap_transport(self, name: str, site: str) -> None:
        self._attempt(lambda: self.star.iswap_transport(name, CARRIER, site, 5.0))

    @rule(site=st.sampled_from(["1", "2"]))
    def add_lid(self, site: str) -> None:
        self._attempt(lambda: self.star.add_lid("Nun_96_Fl_lid", CARRIER, site, lid_id="Lid"))

    @rule()
    def remove_lid(self) -> None:
        self._attempt(lambda: self.star.remove_labware("Lid"))

    @rule()
    def save_deck(self) -> None:
        if self._instrument("deck.saveDeck", name="saved"):
            self.saved = True

    @precondition(lambda self: self.saved)
    @rule()
    def load_deck(self) -> None:
        # Loading restores the deck scene and its tips but not the channels' tips (known open item), so tip
        # conservation cannot hold across a load: re-base the accounting on the restored state.
        if self._instrument("deck.loadDeck", deck="saved"):
            self.initial_tips = self._tips_now()

    # Invariants

    @invariant()
    def tips_are_conserved(self) -> None:
        assert self._tips_now() == self.initial_tips

    @invariant()
    def placements_are_unique(self) -> None:
        deck = self.offline.deck
        bases: Counter[tuple[str, str]] = Counter()
        for item in deck.items():
            placement = deck.placement_of(item.name)
            if isinstance(placement, Site):
                bases[(placement.carrier, placement.site)] += 1
            elif isinstance(placement, On):
                assert placement.base in {other.key for other in deck.items()}
        assert all(count == 1 for count in bases.values())
        assert len({item.key for item in deck.items()}) == len(deck.items())
        held = deck.held_by(ISWAP)
        if held is not None:
            assert isinstance(deck.placement_of(held.name), Held)

    @invariant()
    def queries_agree_with_the_models(self) -> None:
        deck, star = self.offline.deck, self.star
        for carrier in (CARRIER, "TipCar"):
            sites = deck.sites(carrier)
            used = [s.site for s in star.get_occupied_carrier_sites(carrier).return_parameters.used_sites]
            assert used == [site for site in sites if deck.top(carrier, site) is not None]
            for site in sites:
                top = deck.top(carrier, site)
                assert star.get_top_labware(carrier, site).return_parameters.labware_id == (top.name if top else "")
        for name in LABWARE:
            if name in deck:
                location = star.get_labware_location(name).return_parameters
                expected = deck.location(name) or ("", "")
                assert (location.carrier, location.site) == expected
        assert star.get_occupied_tracks().return_parameters.tracks_occupied == deck.occupied_tracks()
        counter = star.tip_pool_get_tip_counter("Tips").return_parameters
        assert counter.total_available_tips == self.offline.tips.available_count("Tips")
        assert counter.total_consumed_tips == self.offline.tips.consumed_count("Tips")


DeckMachine.TestCase.settings = settings(max_examples=40, stateful_step_count=25, deadline=None)
TestDeckMachine = DeckMachine.TestCase
