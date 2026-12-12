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
