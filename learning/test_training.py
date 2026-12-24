"""Run in a clean source archive. Only generated inputs and temporary outputs."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import train
from netlab import personal_model, phase_count, redundancy_fit


class Training(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        cls.rows = train.synthetic(cls.folder)
        cls.data, cls.labels = train.dataset(cls.folder, cls.rows)
        cls.infer = cls.folder / "infer"
        subprocess.run(["c++", "-std=c++17", "-O2", HERE / "infer.cpp", "-o", cls.infer], check=True)

    def test_split(self):
        first, later, full = personal_model.folds(self.labels)
        self.assertFalse(first[2])
        self.assertEqual(set(later[2]), set(first[3]))
        self.assertEqual(len(later[3]), 2)
        self.assertTrue(set(later[2]).isdisjoint(later[3]))
        self.assertIsNone(full[1])
        self.assertEqual(set(full[2]), set(self.data))
        self.assertEqual(sum(d["w"].any() for d in self.data.values()), 3)

    def test_duplicate_recording(self):
        row = self.rows[0]
        with self.assertRaisesRegex(ValueError, "Repeated"):
            train.dataset(self.folder, [row, dict(row, day="2000-01-03")])

    def test_duplicate_speed(self):
        x = np.ones((11, 25), dtype="float32")
        self.assertFalse(redundancy_fit.without_copy(dict(rich=x))["rich"][2].any())
        x[2, 0] = 0
        self.assertIs(redundancy_fit.without_copy(dict(rich=x))["rich"], x)

    def test_phase_count(self):
        lifts = [(0, 1), (2, 3)]
        self.assertEqual(phase_count.decide(3, lifts, [(1, 2), (3, 4)])["count"], 2)
        self.assertEqual(phase_count.decide(3, lifts, [(3, 4), (4, 5)])["count"], 3)
        self.assertEqual(phase_count.decide(4, lifts, [(1, 2), (3, 4)])["count"], 4)

    def test_training_and_export(self):
        for rich in (True, False):
            with self.subTest(rich=rich):
                output = self.folder / ("rich" if rich else "both")
                _, tested = train.run(self.data, self.labels, rich, 2, output)
                self.assertEqual(tested, 2)
                # Reload all members on an unlabelled recording.
                path = self.folder / "unseen.bin"
                train.synth.make(str(path), train.synth.squat_set(5), seed=42)
                self.assertTrue(np.isfinite(train.predict(output, path, rich)["estimate"]))
                model = personal_model.load(output / "seed-0.pt", 0, rich)
                features = self.folder / "input.f32"
                result = self.folder / "output.f32"
                weights = output / "seed-0.lnt"
                cmd = [self.infer, weights, features, result]
                for length in (121, 1027):
                    x = np.random.default_rng(7).normal(size=(1, 11 if rich else 2, length)).astype("<f4")
                    x.tofile(features)
                    with torch.no_grad():
                        t = torch.from_numpy(x)
                        density, logits = model(t, torch.ones(1, length)) if rich else model(t)
                    subprocess.run(cmd, check=True, capture_output=True)
                    actual = np.fromfile(result, "<f4").reshape(4, length)
                    expected = np.vstack((density.numpy(), logits[0].numpy()))
                    np.testing.assert_allclose(actual, expected, rtol=1e-5, atol=1e-5)
                weights.write_bytes(weights.read_bytes()[:-1])
                self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
