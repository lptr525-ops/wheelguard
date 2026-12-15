# Compare two WheelGuard reports

Run the comparator from the checkout with Python 3.10 or later. Give it two report files created by WheelGuard's `--json FILE`, baseline first. It reads the reports offline and never opens the wheels or runs the recorded interpreters.

```sh
python3 tools/wg_compare.py released.json candidate.json
python3 tools/wg_compare.py released.json candidate.json --json > comparison.json
python3 tools/wg_compare.py released.json candidate.json --fail-on-failure --fail-on-drift
```

Use a separate output path. Shell redirection truncates the destination before Python starts.

## Exit codes

- `0`: the candidate passed the selected policy. Existing failures may remain.
- `1`: the comparison ran and the policy blocked the release.
- `2`: invalid arguments or unreadable, malformed or ambiguous input. Diagnostics go to stderr. No comparison is written.

## What blocks a release

The comparator matches the exact `python` argument and `case` label, regardless of row order. Use consistent interpreter paths across runs. A renamed interpreter or case leaves a missing row and adds a new one. Duplicate pairs are ambiguous, even if their requirements differ. An empty results array is invalid. The comparator cannot detect a case absent from both files.

| Baseline | Candidate | Outcome | Default |
| --- | --- | --- | --- |
| pass | fail | `regression` | block |
| fail | pass | `recovery` | allow |
| fail | fail | `still_failing` | allow |
| pass | pass | `still_passing` | allow |
| either | absent | `missing` | block |
| absent | pass | `added_pass` | allow |
| absent | fail | `added_fail` | block |

A changed requirement string blocks a matched row even when both runs passed. The comparator also blocks a different project name in the wheel filename or a removed import, including a reduced repeat count. Extra imports are allowed. Import order, elapsed time and log text do not affect the gate. Project names come from the first field of a standard wheel filename, not from wheel metadata.

`--fail-on-failure` also blocks `still_failing`. `--fail-on-drift` blocks any observed change in Python version or installed distributions, including the wheel under test and tools such as pip. Use it only when the full inventory should stay fixed. Versions compare as exact strings, so `2` differs from `2.0`. Distribution names ignore case and treat runs of dots, hyphens and underscores as one hyphen. Two names that collapse to one key invalidate the inventory.

## Reading the JSON

`--json` sends one object to stdout, including on exit `1`. Check `passed` for the gate decision, `blockers` for report-level reasons and `results[].blockers` for row-level reasons. `counts` includes zeroes for absent outcomes. `results` sorts by interpreter and case. Each row includes `before` and `after` snapshots; `null` means that side was absent.

`packages` lists changed distributions by normalized name with `before` and `after` versions. A null version means the distribution was absent. An empty list means identical inventories. If either run stopped before inventory or the row is unmatched, both `packages` and `python_changed` are `null`. The comparator reports no invented removals in that case. The output includes requirement strings; review them before sharing reports.

Run the offline tests with `python3 -I -m unittest discover -s tests -t . -p test_compare.py -v`.
