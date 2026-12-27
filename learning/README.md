# Train a rep counter

Start with a synthetic workout. The trainer generates four Lift recordings, reads the raw accelerometer and gyroscope samples, trains on day one and evaluates day two. All steps run locally. You can use a CPU without a stick, account or service.

## Try it

From the extracted project root, use Python 3.12 with venv and Bash. Run one command for the full synthetic workout.

```sh
bash learning/demo.sh
```

The first run downloads [PyTorch and NumPy](requirements.txt) into `learning/.venv`. On Linux x86-64 it selects the CPU build to avoid GPU packages. The demo generates four recordings in temporary storage and deletes them when it finishes. Subsequent runs reuse the environment. To try the fast version and verify C++ inference, install a C++17 compiler named `c++` and run the following.

```sh
bash learning/demo.sh --steps 5
. learning/.venv/bin/activate
python -IB learning/test_training.py
```

Five updates check the wiring. Even a score of zero is possible. Omit `--steps` for 500 updates per member per fit. Add `--model both` to try the two-channel model. The synthetic example checks the code and cannot measure performance on real workouts.

## Train on your own recordings

Activate the environment with `. learning/.venv/bin/activate`. Keep one person's recordings for **one exercise** in a private directory outside this project. Put a JSON file named `sets.json` next to the original Lift `.bin` files. Here is a fictional example with times in seconds from recording start.

```json
[
  {"file":"a.bin","day":"2000-01-01","count":2,
   "lifts":[[3,4],[5,6]],"lows":[[4,5],[6,7]]},
  {"file":"b.bin","day":"2000-01-01","count":2,
   "lifts":[[3.2,4.3],[5.3,6.5]],"lows":[[4.3,5.3],[6.5,7.5]]},
  {"file":"c.bin","day":"2000-01-02","count":3}
]
```

Use verified counts. Include every lifting interval and the known lowering intervals, or omit both lists to teach the total alone. Mark a distinct local day for each workout date. For a swinging machine, you can supply a reviewed `"finish"` in seconds instead of intervals. The trainer uses those phases only if the rotation signal and number of complete returns agree with the annotation.

```sh
python -IB learning/train.py --manifest ~/my-lift/sets.json --output ~/my-lift/run-1
python -IB learning/train.py --predict ~/my-lift/new.bin --weights ~/my-lift/run-1
```

The output directory must be new. Use the same model choice for training and prediction. Only load checkpoints you created. Never share recordings, manifests, labels, features or learned weights in issues or commits.

Each evaluation trains from scratch on strictly earlier days with at least two timed sets in the training portion. Identical raw samples cannot appear twice. The score counts exact matches on eligible later sets. The optional final fit uses **all** labelled sets for future predictions. Rerunning that fit on its own training recordings gives no independent evidence. Keep a later workout untouched when tuning a rule.

## How the models work

- [Signal processing](netlab/fusion_signals.py) estimates movement along the main axis, vertical motion, sideways acceleration, rotation rates and swing. It uses the recording without a planned count.
- [Both](netloop/both.py) trains a [dilated convolutional network](netloop/net.py) on speed and acceleration. One output estimates rep density, which sums to the count. The other labels each sample as lifting, lowering or neither.
- [Fusion](netlab/fusion_model.py) learns how strongly to use eleven input channels. [Duplicate speed suppression](netlab/redundancy_fit.py) zeros a repeated channel. The [trainer](netlab/personal_model.py) varies pace, amplitude and noise, masks padding and leaves unknown phases out of the phase loss.
- Three seeded models vote. For Fusion, the [phase check](netlab/phase_count.py) replaces the rounded mean with the number of alternating lift and return pairs only when the two counts differ by one. A matching count says little about the accuracy of individual phase boundaries.

## Export and compare

Each fit saved with `--output` produces three PyTorch state dictionaries and three matching float32 `.lnt` files. [The test](test_training.py) compiles [the C++ example](infer.cpp) and compares density and all phase logits to PyTorch on short and long inputs.

```sh
c++ -O2 -std=c++17 learning/infer.cpp -o /tmp/buddy-infer
/tmp/buddy-infer seed-0.lnt features.f32 result.f32
```

Supply your own paths. A feature file holds one unpadded, channel-major array of little-endian float32 values, with two rows for Both or eleven for Fusion. See `train.example` for normalization and `test_training.py` for writing the array. The four output rows contain density and the three phase logits for one member. Combine members in Python to get the final count.

This is an offline experiment. The regular firmware and hosted service do not import these files. The release contains no starter checkpoints, datasets, automatic account training jobs or model delivery service. The local trainer starts with seeded initialization, so results from a separately trained personal system are not a benchmark for this package.

## Choose a model per exercise

Once you have predictions from different models on the same later workouts,
[compare the models and roll back regressions](selection.md). The selector checks
rep totals and timing separately. Try the example with Python alone. You supply
your own reviewed history and decide where to use the result. Existing firmware,
saved recordings and model files are unchanged.
