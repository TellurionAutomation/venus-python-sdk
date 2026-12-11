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
