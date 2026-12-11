# Handoff

Written by scripts/handoff.sh. Fill in the last three sections with Edit.

- Date: 2026-12-10
- HEAD: 5ffc6590bc7f4ff8a584d5a56b42a3650bb7d89e Offline simulator A1: move seam to run-message dispatcher
- VERIFY: PASS
- QUEUE: empty

## Commits (no earlier handoff, so the last 10)

- 5ffc659 Offline simulator A1: move seam to run-message dispatcher
- e2a90fd Update agent template to 33339dc
- 6b131aa Add agent team template (senior-dev, specialists, hooks, gate/verify scripts)
- f3c1580 Add offline simulator gap-closure spec and parity test plan
- c80ce7d Copilot updates, need further testing with stronger model
- d7cc67d Add standalone run-planner simulator package
- 5b68e35 Release 20261201.1
- 8421455 Release 20261105.1
- 05d0b3d Release 20260710.1
- 6a4edb8 Release 20260710.1

## Decisions pending
- Spec 6.6 (run-log diff): offline run logs lack http_request and SignalR records, so they can't match VENUS logs byte for byte. Decide on a normalization rule when 6.6 is planned.

## Open items
- A1 committed (5ffc659) after adversarial review plus a fix round. The second-round fixes were not re-reviewed by an agent; the senior dev spot-checked them. Include `_seam.py` in the next review batch.
- Release-note items: `offline.commands` now records only commands that reach `_push_command`. `front_cover_is_locked()` now raises offline on STAR (the real guard). `get_file_asset` raises `OfflineNotSupportedError`, which subclasses `VenusError`.
- Spec text says "96-head class" for LC-MISMATCH but the T0 table says MagPip; tests cover both.

## Next step
- Continue M1: A2 request-contract validation (spec 3.2), then A9 strict mode, then A10 packaging/CI.
