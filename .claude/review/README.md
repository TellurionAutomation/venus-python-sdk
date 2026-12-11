# Review state

Written by `scripts/review.py`. Don't edit these by hand.

- `rejected.md`: reviewer findings the Senior Dev rejected, with the date, the HEAD commit, the file's content hash and (when recorded with `--lines`) a hash of the flagged lines' text. `review.py packet` shows each as `still rejected` while that text is still in the file, even if it moved, or `CODE CHANGED SINCE` once it changed. Entries without `- Lines:` fall back to the whole file's hash, so any edit flips them. Committed with the project. `review.py prune` drops entries for deleted files, entries whose flagged lines are gone, and ones older than 90 days.
- `queue.jsonl`: work waiting for the next batch review. Gitignored, since it only means something in this working copy. `review.py queue flush` empties it.

`scripts/gate.sh` ignores everything in this folder when it checks scope and picks a review tier.
