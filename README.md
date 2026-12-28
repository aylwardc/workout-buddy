# Workout Buddy

I want to ask my AI coach “Should I do another set?” without spending my rest period typing out the last one.

I strapped an M5Stack StickS3 to my barbell. This small ESP32 board records acceleration and rotation. Once the set syncs, my coach can read the estimated speed of each rep while I rest.

Open [the interactive article](docs/index.html) in a browser after extracting the project. It includes a seven-rep incline press replay, a video check of the stick’s measurements and nine simulated screen designs.

## Four sets of five at 135 lb

On Sunday my fourth set of bench presses took two seconds less than the first. The final press was slower.

| Set | Duration | Fastest press | Last press | Speed loss |
| --- | ---: | ---: | ---: | ---: |
| 1 | 10.53 s | 0.47 m/s | 0.44 m/s | 7% |
| 2 | 8.72 s | 0.45 m/s | 0.38 m/s | 16% |
| 3 | 8.06 s | 0.47 m/s | 0.38 m/s | 19% |
| 4 | 8.52 s | 0.46 m/s | 0.36 m/s | 23% |

These are my lifts, with the counts supplied by the plan. Speed loss compares the last press with the fastest before rounding.

I spent about 1.5 seconds paused at the top between reps on set one and 0.12 seconds on set four. Now I can ask my coach, “Do I usually lose that much speed when I shorten the pauses?” It can check my earlier sets. I still have to tell it how tired I felt.

The coach can write a weekly program and send today’s plan to the stick with my approval. I keep the program and rep data in my own Google Sheet. I can connect a different coach through MCP and keep the same history. Raw recordings and replays stay on the server.

I also trained a neural net on my workouts to count reps on the stick. The [training pipeline](learning/README.md) is included here. On-device neural counting and the custom screens below are experiments in my private build.

## Tell the coach where a rep starts

If I lift the bar to my shoulders once before a press, that pickup is setup. If I start
the press at shoulder height, there is no pickup. I can save both variations in Today
or tell my coach through MCP. I can also describe a side change or the final set-down.

When a plan or weekly program needs a key detail, the tool returns one suggested
question first. I can answer or skip it and keep training. The coach should save
only confirmed answers. I can correct a single recording without changing future
workouts. These descriptions give the coach context. They do not change the count
or prove where a rep began.

## When a set arrives late

If my second set uploads after my third, the coach can flag the missing recording.
Once it arrives, the coach can see the sets in recording order. A gap between
recordings can include time I spent lifting, so I still confirm my rest when it
matters. The coach can also see where a rep count came from, when I first crossed
a speed loss mark and how I finished the set.

I can ask my coach which earlier sets had the same load and rep count.
With two recording IDs it can also explain why a set was left out.
If I report two blocks of two reps in one recording, the coach keeps
the total of four without inventing separate speeds.

[Read compact history and upgrade the connector](deploy/README.md#compact-set-history).
The stick can keep its current firmware.

## Letting the coach design the screen

I gave two models the same squat workout and let them generate the interface on the fly. These are simulated displays during the same rest interval.

| Cable car | Breathing timer |
| --- | --- |
| ![A cable car tracks sets above a rest timer](docs/cable-car-rest.png) | ![Breathing cue inside a rest timer](docs/breathing-rest.png) |
| Side opens the plan | Side adds 15 seconds |

## Train a rep counter

On Linux x86-64 with Python 3.12, venv and Bash, run this from the extracted project. It installs CPU dependencies into a local environment, generates two days of motion, trains three models and tests them on the second day.

```sh
bash learning/demo.sh
```

The [training guide](learning/README.md) covers the smaller network, the phase check, your own recordings and C++ inference. This offline experiment starts from scratch. The standard workout log uses a stated count or the plan.

## Project notes

| Goal | Start here |
| --- | --- |
| Inspect a synthetic workout offline | [Walkthrough](docs/demo.html) · [Replay](docs/replay.html) · [Example data](docs/example.md) |
| Understand the measurement and its limits | [What happened on rep four?](docs/build-log.md) |
| Train a neural rep counter locally | [Synthetic workout and training guide](learning/README.md) |
| Record a set with an invitation | [First workout](docs/README.md) · [Troubleshooting](docs/troubleshooting.md) |
| Run the isolated service rehearsal or set up a Linux instance | [Operator guide](deploy/README.md) |
| Build an installer for your own service | [StickS3 build and USB recovery](stick/install/README.md) |
| Check a change or report a bug | [Contributing](CONTRIBUTING.md) |
| Report a vulnerability or get account help | [Private reporting and hosted support](SECURITY.md) |

The hosted pilot is invitation-only. Ask your operator which setup steps are enabled. The browser installer and first-time setup still need a full trial with a new lifter. A factory-new stick requires desktop Chrome or Edge and a USB-C data cable once. Subsequent updates can arrive over Wi-Fi.

An independent deployment needs its own HTTPS origin, Google OAuth client, Sheets API access and operator. Build the firmware for that same origin. A first installation erases the stick, including any unsent sets. Skip the installer if you only want to try the example.

## Run an isolated check

On Linux with Python 3.12, Bash and GNU core utilities, run these commands from the extracted project root as a regular user.

```sh
python3 -IB deploy/prepare.py deploy/example.json
python3 -IB deploy/smoke.py
```

The first command validates the example configuration. The second starts temporary services on loopback, simulates two accounts and a stick, and checks access, backup, rollback and restore. Both remove their temporary files. The [measurement rehearsal](deploy/README.md#rehearse-offline) also generates a motion recording, corrects a count and checks the resulting replay.

## How it works

```mermaid
flowchart LR
    C[Coach you authorize] <-->|MCP| S[Workout Buddy service]
    S -->|Dated plan| B[StickS3]
    B -->|Motion samples| S
    S <-->|Plan and training log| G[Google Sheet in your Drive]
    S <-->|Replay and corrections| T[Today on your phone]
```

1. A coach app connects through MCP. With your approval it writes a dated plan to the Google Sheet the service created in your Drive.
2. The stick reads the plan. You start and stop the recording with a button. It holds unsent motion files for retry. An upload receipt can arrive before the analysis is ready.
3. The service processes each account's recording, writes set and rep rows and produces a replay. Today and the coach use the same log. A correction updates the existing set.

A lifter-confirmed count takes priority. Otherwise the plan supplies an assumption. Without either, the count is unknown. Automatic counting and machine measurements remain experimental. A replay illustrates measured motion and cannot establish your form. Results from one lifter do not establish accuracy for others.

## Your data

The operator holds account identifiers, Google access grants, device pairings, connected app permissions, motion files, logs, replays and backups. Review their retention and deletion terms before joining. A connected coach can read and change your log. Check the account and app code in Today before allowing changes.

If the service goes offline, you can still read the Sheet in Drive. Replays, Today, the connector and uploads depend on the service. Removing a visible set leaves its raw recording on the server. Contact the operator about removal, including backups. Disconnecting a coach or erasing a stick does not delete server data.

## License and contents

The [MIT License](LICENSE) covers the original Workout Buddy software, firmware source, accompanying documentation and synthetic example in this archive. Dependencies have their [own terms](THIRD_PARTY_NOTICES.md).

You can run the example and service without a trained neural network. The [optional learning tools](learning/README.md) include the neural network source, training and evaluation pipeline, model exporter and C++ inference example under the same MIT license. Generate synthetic recordings or train locally on your own. The bench replays use rounded height estimates and relative timing. The archive excludes personal datasets, profiles, recordings and pretrained weights. Hardware designs and prebuilt firmware are also separate.
