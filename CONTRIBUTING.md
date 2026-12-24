# Checking a change

Start with the [offline example](docs/example.md). For a service change, run both checks in the [operator guide](deploy/README.md#rehearse-offline), including the generated waveform when changing measurements. Use the simulated accounts. For firmware changes, follow the [kit checks](stick/install/README.md#what-to-verify) and record which checks used a simulator or a physical StickS3.

For learning changes, run the [offline training tests](learning/README.md#try-it) and include a synthetic example. Keep datasets, labels, recordings, features, model files and checkpoints out of issues and patches.

## What makes a useful report

- Describe one problem, what you expected and the shortest way to reproduce it with synthetic data.
- Include the software version, device model, browser and operating system when relevant. For sync issues, say whether the set was waiting on the stick, syncing in Today or already in the Sheet.
- For a measurement problem, include the planned and stated counts separately. Describe the movement and where the sensor was mounted. Use [the bench report](docs/mount-report.md) for fit observations.
- For a vulnerability or hosted account issue, follow [private reporting and hosted support](SECURITY.md). Keep account details, invitations, keys, pairing codes, network names and passwords, logs, screenshots and real workout files out of public reports.

Keep patches focused and include a repeatable check. Explain any change to saved data, firmware compatibility or operator setup. See the [MIT License](LICENSE). For changes to data storage or setup, describe how you tested upgrades and recovery.

## Good first contributions

- Compare the [two synthetic sets](docs/demo.html) with keyboard navigation or a screen reader. Improve one unclear control and explain how to verify it.
- Add a generated workout with a deliberate pause and a test that checks how it affects phase boundaries. Keep the later day separate from training.
- Rehearse the [local service](deploy/README.md#rehearse-offline) on a clean machine. Document the first missing prerequisite and the command that verified the fix.

The [automated checks](.github/workflows/checks.yml) run only synthetic inputs. No account credentials or real device are needed.
