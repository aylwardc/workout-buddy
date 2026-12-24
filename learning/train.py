"""Offline, single-exercise training from labelled Lift recordings."""
import argparse
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / d) for d in ("learning", "lift", "stick-server")]
from netlab import fusion_model, fusion_signals, personal_model, phase_count, redundancy_fit
from netloop import both
import liftfiles
import synth


def synthetic(folder):
    """Generate raw recordings with known phases, including a count-only example."""
    rows = []
    for i, count in enumerate((3, 5, 4, 6)):
        name = f"sample-{i}.bin"
        up, down = .8 + .08 * i, 1.2 - .05 * i
        synth.make(str(folder / name), synth.squat_set(count, down_s=down, up_s=up), seed=i)
        row = dict(file=name, day=f"2000-01-0{1 + i // 2}", count=count)
        if i != 2:
            starts = [3 + j * (down + up) for j in range(count)]
            row["lifts"] = [[t + down, t + down + up] for t in starts]
            row["lows"] = [[t, t + down] for t in starts]
        rows.append(row)
    return rows


def example(path, row):
    arr = fusion_signals.motion(path)
    fs, count = arr["fs"], row["count"]
    if type(count) is not int or count < 1:
        raise ValueError("Supply a positive integer count")
    marks = None
    if "lifts" in row or "lows" in row:
        marks = {key: row[key] for key in ("lifts", "lows")}
        if len(marks["lifts"]) != count or len(marks["lows"]) > count:
            raise ValueError("Check the number of annotated phases")
        end = 0
        for a, b in sorted(marks["lifts"] + marks["lows"]):
            if not max(0, end - 1e-9) <= a < b <= arr["x"].shape[1] / fs + .05:
                raise ValueError("Check phase order, overlap and duration")
            end = b
    d = both.label(arr["x"][0] * .5, arr["x"][1] * 3, fs, marks, count)
    if not marks and "finish" in row:
        y = personal_model.swing_labels(arr, count, row["finish"])
        if y is not None:
            d["y"] = y
            d["w"].fill(1)
    d["rich"] = fusion_model.inputs(arr)
    return redundancy_fit.without_copy(d)


def dataset(folder, rows):
    data, labels = {}, {}
    for row in rows:
        day = date.fromisoformat(row["day"]).isoformat()
        path = (folder / row["file"]).resolve()
        if path.suffix != ".bin" or not path.is_relative_to(folder.resolve()):
            raise ValueError("Expected a local .bin recording under the manifest directory")
        # A corrected answer or a renamed copy must not put the same motion in two splits.
        raw = path.read_bytes()
        h = liftfiles.header(raw)
        start = h["header_bytes"]
        key = hashlib.sha256(raw[start:start + 12 * h["samples"]]).hexdigest()
        if key in data:
            raise ValueError("Repeated recording")
        d = data[key] = example(path, row)
        labels[key] = dict(group="exercise", day=day, timed=bool(d["w"].any()))
    return data, labels


def fit(data, keys, rich, steps):
    return [personal_model.train(data, keys, seed, rich, steps) for seed in both.SEEDS]


def count(models, d, rich):
    if rich:
        return phase_count.predict(models, d)
    return personal_model.predict(models, d, False)


def predict(weights, recording, rich):
    models = [personal_model.load(weights / f"seed-{s}.pt", s, rich) for s in both.SEEDS]
    arr = fusion_signals.motion(recording)
    d = redundancy_fit.without_copy(dict(x=arr["x"][:2], rich=fusion_model.inputs(arr), fs=arr["fs"]))
    return count(models, d, rich)


def run(data, labels, rich, steps, output=None):
    """Score each day before fitting current weights on all eligible sets."""
    tested = exact = 0
    for _, day, earlier, test in personal_model.folds(labels):
        if not earlier:
            continue
        if day is None and output is None:
            continue
        models = fit(data, earlier, rich, steps)
        if day is None:
            import export
            output.mkdir(mode=0o700)
            for seed, model in zip(both.SEEDS, models, strict=True):
                torch.save(model.state_dict(), output / f"seed-{seed}.pt")
                export.write(model, output / f"seed-{seed}.lnt")
            print(f"Saved three local models trained on {len(earlier)} sets")
            continue
        for key in test:
            prediction = count(models, data[key], rich)
            exact += int(prediction["count"] == data[key]["n"])
            tested += 1
    if tested:
        print(f"Earlier-day evaluation: {exact}/{tested} exact")
    else:
        print("No eligible later day for evaluation")
    return exact, tested


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo", action="store_true")
    source.add_argument("--manifest", type=Path)
    source.add_argument("--predict", type=Path, help="one .bin recording, no label")
    parser.add_argument("--weights", type=Path, help="your own directory of saved checkpoints")
    parser.add_argument("--model", choices=("rich", "both"), default="rich")
    parser.add_argument("--steps", type=int, default=both.STEPS)
    parser.add_argument("--output", type=Path, help="new directory outside the source tree")
    args = parser.parse_args()
    if args.predict:
        if not args.weights or args.output or args.predict.suffix != ".bin":
            parser.error("prediction needs a .bin file and --weights, without --output")
        result = predict(args.weights, args.predict, args.model == "rich")
        print(f"Predicted count: {result['count']} (estimate {result['estimate']})")
        return
    if args.weights:
        parser.error("training starts from scratch, use --weights only with --predict")
    if args.steps < 1:
        parser.error("steps must be positive")
    if args.output:
        args.output = args.output.resolve()
        if args.output.is_relative_to(ROOT) or args.output.exists():
            parser.error("choose a new output directory outside the project")
    with tempfile.TemporaryDirectory() as tmp:
        if args.demo:
            print("Synthetic training check only")
            folder = Path(tmp)
            rows = synthetic(folder)
        else:
            folder = args.manifest.resolve().parent
            rows = json.loads(args.manifest.read_text())
        data, labels = dataset(folder, rows)
        if sum(v["timed"] for v in labels.values()) < 2:
            parser.error("need at least two sets with timing labels")
        run(data, labels, args.model == "rich", args.steps, args.output)


if __name__ == "__main__":
    main()
