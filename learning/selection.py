"""Compare frozen predictions for one exercise. See selection.md for the schema."""

import argparse
from datetime import date
import json


_FLAGS = ("full", "all_rises", "lost_block")


def _label(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


def _positive(value):
    return type(value) is int and value > 0


def _day(value):
    if not isinstance(value, str) or len(value) != 8 or not value.isascii() or not value.isdigit():
        raise ValueError("expected YYYYMMDD")
    return date(int(value[:4]), int(value[4:6]), int(value[6:]))


def _validate_predictions(predictions, baseline, truth, i):
    if not isinstance(predictions, dict) or baseline not in predictions:
        raise ValueError(f"row {i} requires a baseline prediction")
    references = set()
    for name, p in predictions.items():
        if not _label(name) or not isinstance(p, dict) or not _positive(p.get("count")):
            raise ValueError(f"row {i} requires named predictions with positive counts")
        if any(k not in p or (p[k] is not None and type(p[k]) is not bool) for k in _FLAGS):
            raise ValueError(f"row {i} requires boolean or null review flags")
        indexed = "matched_rises" in p
        references.add((indexed, *(p[k] is not None for k in _FLAGS)))
        if indexed:
            ids = p["matched_rises"]
            if (not isinstance(ids, list) or any(not _positive(j) or j > truth for j in ids)
                    or len(set(ids)) != len(ids) or p["all_rises"] != (len(ids) == truth)):
                raise ValueError(f"row {i} requires consistent one-based rise indices")
        if p["full"] and (p["count"] != truth or p["all_rises"] is False or p["lost_block"]):
            raise ValueError(f"row {i} has a contradictory full match")
        if p["lost_block"] and p["all_rises"]:
            raise ValueError(f"row {i} lost a block but retained every rise")
    if len(references) != 1:
        raise ValueError(f"row {i} must use the same references across strategies")


def _validate(rows, baseline):
    if not isinstance(rows, list):
        raise ValueError("expected a list of sets")
    recordings = set()
    names = {baseline}
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or not _label(row.get("exercise")):
            raise ValueError(f"row {i} requires an exercise")
        if row["exercise"] != rows[0]["exercise"]:
            raise ValueError(f"row {i} requires a single common exercise")
        if not _label(row.get("recording")) or row["recording"] in recordings:
            raise ValueError(f"row {i} requires a unique recording")
        recordings.add(row["recording"])
        if _day(row.get("trained_through")) >= _day(row.get("day")):
            raise ValueError(f"row {i} requires strictly earlier training")
        if not _positive(row.get("truth")) or row.get("source") not in ("said", "plan"):
            raise ValueError(f"row {i} requires a positive said or plan count")
        predictions = row.get("predictions")
        _validate_predictions(predictions, baseline, row["truth"], i)
        names.update(predictions)
    return names


def _score(rows, name, baseline):
    score = dict(sets=0, missing=0, said=0, plan=0, exact=0, large=0, new_misses=0,
                 new_lost_rises=0, new_lost_blocks=0, timed=0, full=0)
    days, counts = set(), set()
    for row in rows:
        base = row["predictions"][baseline]
        p = row["predictions"].get(name)
        if p is None:
            score["missing"] += 1
            continue
        error = abs(p["count"] - row["truth"])
        score["sets"] += 1
        score[row["source"]] += 1
        score["exact"] += error == 0
        score["large"] += error >= 2
        score["new_misses"] += error != 0 and base["count"] == row["truth"]
        if "matched_rises" in base:
            score["new_lost_rises"] += not set(base["matched_rises"]).issubset(p["matched_rises"])
        else:
            score["new_lost_rises"] += base["all_rises"] is True and p["all_rises"] is False
        score["new_lost_blocks"] += base["lost_block"] is False and p["lost_block"] is True
        if p["full"] is not None:
            score["timed"] += 1
            score["full"] += p["full"]
            days.add(row["day"])
            counts.add(row["truth"])
    return dict(score, days=len(days), counts=len(counts))


def select(rows, *, baseline="original", previous=None, min_sets=20, min_days=3, min_counts=3):
    """Return a JSON-safe decision over all supplied history. Raise ValueError on invalid evidence."""
    if not _label(baseline) or (previous is not None and not _label(previous)):
        raise ValueError("expected strategy names")
    if not all(_positive(n) for n in (min_sets, min_days, min_counts)):
        raise ValueError("minima must be positive integers")
    names = _validate(rows, baseline)
    if previous is not None:
        names.add(previous)
    scores = {name: _score(rows, name, baseline) for name in sorted(names)}
    eligible = []
    for name, s in scores.items():
        if name == baseline:
            continue
        failures = [key for key in ("missing", "large", "new_misses", "new_lost_rises",
                                    "new_lost_blocks") if s[key]]
        if 20 * s["exact"] < 19 * s["sets"]:
            failures.append("count_rate")
        if s["timed"] < min_sets or s["days"] < min_days or s["counts"] < min_counts:
            failures.append("insufficient_timing")
        if s["full"] <= scores[baseline]["full"]:
            failures.append("no_full_gain")
        s["failures"] = failures
        if not failures:
            eligible.append(name)

    selected, reason = baseline, "no_eligible_candidate"
    if previous not in (None, baseline) and previous not in eligible:
        reason = "rollback"
    elif eligible:
        selected = min(eligible, key=lambda n: (-scores[n]["full"], -scores[n]["exact"],
                                                n != previous, n))
        reason = "retained" if selected == previous else "improved"
    return dict(selected=selected, reason=reason, previous=previous, scores=scores)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="JSON array of sets")
    parser.add_argument("--baseline", default="original")
    parser.add_argument("--previous")
    args = parser.parse_args()
    try:
        with open(args.file, encoding="utf-8") as file:
            rows = json.load(file, object_pairs_hook=_unique)
        print(json.dumps(select(rows, baseline=args.baseline, previous=args.previous), indent=2))
    except (OSError, ValueError) as error:
        parser.error(str(error))
