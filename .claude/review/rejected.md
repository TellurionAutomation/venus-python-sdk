# Rejected review findings

Written by `scripts/review.py reject`; tidied by `scripts/review.py prune`.
Review packets list these so the reviewer doesn't raise them again.

## tests/unit/_offline_actions.py
- Finding: _nodes_actions takes any action_name= keyword; response_parsed_actions over-approximates per function
- Reason: Over-approximation is the safe direction for coverage; precise callee tracking costs more than it catches
- Date: 2026-12-10
- Commit: f2bfbe5
- Content: 6fcaaa84daa6a2358e7ef0f24fe4831913f06d15
- Lines: 242-253 (code eea9b57dff8b)

## packages/venus_run_planner/src/venus_run_planner/_offline_simulation/_sdk_version.py
- Finding: Regex rejects X.postN.devM and rcN.postM shapes, which become unknown
- Reason: setuptools-scm never emits these for this project; unknown falls back to the seam's structural check, so nothing unsafe
- Date: 2026-12-12
- Commit: 357af7a
- Content: 9c612089b54075404f2d3202bbd355b696b43b4d
- Lines: 12-14 (code 318d42f43321)

## .github/workflows/ci.yml
- Finding: sdk and planner jobs share a pip cache key
- Reason: harmless; both jobs install the same dependency set
- Date: 2026-12-12
- Commit: 8792860
- Content: 4ba63f0a10cca13eb78b060b0956129c175051b4
- Lines: 36-38 (code 241e8a717c6b)

## packages/venus_run_planner/planner_tests/test_offline_examples.py
- Finding: module-level tkinter import fails collection on runners without libtk
- Reason: setup-python builds ship tk; the first CI run settles it, no speculative change
- Date: 2026-12-12
- Commit: 8792860
- Content: e1df88f04c078a1ce06c8648bf7039a9b587fbc9
- Lines: 10-11 (code efbf646dc1a7)

## packages/venus_run_planner/src/venus_run_planner/_offline_simulation/_deck.py
- Finding: getLabwareDefinition invents an 8x12 plate for an unknown definition name and writes it to labware_definitions
- Reason: Catalog behavior, not deck placement: replaced by real labware data in A6 (M3, G-12). Deliberately left out of A3.
- Date: 2026-12-12
- Commit: 6b3153f
- Content: 503086fded274643c5391d2c5556a2d279eae6ff
- Lines: 451-453 (code b6c4ccac82a7)

## packages/venus_run_planner/src/venus_run_planner/_offline_simulation/_snapshot.py
- Finding: Full deepcopy of saved_layouts/liquid_definitions/layout_transport_tools/tadm_modes on every command, including read-only status calls
- Reason: Not measured; state does not grow with run length. Revisit only if profiling shows it (first step: skip snapshot for an explicit read-only allowlist)
- Date: 2026-12-12
- Commit: 48dfd07
- Content: 7009a842e71fa8e6569156f7736d85e2e0bbe691
- Lines: 151-156 (code 8cb3426ca04a)
