"""T3 property-based invariants (spec 6.5): T3-TIPS, T3-UNIQUE-PLACEMENT, T3-QUERY-CONSISTENCY and T3-ATOMIC.

A stateful machine drives random valid and invalid commands through a real ``StarClient`` over a small deck.
Error codes are provisional, so the machine only checks that a failing command leaves the simulator untouched.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from contextlib import ExitStack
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
POOL = "Tips"
SECOND_RACK = "Rack2"
MAX_SECOND_RACKS = 2
WELLS = [f"{row}{column}" for column in range(1, 13) for row in "ABCDEFGH"]
CHANNELS = st.lists(st.integers(1, 8), min_size=1, max_size=8, unique=True)


class DeckMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self._stack = ExitStack()
        try:
            self.offline = self._stack.enter_context(OfflineVenus())
            self.star = self._stack.enter_context(StarClient(auto_connect=False))
            star = self.star
            star.add_carrier("PLT_CAR_L3", 5, labware_id=CARRIER)
            star.add_plate("Nun_96_Fl", CARRIER, "1", plate_id="Plate1")
            star.add_plate("Nun_96_Fl", CARRIER, "2", plate_id="Plate2")
            star.add_reservoir("Reservoir", CARRIER, "3", labware_id="Trough")
            star.add_lid("Nun_96_Fl_lid", CARRIER, "1", lid_id="Lid")
            star.add_carrier("TipCarrier", 1, labware_id="TipCar")
            star.add_tip_rack(RACK, "TipCar", "1", POOL, "Rack")
        except BaseException:
            self._stack.close()
            raise
        self.waste = 0
        self.expected_total = self._tips_now()
        self.saved_slot_tips: dict[str, int] = {}
        self.second_racks_added = 0

    def teardown(self) -> None:
        self._stack.close()

    # Helpers

    def _slot_tips(self) -> int:
        tips = self.offline.tips
        return sum(len(rack.wells_with_tips()) for pool in tips.pool_names() for rack in tips.racks_in(pool))

    def _channel_tips(self) -> int:
        return sum(self.offline.get_channel(n).tip_loaded for n in range(1, 9))

    def _tips_now(self) -> int:
        return self._slot_tips() + self._channel_tips() + self.waste

    def _views(self) -> dict[str, Any]:
        """What the status queries report, independent of the state the snapshot captures."""
        star = self.star
        views: dict[str, Any] = {}
        for carrier in (CARRIER, "TipCar"):
            for site in self.offline.deck.sites(carrier):
                views[f"top {carrier} {site}"] = star.get_top_labware(carrier, site).return_parameters.labware_id
        for name in LABWARE:
            try:
                location = star.get_labware_location(name).return_parameters
            except VenusCommandFailedError:
                views[f"location {name}"] = None
            else:
                views[f"location {name}"] = (location.carrier, location.site)
        views["tip counter"] = star.tip_pool_get_tip_counter(POOL).return_parameters.model_dump()
        return views

    def _attempt(self, command: Callable[[], Any]) -> bool:
        """Run a command. A failed one must leave the whole simulator unchanged (T3-ATOMIC)."""
        before = SimulatorSnapshot.capture(self.offline)
        views_before = self._views()
        try:
            command()
        except VenusCommandFailedError:
            assert SimulatorSnapshot.capture(self.offline) == before
            assert self._views() == views_before
            return False
        return True

    def _instrument(self, action: str, **parameters: Any) -> bool:
        return self._attempt(lambda: self.star.send_command("Instrument", action, parameters))

    # Rules

    @rule(channels=CHANNELS)
    def pickup(self, channels: list[int]) -> None:
        self._instrument("channels.1mL.tipPickup", channels=channels, tipPool=POOL)

    @rule(channels=CHANNELS)
    def eject_to_waste(self, channels: list[int]) -> None:
        loaded = self._channel_tips()
        if self._instrument("channels.1mL.tipEject", channels=channels, ejectMode="waste"):
            self.waste += loaded - self._channel_tips()

    @rule(channels=CHANNELS, mode=st.sampled_from(["return", "tipPool"]))
    def eject_back(self, channels: list[int], mode: str) -> None:
        self._instrument("channels.1mL.tipEject", channels=channels, ejectMode=mode, tipPool=POOL)

    @rule(
        action=st.sampled_from(["aspirate", "dispense"]),
        labware=st.sampled_from(["Plate1", "Plate2", "Trough", "Ghost"]),
        well=st.sampled_from(["A1", "H12", "Z99"]),
        pick=st.integers(0, 7),
    )
    def pipette(self, action: str, labware: str, well: str, pick: int) -> None:
        loaded = [n for n in range(1, 9) if self.offline.get_channel(n).tip_loaded]
        channel = loaded[pick % len(loaded)] if loaded else 1
        self._instrument(
            f"channels.1mL.{action}",
            channels=[channel],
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

    @precondition(lambda self: self.second_racks_added < MAX_SECOND_RACKS)
    @rule()
    def add_second_rack(self) -> None:
        if self.offline.tips.has_rack(SECOND_RACK):
            return
        if "TipCar2" not in self.offline.deck:
            self._attempt(lambda: self.star.add_carrier("TipCarrier", 15, labware_id="TipCar2"))
        slots_before = self._slot_tips()
        if self._attempt(lambda: self.star.add_tip_rack(RACK, "TipCar2", "1", POOL, SECOND_RACK)):
            self.second_racks_added += 1
            self.expected_total += self._slot_tips() - slots_before

    @rule()
    def remove_second_rack(self) -> None:
        slots_before = self._slot_tips()
        if self._attempt(lambda: self.star.remove_labware(SECOND_RACK)):
            self.expected_total += self._slot_tips() - slots_before

    @rule(data=st.data())
    def set_tip_counter(self, data: st.DataObject) -> None:
        tips = self.offline.tips
        racks = [rack.name for rack in tips.racks_in(POOL) if not rack.virtual]
        wanted = {name: data.draw(st.lists(st.sampled_from(WELLS), unique=True)) for name in racks}
        entries = [{name: {"count": len(wells), "positions": wells}} for name, wells in wanted.items()]
        slots_before = self._slot_tips()
        if self._instrument("tipPool.setTipCounter", tipPool=POOL, availableTips=entries):
            assert {name: set(tips.rack(name).wells_with_tips()) for name in racks} == {
                name: set(wells) for name, wells in wanted.items()
            }
            self.expected_total += self._slot_tips() - slots_before

    @rule()
    def save_deck(self) -> None:
        if self._instrument("deck.saveDeck", name="saved"):
            self.saved_slot_tips["saved"] = self._slot_tips()

    @precondition(lambda self: "saved" in self.saved_slot_tips)
    @rule()
    def load_deck(self) -> None:
        if self._instrument("deck.loadDeck", deck="saved"):
            assert self._slot_tips() == self.saved_slot_tips["saved"]
            # Open item: loading restores the slots but not the channels' tips, so only the channel term is re-based.
            self.expected_total = self.saved_slot_tips["saved"] + self._channel_tips() + self.waste

    # Invariants

    @invariant()
    def tips_are_conserved(self) -> None:
        assert self._tips_now() == self.expected_total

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
        deck, star, tips = self.offline.deck, self.star, self.offline.tips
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
        assert "Ghost" not in deck
        try:
            ghost = star.get_labware_location("Ghost").return_parameters
        except VenusCommandFailedError:
            pass
        else:
            assert (ghost.carrier, ghost.site) == ("", "")
        assert star.get_occupied_tracks().return_parameters.tracks_occupied == deck.occupied_tracks()

        counter = star.tip_pool_get_tip_counter(POOL).return_parameters
        available = star.tip_pool_get_available_tips(POOL).return_parameters
        assert counter.total_available_tips == tips.available_count(POOL)
        assert counter.total_consumed_tips == tips.consumed_count(POOL)
        assert counter.total_empty_tips == counter.total_consumed_tips
        assert available.total_available_tips == counter.total_available_tips
        real_racks = [rack for rack in tips.racks_in(POOL) if not rack.virtual]
        for listed, totals, wells_of in (
            (counter.available_tips, counter.total_available_tips, lambda rack: rack.wells_with_tips()),
            (available.available_tips, available.total_available_tips, lambda rack: rack.wells_with_tips()),
            (counter.empty_tips, counter.total_empty_tips, lambda rack: rack.empty_wells()),
        ):
            expected_racks = {rack.name: wells_of(rack) for rack in real_racks if wells_of(rack)}
            reported = {name: state for entry in listed for name, state in entry.items()}
            assert len(reported) == len(listed)
            assert {name: state.positions for name, state in reported.items()} == expected_racks
            assert all(state.count == len(state.positions) for state in reported.values())
            assert sum(state.count for state in reported.values()) == totals


DeckMachine.TestCase.settings = settings(max_examples=40, stateful_step_count=25, deadline=None)
TestDeckMachine = DeckMachine.TestCase
