# Handoff

Written by scripts/handoff.sh. Fill in the last three sections with Edit.

- Date: 2026-12-10
- HEAD: 95d9a9dea66dc7af6df5602d6e47500dc3064b0a Offline simulator A2: explicit lenient accessor replaces dict copies, harden scanPositions workaround
- VERIFY: PASS
- QUEUE: empty

## Commits since the last handoff

- 95d9a9d Offline simulator A2: explicit lenient accessor replaces dict copies, harden scanPositions workaround
- cdd2628 Offline simulator A2 part 2: validate requests against SDK models, strict read view, fix G-02
- 2a8c814 Offline simulator A2: close discovery blind spots, type status.connect and add5mLCoreGrip
- a735fe0 Offline simulator A2 part 1: action-to-request-model map and T0 coverage tests
- be81633 Update agent template to 8eac216: worktree settings for background sessions

## Decisions pending

- Spec 6.6 (run-log diff): offline run logs lack http_request and SignalR records, so they can't match VENUS logs byte for byte. Decide on a normalization rule when 6.6 is planned.
- SDK bug: autoload `scanPositions` serializes list[int] as "1,2", which its own model rejects (`models/command_types.py` ~97-125). The simulator works around it in `_requests._model_input` (TODO(SDK)). Fix the model, and capture whether VENUS accepts "1,2".

## Open items

- A2 is done (a735fe0..95d9a9d); handlers still read dict-style through `_RequestView` and will become typed in A3–A5. `_add_labware` reads every key through the lenient `sent_value` opt-out because no key is common to all `labware.add*` models. A3 should give it per-model typing.
- Not agent-reviewed: the discovery-fix commit 2a8c814 (`tests/unit/_offline_actions.py`, `PASS_THROUGH_SENDS`). Include it in the next review batch.
- Deferred to A9: two `_seam.py` findings. Offline `start()` duplicates the real `start`'s `deck.loadDeck`/`status.connect` payloads with no drift test (`_seam.py:124-144`). `_wait_for_response` returns None for an unknown message id instead of raising `OfflineSeamError` (`:113-121`).
- `_contracts._UNMODELED_RESPONSES` has 4 entries; `labware.addSplitWellSite`, `mph96.aspirate` and `mph384.aspirate` need response models offline.
- The earlier unreviewed A2 attempt is kept on branch `a2-request-contracts` (7391bab) for reference only. Don't merge it; delete it when no longer needed.
- `review.py queue add` must get file paths as separate arguments (zsh doesn't word-split `$F`).
- Release-note items from A1 still stand (see git history of this file at 487d7dc).

## Next step

- Continue M1: A9 strict-mode hardening (spec 3.9, G-09, G-16 / T0-DISCOVERY, T0-STRICT), including the two deferred `_seam.py` findings. Then A10 packaging/CI.
- Keep feature-dev handoffs small enough for 40 turns: split A9 into (a) T0-STRICT for unknown actions per family plus the seam fixes, (b) T0-DISCOVERY recording run, if it looks big.
