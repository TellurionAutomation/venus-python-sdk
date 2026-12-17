"""Deck persistence commands mixin for StarClient."""

from __future__ import annotations

import contextlib
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from hamilton_venus.exceptions import DeckPositionError, VenusError
from hamilton_venus.layout_positions import (
    DeckPosition,
    parse_layout_positions,
    position_key,
    positions_from_saved_layout,
    site_positions,
)
from hamilton_venus.mixins.split_well_commands import clear_split_wells
from hamilton_venus.models import (
    CommandResponse,
    DeckAvailableResponse,
    DeckGetRackIdsFromDeckParameters,
    DeckGetRackIdsFromDeckResponse,
    DeckGetSavedParameters,
    DeckImportParameters,
    DeckImportRackAsSiteParameters,
    DeckImportRackAsSiteResponse,
    DeckImportResponse,
    DeckLoadParameters,
    DeckNameParameters,
    DeckSaveParameters,
    DeckSetSavedParameters,
    SavedDeckResponse,
    SavedDecksResponse,
)

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from hamilton_venus._internal._async_instrument_client import _AsyncInstrumentClient


class DeckCommandsMixin:
    """Mixin class providing deck persistence commands for StarClient."""

    if TYPE_CHECKING:

        @property
        def _connected_instrument(self) -> _AsyncInstrumentClient: ...

        def _run(self, coro: Coroutine[Any, Any, Any]) -> Any: ...

    def deck_get_previous(self) -> DeckAvailableResponse:
        """Check whether a previous deck layout is available to restore."""
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Deck Layout",
                action_name="deck.getPreviousDeck",
            )
        )
        return DeckAvailableResponse.model_validate(response.model_dump(by_alias=True))

    def deck_get_saved(self) -> SavedDecksResponse:
        """Return the list of saved deck layout names."""
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Deck Layout",
                action_name="deck.getSavedDecks",
            )
        )
        return SavedDecksResponse.model_validate(response.model_dump(by_alias=True))

    def deck_get_saved_layout(self, layout_name: str) -> dict[str, Any]:
        """Return the full JSON of a saved deck layout, as stored on the VENUS PC.

        The sections are ``Layout``, ``Carriers``, ``Racks``, ``Lids``, ``Containers``,
        ``LayoutTracking``, ``CarrierTracking``, ``TipCounterTracking``, ``ToolTracking``,
        ``TipSupportTracking``, ``ModelManifest`` and ``TaughtLocations``. Works before
        connecting and against a VENUS on another PC, so a layout can be copied from one
        VENUS to another with :meth:`deck_set_saved_layout`. Use :meth:`deck_get_saved` for
        the names.
        """
        parameters = DeckGetSavedParameters(layout_name=layout_name)
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Deck Layout",
                action_name="deck.getSavedDeck",
                parameters=parameters.model_dump(by_alias=True),
            )
        )
        result = SavedDeckResponse.model_validate(response.model_dump(by_alias=True))
        return result.return_parameters.model_dump(by_alias=True)

    def deck_get_current_layout(self) -> dict[str, Any]:
        """Return the layout of the deck as it is now, in the same JSON as :meth:`deck_get_saved_layout`.

        Carriers and labware added while the session runs (``add_carrier``, ``add_plate``, ...) are
        included, so a deck built in a script can be read back, saved elsewhere with
        :meth:`deck_set_saved_layout`, or used for :meth:`get_deck_positions`. Needs the
        instrument connected.
        """
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Deck Layout",
                action_name="deck.getCurrentLayout",
                parameters={},
            )
        )
        result = SavedDeckResponse.model_validate(response.model_dump(by_alias=True))
        return result.return_parameters.model_dump(by_alias=True)

    def deck_set_saved_layout(
        self, layout_name: str, layout: dict[str, Any], *, overwrite: bool = False
    ) -> CommandResponse:
        """Write a full saved deck layout under *layout_name* on the connected VENUS.

        *layout* has the sections :meth:`deck_get_saved_layout` returns. Build and test a deck
        locally, read it with ``deck_get_saved_layout``, then push it to a VENUS on another PC
        with this and load it there with :meth:`deck_load`. An existing layout of that name is
        refused unless ``overwrite=True``.

        ``layout["Layout"]`` is required and cannot be empty: it is the deck layout (the
        converted ``.lay``: ``fileVersion`` and ``dataDefs``) the other sections belong to, and
        VENUS saves nothing usable without it.

        Raises:
            ValueError: *layout* has no ``Layout`` section, or it is empty.
        """
        if not layout.get("Layout"):
            raise ValueError(
                "layout has no 'Layout' section (or it is empty): it is required, as returned by "
                "deck_get_saved_layout / deck_get_current_layout"
            )
        parameters = DeckSetSavedParameters(layout_name=layout_name, overwrite=overwrite, sections=dict(layout))
        return self._run(
            self._connected_instrument.venus.send_command(
                category="Deck Layout",
                action_name="deck.setSavedDeck",
                parameters=parameters.wire(),
            )
        )

    def deck_load(self, deck_name: str | None = None, *, previous: bool = False) -> CommandResponse:
        """Load a previously saved deck layout by name, or reload the last-used deck.

        Pass ``deck_name`` to load by name, or set ``previous=True`` to reload
        the last deck (omitting ``deck_name``).

        Raises
        ------
        ValueError
            If there is no saved deck called *deck_name*.
        """
        parameters = DeckLoadParameters(deck=deck_name, previous=previous)
        if deck_name and not previous:
            # VENUS only opens the layout at instrument_connect(), so check the name now.
            saved = self.deck_get_saved().return_parameters.saved_decks
            if deck_name.casefold() not in {name.casefold() for name in saved}:
                raise ValueError(
                    f"No saved deck called {deck_name!r}. Saved decks: {', '.join(saved) or 'none'}"
                )
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Deck Layout",
                action_name="deck.loadDeck",
                parameters=parameters.model_dump(by_alias=True, exclude_none=True),
            )
        )
        # The loaded layout replaces the deck, split racks included.
        clear_split_wells(self)
        # A saved deck names its positions in its JSON; they are read when first asked for.
        _set_deck_positions(self, {}, None)
        vars(self)["_deck_positions_layout"] = None if previous else deck_name
        return response

    def deck_save(self, deck_name: str, *, overwrite: bool = False) -> CommandResponse:
        """Save the current deck layout with the specified name."""
        parameters = DeckSaveParameters(name=deck_name, overwrite=overwrite)
        return self._run(
            self._connected_instrument.venus.send_command(
                category="Deck Layout",
                action_name="deck.saveDeck",
                parameters=parameters.model_dump(by_alias=True),
            )
        )

    def deck_delete_saved(self, deck_name: str) -> CommandResponse:
        """Delete a previously saved deck layout by name."""
        parameters = DeckNameParameters(name=deck_name)
        return self._run(
            self._connected_instrument.venus.send_command(
                category="Deck Layout",
                action_name="deck.deleteSavedDeck",
                parameters=parameters.model_dump(by_alias=True),
            )
        )

    def deck_import(self, path: str) -> DeckImportResponse:
        """Import a deck layout from a ``.lay`` file path.

        Every carrier defined in the file is placed on the current deck and
        registered in the SDK's built-in carrier tracking (so it shows up in
        :meth:`get_added_carriers` afterwards). This modifies the live deck,
        so the instrument must already be connected -- it is a lifecycle
        step 4 operation, unlike :meth:`deck_load` (step 2), which loads a
        saved-by-name layout and can run before connecting.

        The labware the layout places on carrier sites is not added, but its names are kept as
        deck positions: :meth:`get_deck_position` gives the carrier and site a name such as
        ``FRAG_96_1`` refers to. They are read from the file as VENUS serves it over its Web API
        (``files/asset``), so VENUS may run on another PC; *path* is a path on the VENUS PC. If
        the file cannot be fetched or read for them (see
        :func:`~hamilton_venus.layout_positions.parse_layout_positions`), the import still
        stands and :meth:`get_deck_position` reports why. Each position also carries the lid
        the layout covers it with (``lid_name`` / ``lid_file``), or ``None`` when uncovered.

        Returns the list of added carriers in ``return_parameters.carriers_added``.
        """
        parameters = DeckImportParameters(path=path)
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Deck Layout",
                action_name="deck.importDeck",
                parameters=parameters.model_dump(by_alias=True),
            )
        )
        result = DeckImportResponse.model_validate(response.model_dump(by_alias=True))
        imported = {carrier.labware_name.casefold() for carrier in result.return_parameters.carriers_added}
        try:
            data = self._run(self._connected_instrument.venus.get_file_asset(path, asset_type="lay"))
            named = parse_layout_positions(data)
        except VenusError as error:  # DeckPositionError included
            _set_deck_positions(self, {}, f"the positions of {path!r} could not be read: {error}")
        else:
            # Only sites on carriers the import placed can be used.
            _set_deck_positions(self, {k: p for k, p in named.items() if p.carrier.casefold() in imported}, None)
        return result

    def get_deck_position(self, name: str) -> DeckPosition:
        """The carrier and site the imported or loaded layout names *name*.

        A deck position is a named *site*, not the labware: the layout names each site after the
        labware it places there (``FRAG_96_1`` on site 4 of ``PLT_CAR_L5MD_A00_0001``), and the
        name keeps meaning that site wherever plates are moved afterwards. Use it to get the carrier
        and site to transport *to*; to find where a plate is now, ask the deck tracking.
        :meth:`deck_import` keeps those names, and after
        :meth:`deck_load` of a saved layout they are read from its JSON (``CarrierTracking``). Look one up to pass
        its ``carrier`` and ``site`` to ``core_transport``, ``iswap_transport``, ``add_plate``
        and the other carrier/site commands::

            position = star.get_deck_position("FRAG_96_1")
            star.add_plate(definition, carrier_id=position.carrier, site=position.site, plate_id="P1")

        Names are matched case-insensitively. No VENUS command is sent. The position's
        ``lid_name`` / ``lid_file`` name the lid the layout covers it with (``None`` if uncovered).

        Raises:
            DeckPositionError: *name* is not a position of the imported layout, no layout was
                imported or loaded by name (``deck_load(previous=True)`` names none), or the layout
                could not be read.
        """
        _read_saved_positions(self)
        positions: dict[str, DeckPosition] = vars(self).get("_deck_positions", {})
        found = _find_position(positions, name)
        if found is not None:
            return found
        problem = vars(self).get("_deck_positions_problem")
        if problem:
            raise DeckPositionError(f"no deck position {name!r}: {problem}")
        if not positions:
            raise DeckPositionError(
                f"no deck position {name!r}: no layout naming positions was imported "
                "(deck_load a saved layout by name, or deck_import a .lay file)"
            )
        known = ", ".join(sorted(p.name for p in positions.values()))
        raise DeckPositionError(f"no deck position {name!r} in the imported layout; it names {known}")

    def set_deck_position_name(self, name: str, new_name: str) -> DeckPosition:
        """Give the deck position *name* a name of your own, and return the renamed position.

        Positions are named ``<carrier>_<site>`` by default; rename one to say what the site is
        for, then use the new name with :meth:`get_deck_position`::

            star.set_deck_position_name("tip_car_480bc_0001_1", "TIPS_A")
            position = star.get_deck_position("tips_a")

        *name* is the current name, or a labware ID the layout put on the site. Names are matched
        case-insensitively and each position needs its own. The old name stops working (the layout's
        labware IDs still do). The rename lasts until another layout is loaded or imported.

        Raises:
            DeckPositionError: *name* is not a position, *new_name* is empty or another position's.
        """
        _read_saved_positions(self)
        positions: dict[str, DeckPosition] = vars(self).get("_deck_positions", {})
        found = _find_position(positions, name)
        if found is None:
            self.get_deck_position(name)  # raises with the reason and the names there are
            raise DeckPositionError(f"no deck position {name!r}")
        new_name = new_name.strip()
        if not new_name:
            raise DeckPositionError("a deck position name cannot be empty")
        key = position_key(new_name)
        if key != position_key(found.name) and key in positions:
            raise DeckPositionError(f"deck position name {new_name!r} is already used by {positions[key].name!r}")
        renamed = replace(found, name=new_name)
        old_key = position_key(found.name)
        vars(self)["_deck_positions"] = {
            (key if k == old_key else k): (renamed if k == old_key else position)
            for k, position in positions.items()
        }
        return renamed

    def refresh_deck_positions(self) -> dict[str, DeckPosition]:
        """Read the deck positions again from the current layout of the deck, and return them.

        Use it after adding carriers or labware to a deck built in the script. Positions you
        renamed with :meth:`set_deck_position_name` keep their names while their carrier and
        site are still on the deck. Needs the instrument connected.
        """
        _refresh_from_current_layout(self)
        return self.get_deck_positions()

    def get_deck_positions(self) -> dict[str, DeckPosition]:
        """Every named site of the loaded or imported layout, by name.

        The sites are fixed by the layout; they do not move with the labware (see :meth:`get_deck_position`).
        When no layout was loaded by name or imported, they are read from the deck's current layout
        (:meth:`deck_get_current_layout`), so a deck built in the script has positions too; call
        :meth:`refresh_deck_positions` after adding to it.
        """
        _read_saved_positions(self)
        positions: dict[str, DeckPosition] = vars(self).get("_deck_positions", {})
        return {p.name: p for p in positions.values()}

    def deck_get_rack_ids_from_deck(
        self,
        path: str,
        carrier_filter: list[str] | None = None,
        only_floating_racks: bool | None = None,
    ) -> DeckGetRackIdsFromDeckResponse:
        """Get rack IDs from a deck layout file."""
        parameters = DeckGetRackIdsFromDeckParameters(
            path=path,
            carrier_filter=carrier_filter,
            only_floating_racks=only_floating_racks,
        )
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Deck Layout",
                action_name="deck.getRackIdsFromDeck",
                parameters=parameters.model_dump(by_alias=True, exclude_none=True),
            )
        )
        return DeckGetRackIdsFromDeckResponse.model_validate(response.model_dump(by_alias=True))

    def deck_import_rack_as_site(
        self,
        path: str,
        target_labware_name: str,
        carrier_filter: list[str] | None = None,
        only_floating_racks: bool | None = None,
        site_name: str | None = None,
    ) -> DeckImportRackAsSiteResponse:
        """Import a rack from a deck layout file as a site on the specified labware."""
        parameters = DeckImportRackAsSiteParameters(
            path=path,
            target_labware_name=target_labware_name,
            carrier_filter=carrier_filter,
            only_floating_racks=only_floating_racks,
            site_name=site_name,
        )
        response = self._run(
            self._connected_instrument.venus.send_command(
                category="Deck Layout",
                action_name="deck.importRackAsSite",
                parameters=parameters.model_dump(by_alias=True, exclude_none=True),
            )
        )
        return DeckImportRackAsSiteResponse.model_validate(response.model_dump(by_alias=True))


def _find_position(positions: dict[str, DeckPosition], name: str) -> DeckPosition | None:
    """The position called *name*, else the one the layout put the labware *name* on."""
    found = positions.get(position_key(name))
    if found is not None:
        return found
    key = position_key(name)
    return next((p for p in positions.values() if any(position_key(w) == key for w in p.labware)), None)


def _set_deck_positions(
    client: object, positions: dict[str, DeckPosition], problem: str | None, *, already_sites: bool = False
) -> None:
    """Replace the deck positions *client* knows, and why there are none if they could not be read."""
    vars(client)["_deck_positions"] = positions if already_sites else site_positions(positions)
    vars(client)["_deck_positions_problem"] = problem
    vars(client)["_deck_positions_layout"] = None


def _refresh_from_current_layout(client: Any) -> None:
    """Replace the positions with those of the deck's current layout, keeping custom names."""
    old = vars(client).get("_deck_positions", {})
    custom = {(p.carrier, p.site): p.name for p in old.values() if p.name != f"{p.carrier}_{p.site}"}
    fresh = site_positions(positions_from_saved_layout(client.deck_get_current_layout()))
    renamed = {}
    for position in fresh.values():
        name = custom.get((position.carrier, position.site))
        position = replace(position, name=name) if name else position
        renamed[position_key(position.name)] = position
    _set_deck_positions(client, renamed, None, already_sites=True)


def _read_saved_positions(client: Any) -> None:
    """Read the positions of the layout in use: a loaded saved layout once, else the deck's current layout."""
    layout_name = vars(client).get("_deck_positions_layout")
    if not layout_name:
        known = vars(client).get("_deck_positions")
        if not known and not vars(client).get("_deck_positions_problem"):
            # No layout was loaded or imported by name: the deck may have been built in the script.
            # Not connected yet, or no layout: there are simply no positions.
            with contextlib.suppress(VenusError):
                _refresh_from_current_layout(client)
        return
    vars(client)["_deck_positions_layout"] = None
    try:
        positions = positions_from_saved_layout(client.deck_get_saved_layout(layout_name))
    except VenusError as error:
        _set_deck_positions(client, {}, f"the positions of saved layout {layout_name!r} could not be read: {error}")
    else:
        _set_deck_positions(client, positions, None)
