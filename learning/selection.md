# Choose a counting strategy for one exercise

[The selector](selection.py) compares predictions you have already made and reviewed.
It uses the Python standard library and stores no state. Run it separately for each
person and exercise. Keep the evidence private.

## Try a synthetic set

Save this JSON array as `example.json` in the project root.

```json
[
  {
    "exercise": "Example",
    "recording": "set-1",
    "day": "20000102",
    "trained_through": "20000101",
    "truth": 5,
    "source": "said",
    "predictions": {
      "original": {"count": 5, "full": false, "all_rises": true, "lost_block": null},
      "trial": {"count": 5, "full": true, "all_rises": true, "lost_block": null}
    }
  }
]
```

```sh
python3 -IB learning/selection.py example.json
python3 -IB learning/test_selection.py
```

Both counts are correct. Only `trial` matches the phases and timing, but a single
set leaves it short of the required evidence. Expect `selected` to be `original`
and `scores.trial.failures` to contain `insufficient_timing`. The CLI accepts
`--baseline NAME` and `--previous NAME` and prints JSON.

## Supply the history

Call the following with a list of dictionaries and the previous selection's name
(or `None` for the first decision). Pass the entire accumulated history each time,
in any order. The three minima are positive integers you can lower for tests.

```python
selection.select(rows, baseline="original", previous=None,
                 min_sets=20, min_days=3, min_counts=3)
```

- Use a stable, unique `recording` ID per set. Names and IDs are nonempty strings
  without surrounding whitespace. Include the baseline on every row. Omit a
  candidate's key if its prediction is missing. Keep that row in the history.
- Use calendar dates as `YYYYMMDD` strings. Set `trained_through` to the latest
  training day across the strategies on that row. It must precede `day`.
  Freeze predictions before seeing the answers. The selector cannot verify
  training provenance, detect renamed duplicates or recover omitted sets.
- Use positive integers for `truth` and every predicted `count`. Supply only
  stated counts (`said`) or previously approved plan assumptions (`plan`).
  Both contribute to the score. A plan assumption can be wrong.
- Include all three review flags. Each is a boolean or `null` (Python `None`).
  For each flag, all strategies on a row must share the same reference availability.
  Use `null` only when the reference is unavailable.
  - `full` requires correct count, phases and timing together. A non-null value
    makes the set timed, even if the match failed.
  - `all_rises` means every reviewed rise was present. Extras are allowed.
  - `lost_block` means a whole observed side was missed.
- When individual rises are reviewed, include `matched_rises` for every model
  on that set. Use unique one-based indices in the reference order across both
  sides. For example, `[1, 3]` means the model matched the first and third rises.
  The selector rejects any loss of a previously matched rise even if the new
  model found more rises overall.

Invalid evidence raises `ValueError`, including duplicate recording IDs, mixed
exercises, inconsistent references and contradictory flags. The CLI also rejects
duplicate JSON keys and exits with an error for invalid input.

## Read the decision

The returned dictionary contains `selected`, `previous`, `reason` and `scores`.
Each strategy's score reports its predicted `sets` split by `said` and `plan`,
`exact` counts, and the measures below. Each candidate has a `failures` list.
An empty list means it passed every check.

1. Require a prediction on every set (`missing` must be zero). Across all sets,
   including untimed ones, require at least 19 exact counts per 20 without rounding
   (`count_rate`). Any count off by two or more fails (`large`).
2. Compare each recording with the baseline. Reject a new count miss
   (`new_misses`), a change from all rises present to some missing
   (`new_lost_rises`), or a newly lost side (`new_lost_blocks`). Each measure
   counts affected sets. Without `matched_rises`, the flags cannot distinguish
   which rises were missed when both strategies missed some.
3. Require at least 20 `timed` sets spanning three distinct `days` and three
   distinct truth `counts` among those sets (`insufficient_timing`). Require
   strictly more `full` matches than the baseline (`no_full_gain`).

Rank passing candidates by most full matches, then most exact counts. Break
ties by keeping the previous strategy, then by ascending name. The reason is
`retained` for a continuing winner or `improved` for a new winner. With no
qualifying candidate, including an empty history, the baseline remains the
fallback (`no_eligible_candidate`).

If a previous nonbaseline strategy disappears or fails any check, `rollback`
takes priority. That call selects the baseline even if another candidate passes.
Pass the returned `selected` name as `previous` at the next evaluation.
