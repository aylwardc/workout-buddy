# Workout Buddy first install

Use this kit only on a **new or expendable M5Stack StickS3**. Check the label on the case.
The [StickS3 hardware guide](https://docs.m5stack.com/en/core/StickS3) shows the Power
button and download mode. A StickC, StickC Plus or another ESP32-S3 board is incompatible.

**The first install erases all flash.** It removes factory software, credentials, settings,
pairing and any unsent sets. Stop if you need anything on the device. Use the normal update
feature for a working stick. Reinstalling cannot recover lost recordings or revoke a pairing
on the service.

The hosted pilot requires an invitation. An independent operator needs a configured HTTPS
service and a provisioned account there. Installing firmware grants no access. Check which
service you trust before installing, since that service will handle pairing, uploads and updates.

## Let the coach guide setup

1. Open your invitation, choose the Google account for your workout log and
   continue to Today after consent. If you already have access, choose **Open setup
   in Today** on the installer or open `/today?setup=1` on your service.
2. Tap **Copy setup prompt** in Today or on the pairing screen after checking
   **Paired as**. Paste it into a chat you trust. The chat can use an existing
   connection, start one or guide you through adding it. If asked for a server
   URL, expand **Need just the MCP address?** Choose the same Google account.
3. Review access yourself. Compare the masked account and four-character app
   code from `whoami` with Today or the approval page before confirming.
   If either differs, stop and switch connections. Keep passwords, QR codes
   and tokens out of chat.

You can follow the instructions yourself. If your stick is already running
Workout Buddy for this service, skip installation and continue with Wi-Fi.
A coach can guide the first pairing without permission to control the stick.
You choose the account, grant access, select the USB device, confirm the erase,
enter the Wi-Fi password and turn the stick during calibration. Once paired,
your coach can check the latest report, send a plan you approve and verify a set.

## Install from a complete kit

A factory-new stick needs a computer once. It cannot fetch Buddy over Wi-Fi
until compatible firmware is running. Later updates can arrive over Wi-Fi.

1. In desktop Chrome or Edge, sign in to the same service as on your phone.
   Open **Today → Stick** and follow the installer link, or open `/install/`
   on that service. For a standalone kit use HTTPS or localhost with
   [Web Serial](https://developer.mozilla.org/en-US/docs/Web/API/Serial) enabled.
   Use a USB-C **data** cable and close any serial monitor. Disconnect other boards.
   Check the version and service shown. If either is unfamiliar, stop.
2. Connect the StickS3. Hold Power until the green LED blinks, then release. Confirm the
   case label on the page, choose **Choose USB port** and select the USB serial device.
   If uncertain, cancel. You can also cancel the final erase prompt. No flash is changed
   before confirmation. Press Power once to leave download mode.
3. At the erase prompt, check the version and service again. Once you accept, keep the
   tab open and USB connected. Wait for verification of all four files. A progress bar or
   a completed download alone does not mean the stick has booted.

## Join Wi-Fi and pair

1. Scan the Wi-Fi code on the stick and tap **Join**. If the page stays closed,
   open `http://192.168.4.1/` while connected to the stick.
2. Choose a 2.4 GHz network. Open networks join immediately. For a protected
   network, enter its password only on the local setup page.
3. Once your phone is online again, tap **Pair this stick**.
   If the setup page closes or the stick restarts, scan the pairing
   QR on the stick instead. Check the service and device name before signing in with
   your invited account. Keep the QR codes and pairing link private.
   You can return via **Settings → Wi-Fi → Add a network** or **Settings → Pair**.
   Check **Settings → Version** against the install page.

## Calibrate and record a set

1. Check **Paired as** on the stick. In the coach chat, check for a recent
   report from this stick. If several are listed, check the version under
   **Settings → Version** and confirm which stick you are using.
2. Open **Lift**. If prompted, press Front to calibrate. Rest the stick on a
   steady table. Wait for a beep before turning it each time. Finish with the
   screen down. When you hear the last cue, pick up the stick. A double beep
   means calibration was saved. If you hear only one, check the screen for
   what to try again.
3. Tell your coach when you want to train and what equipment you have. Approve
   what to save. A weekly schedule is optional. Lift needs a plan for that date.
4. In Lift, press Front on **No plan** or **Plan done** to refresh. If a set is displayed, hold Front to refresh. Check the exercise on
   the screen. Press Front to start the countdown and Front again to stop.
   If sync is pending, keep the stick online or use **Today → Stick** in Bluefy.
   Leave the recording on the stick and wait for the receipt.
5. Ask the coach to check the saved set and offer the replay. If the chat
   opens a separate browser, choose **Copy replay link** and paste it into
   the browser where you use Today. You can also tap **Replay** on the set
   in Today. A replay link always requires access to the matching account.

Coach permissions start off. You can complete setup
using the stick’s buttons. To let one app sync without opening Coach control, match
the four characters beside the app in Today to the code the coach reports and
grant only sync. **Settings → Coach control** with Front gives temporary access.
Starting calibration remotely and updating firmware each require local confirmation.

## Troubleshooting and USB recovery

- **No version or missing file.** Get the whole kit again. Do not mix versions. Check that
  the server returns JavaScript for `.mjs` and real files for the manifest and images.
  Opening `index.html` from disk is unsupported.
- **No port, denied or busy.** Check browser and OS serial permissions. Close other tabs
  and flash tools. Try a different data cable and a direct USB port. Repeat the Power
  step before choosing the port again. No Wi-Fi connection is required for recovery.
- **Wrong hardware or protected chip.** Stop. The installer checks the ESP32-S3 package,
  memory and protection flags. Those checks cannot identify the board itself. Never
  bypass a mismatch or select another device just to make the chooser proceed.
- **Failed, interrupted or unverified write.** Wait for the error, close the installer,
  reconnect by USB, enter download mode again and retry the whole verified kit.
  If verification succeeded but the screen stays dark, press Power once to reset.
  If the failure repeats, record the version, browser and step. Omit device IDs,
  credentials, QR codes and workout data when asking for help.

For an experienced operator recovering a confirmed blank StickS3 after a failed write,
the same four files work with [esptool](https://docs.espressif.com/projects/esptool/en/latest/esp32s3/esptool/basic-commands.html)
5.3.1. Close the browser tab and enter download mode. In the trusted kit directory
verify the checksums first. Set `PORT` to the identified device. Confirm the chip package
and 8 MB flash with `flash-id` before the last command. The last command **erases everything**
and lacks the browser's extra checks. Never use it after a hardware or protection warning.

```sh
sha256sum -c SHA256SUMS
esptool --chip esp32s3 --port "${PORT:?identify the StickS3 port first}" flash-id
# Re-enter download mode after the reset. Check the port again before erasing.
esptool --chip esp32s3 --port "${PORT:?identify the StickS3 port first}" write-flash --erase-all @flash_args
```

## Build an independent kit

Use Linux, Python 3.12 with Pillow 12.3.0, Arduino CLI 1.6.0, Node 22 and npm 10. Start in `stick/install/`
in a clean source tree. Use a separate Arduino data directory and sketchbook if you
already have a toolchain. The [ESP32 package index](https://docs.espressif.com/projects/arduino-esp32/en/latest/installing.html)
and npm require network access for initial installation. The build uses the installed
tools locally. Set `ARDUINO_CLI` to an absolute executable path if needed.

```sh
# Install the system fonts-liberation package first (Liberation Sans 2.1.5).
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install Pillow==12.3.0
index=https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli core update-index --additional-urls "$index"
arduino-cli core install esp32:esp32@4.0.0 --additional-urls "$index"
arduino-cli lib update-index
arduino-cli lib install M5GFX@0.3.1 M5Unified@0.3.1
npm ci --ignore-scripts --no-audit --no-fund
```

Use your service's exact public origin. The example domain below is fictional and cannot
pair. Supply lowercase HTTPS, a DNS name and an optional port, without credentials, a path,
a trailing slash, query or fragment. The 64-character limit leaves room for `/pair?c=`
and the eight-character code. The stick verifies TLS against the core's built-in roots.
The service must return pairing links at the same origin, including any explicit port.
For the portable Linux kit, use its exact configured origin on the default HTTPS port
without typing a port number. Choose a unique UTC release minute (`YYYYMMDD-HHMM`) and a new output directory.

```sh
python3 release.py build --origin https://buddy.example.org --version 20261223-1200 ../build/kit
python3 release.py verify ../build/kit
python3 check.py ../build/kit
(cd ../build/kit && sha256sum -c SHA256SUMS)
```

The builder generates fonts_data.h locally using Pillow and the installed fonts. It copies only the files in [sketch.txt](sketch.txt) from `stick/` and reads
`board.conf`. It creates release-only tester headers and the build time in temporary
storage. No Git history, private headers, user settings, device, server or update feed
is required. The generator never uploads anything. It refuses to replace an existing kit.
For a repeatability check, build twice into fresh directories with identical source, tools,
origin and version. Compare the two `SHA256SUMS` files with `cmp`.

For a hosted install, give the complete kit to the service operator for
verification and staging. For a local rehearsal serve **only** the generated
directory. Run
`python3 -m http.server 8000 --bind 127.0.0.1 --directory ../build/kit` and open
`http://127.0.0.1:8000/`. Stop the server with Ctrl+C. The kit includes the pinned
[esptool-js](https://github.com/espressif/esptool-js) bundle and its browser notices.
A standalone kit needs no CDN or service call. Use a trusted distribution channel.
Checksums detect damaged or mismatched files, but do not authenticate the publisher.
Review firmware redistribution rights, font sources and notices separately before sharing.

## What to verify

`flash_args` comes from the Arduino build. The generator parses it, checks the image
headers and embedded SHA-256 digests, matches the binary partition table to
`partitions.csv`, checks both 3 MiB app slots and reconstructs the full padded 8 MiB
image for comparison with Arduino's merged output. The manifest records the layout,
service, release mark's version, SHA-256 hashes and MD5 values for the chip's readback
command. The page checks the manifest digest and each download before offering USB.

| Build file | Offset for this target | Purpose |
| --- | --- | --- |
| `stick.ino.bootloader.bin` | `0x0000` | ESP32-S3 bootloader |
| `stick.ino.partitions.bin` | `0x8000` | Sketch partition table |
| `boot_app0.bin` | `0xe000` | Initial OTA slot selection |
| `stick.ino.bin` | `0x10000` | Tester release in app0 |

`verify` rechecks the kit against this source revision. `check.py` also runs negative
tests and the shipped JavaScript against simulated USB in Node. Neither opens a port.
Review the [third-party components](../../THIRD_PARTY_NOTICES.md) before distributing a kit.
Before release, rehearse on a separate blank StickS3. Verify cancellation, detection,
erase, boot, an unplugged restart, the on-screen version, setup, independent pairing,
and USB recovery after a failed write. Check subsequent updates separately with the
service operator. Offline checks cannot establish those results.
