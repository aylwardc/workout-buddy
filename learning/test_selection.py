"""Synthetic checks for selection.py. Run with python3 -IB test_selection.py."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from selection import select


def history(n=20):
    rows = []
    for i in range(n):
        truth = 5 + i % 3
        p = dict(count=truth, full=True, all_rises=True, lost_block=False)
        rows.append(dict(exercise="Example", recording=f"set-{i}", day=f"2000010{2 + i % 4}",
                         trained_through="20000101", truth=truth, source=("said", "plan")[i % 2],
                         predictions={"original": dict(p, full=False), "trial": p}))
    return rows


def miss(row, name, by=1):
    row["predictions"][name].update(count=row["truth"] + by, full=False)


class Selection(unittest.TestCase):
    def test_default_and_json(self):
        rows = history()
        before = json.dumps(rows)
        result = select(rows)
        self.assertEqual(result["selected"], "trial")
        self.assertIsNone(result["previous"])
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
        self.assertEqual(before, json.dumps(rows))
        score = result["scores"]["trial"]
        self.assertEqual((score["sets"], score["said"], score["plan"]), (20, 10, 10))
        self.assertEqual((score["timed"], score["days"], score["counts"]), (20, 4, 3))

    def test_count_gate_uses_whole_history_and_exact_fraction(self):
        rows = history(40)
        for row in rows[:2]:
            for name in row["predictions"]:
                miss(row, name, -1)
        self.assertEqual(select(rows)["selected"], "trial")
        result = select(rows[:-1])
        self.assertEqual(result["selected"], "original")
        self.assertEqual(result["scores"]["trial"]["failures"], ["count_rate"])
        miss(rows[0], "trial", -2)
        self.assertEqual(select(rows)["scores"]["trial"]["failures"], ["large"])

    def test_a_fix_cannot_offset_a_new_miss_even_without_timing(self):
        rows = history(21)
        miss(rows[0], "original")
        miss(rows[-1], "trial")
        for p in rows[-1]["predictions"].values():
            p.update(full=None, all_rises=None, lost_block=None)
        result = select(rows)
        self.assertEqual(result["selected"], "original")
        self.assertEqual(result["scores"]["trial"]["failures"], ["new_misses"])

    def test_no_new_rise_or_block_loss(self):
        rows = history()
        base, trial = rows[0]["predictions"].values()
        trial.update(full=False, all_rises=False)
        self.assertEqual(select(rows)["scores"]["trial"]["failures"], ["new_lost_rises"])
        base.update(all_rises=False)
        trial.update(lost_block=True)
        self.assertEqual(select(rows)["scores"]["trial"]["failures"], ["new_lost_blocks"])
        base.update(lost_block=True)
        self.assertEqual(select(rows)["selected"], "trial")

    def test_only_timed_sets_supply_volume_and_diversity(self):
        rows = history(21)
        for p in rows[-1]["predictions"].values():
            p["full"] = None
        self.assertEqual(select(rows[1:])["selected"], "original")
        self.assertEqual(select(rows)["selected"], "trial")
        for row in rows[:-1]:
            row["day"] = "20000103"
        self.assertEqual(select(rows, min_days=2)["selected"], "original")
        self.assertEqual(select(rows, min_days=1)["selected"], "trial")
        same_count = [r for r in rows if r["truth"] == 5] + [rows[-1]]
        self.assertEqual(select(same_count, min_sets=1, min_days=1, min_counts=2)["selected"], "original")
        self.assertEqual(select(same_count, min_sets=1, min_days=1, min_counts=1)["selected"], "trial")

    def test_missing_set_never_helps(self):
        rows = history(21)
        del rows[0]["predictions"]["trial"]
        result = select(rows)
        self.assertEqual(result["scores"]["trial"]["failures"], ["missing"])
        self.assertEqual(result["selected"], "original")
        self.assertEqual(select([])["selected"], "original")

    def test_full_match_must_improve_even_if_counts_improve(self):
        rows = history()
        miss(rows[0], "original")
        for row in rows:
            row["predictions"]["trial"]["full"] = False
        self.assertEqual(select(rows)["scores"]["trial"]["failures"], ["no_full_gain"])

    def test_ranking_and_stability(self):
        rows = history()
        for row in rows:
            row["predictions"]["alt"] = row["predictions"]["trial"].copy()
        self.assertEqual(select(rows)["selected"], "alt")
        self.assertEqual(select(rows, previous="trial")["selected"], "trial")
        self.assertEqual(select(rows), select(rows[::-1]))
        miss(rows[0], "original")
        miss(rows[0], "trial")
        rows[0]["predictions"]["alt"]["full"] = False
        self.assertEqual(select(rows, previous="trial")["selected"], "alt")
        rows[1]["predictions"]["alt"]["full"] = False
        self.assertEqual(select(rows, previous="alt")["selected"], "trial")

    def test_regression_or_disappearance_rolls_back_before_switching(self):
        rows = history()
        for row in rows:
            p = row["predictions"]
            p["safe"] = p.pop("original")
            p["other"] = p["trial"].copy()
        miss(rows[-1], "trial")
        for previous in ("trial", "absent"):
            result = select(rows, baseline="safe", previous=previous)
            self.assertEqual((result["selected"], result["reason"], result["previous"]),
                             ("safe", "rollback", previous))
        self.assertEqual(select(rows, baseline="safe", previous="safe")["selected"], "other")

    def test_reject_leakage_mixed_evidence_and_invalid_values(self):
        for change in (dict(trained_through="20000103"), dict(trained_through="20000104"),
                       dict(trained_through=""), dict(day="20000230"), dict(day="2000-01-03"),
                       dict(exercise="Other"), dict(recording="set-0"), dict(source="model"),
                       dict(truth=True), dict(truth=0), dict(predictions={})):
            rows = history()
            rows[1].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                select(rows)
        for change in (dict(full=None), dict(all_rises=None), dict(lost_block=None),
                       dict(count=6), dict(count=5.0), dict(count=True), dict(count=-1),
                       dict(full=1), dict(all_rises=False), dict(full=False, lost_block=True)):
            rows = history()
            rows[0]["predictions"]["trial"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                select(rows)
        for options in (dict(min_sets=True), dict(min_days=0), dict(min_counts=1.5),
                        dict(previous={}), dict(baseline="")):
            with self.subTest(options=options), self.assertRaises(ValueError):
                select([], **options)

    def test_partial_rise_matches(self):
        rows = history()
        base, trial = rows[0]["predictions"].values()
        for p in (base, trial):
            p.update(full=False, all_rises=False, matched_rises=[1, 3])
        self.assertEqual(select(rows)["selected"], "trial")
        trial["matched_rises"] = [2, 3, 4]
        self.assertEqual(select(rows, previous="trial")["reason"], "rollback")
        for bad in ([0], [True], [1, 1], [6], None, [1, 2, 3, 4, 5]):
            trial["matched_rises"] = bad
            with self.assertRaises(ValueError):
                select(rows)
        del trial["matched_rises"]
        with self.assertRaises(ValueError):
            select(rows)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "example.json"
            cmd = [sys.executable, "-IB", HERE / "selection.py", path, "--previous", "trial"]
            path.write_text(json.dumps(history()), encoding="utf-8")
            self.assertEqual(json.loads(subprocess.check_output(cmd)), select(history(), previous="trial"))
            path.write_text('[{"day":1,"day":2}]', encoding="utf-8")
            failed = subprocess.run(cmd, capture_output=True, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("duplicate JSON key", failed.stderr)


if __name__ == "__main__":
    unittest.main()
