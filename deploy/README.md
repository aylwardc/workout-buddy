# Run a private Workout Buddy instance on Linux

Start with the offline rehearsal. It leaves the host's users, services and configuration alone.
An installation is a separate operator task for **one dedicated, clean host**. The service
uses one Google Sheet per account, operator invitations and a separate Linux user for each
provisioned account. There is no open registration, training job, data migration or tunnel setup.

## Rehearse offline

From the source root as an ordinary user, with Python 3.12, Bash, GNU tar and coreutils installed,
run the following. No credentials, Git metadata or device are needed.

```sh
python3 -IB deploy/prepare.py deploy/example.json
python3 -IB deploy/smoke.py
```

The first command compiles a fixed list of source files and renders the unit, CLI, account
runner and sudo rule in a disposable directory. Use `--stage /absolute/new/directory` to keep
a review copy. The second command checks the example configuration, hashes the stage and
runs from a private directory in `/tmp` with a clean environment. It uses ephemeral loopback
ports, a fake Google server, two seeded accounts and a fixture replay. It checks anonymous
access, a stranger's sign-in, independent coach writes, pairing and signed plan reads, Today,
runner refusals and replay ownership. It saves state, selects a broken release, rolls back,
restores and checks ownership, modes, file contents and account access in a fresh process.

For real measurement code on a generated waveform, supply a clean Python environment with
the dependency in [requirements.txt](requirements.txt). The following example uses a local
wheel directory supplied by the operator. Provisioning packages is separate from the dry run.

```sh
scratch=$(mktemp -d /tmp/buddy-test.XXXXXXXX)
python3 -m venv "$scratch/venv"
"$scratch/venv/bin/python" -m pip install --no-index --find-links /path/to/wheels -r deploy/requirements.txt
python3 -IB deploy/smoke.py --lift-python "$scratch/venv/bin/python"
```

The full check signs a generated upload, verifies its receipt, changes a planned
count of five to four stated reps, checks a fresh chat and a replay URL, then opens
the generated page as its owner before and after recovery. Remove the scratch venv when done.
Both modes exercise the runner's **same-user test path**. Unix permissions, sudo, systemd,
external OAuth, HTTPS, the device and real Drive behavior require separate checks.

## Compact set history

For a full coach connection, find exact recording IDs with `get_sets`.
Call the read-only `get_set_context` tool with `{"recording":"<target ID>"}`.
It considers the latest 300 visible sets across exercises in the window
(`days` 1–365, default 90) and returns the selected set and up to `limit`
earlier sets (1–5, default 3). Check the date, count source, sync warnings
and `unverified_fields`. The same exercise, recorded load and rep total
do not establish the same setup. Known setup conflicts, different blocks
and known warm-ups can prevent comparison. Gaps do not establish rest.

Add `"explain_recording":"<other ID>"` to the same request for the first
selection reason. An included set has a rank. An omitted one can have
a different count or fall beyond the limit. A `no match` reply leaves
existence unresolved. The explanation applies only to this read and
includes current corrections. Match replies to the request ID, account
and both recordings. Discard older replies after edits and read again.
Without the option, the response has grouped omissions and no explanation.

When the saved answer and the sheet agree on `2+2` for a combined
recording, look for four reps and `reported_runs: [2, 2]`. Distinguish
those reported blocks from `recorded_blocks`. Without separate
measurements, expect withheld speeds and an empty `get_reps.reps`
array. Keep the count and source. Recheck pending or conflicting
corrections after sync before comparing sets.

After a same-total edit from `1+2` to `3`, the old split can linger in
`Counted by`. The coach keeps the stated total and source, withholds
the disputed measurements and skips that slowdown in history. Read
again after the sheet catches up. The old caption alone cannot confirm
separate blocks.

### Upgrade from v0.3.1

1. Pause writes, drain uploads and jobs, stop the service and back up
   account state and sheets. Keep the existing code, data root, pairing
   and configuration. No sheet migration or stick update is needed.
2. Stage with the new `deploy/prepare.py` and verify the checksums.
   Under `stick-server/` keep `coach.py`, `coach_evidence.py`,
   `coach_history.py` and `context_reader.py` together. Follow the
   [code switch procedure](#backup-restore-and-rollback), restart and
   refresh the client tool list or reconnect. Existing calls keep their
   input formats. Use `get_sets` and `get_reps` if the tool is absent.
3. Check a test account before reopening access. Compare the same
   recording across the three reads, with and without an explanation.
   Check a second account cannot retrieve it. A customized sheet layout
   may require a full read. Resolve duplicate measurement headers.
4. To roll back, drain jobs and stop again. Select the saved v0.3.1
   code, restart and refresh tools. Keep current data and sheets.
   Compact history disappears and older views can again show a saved
   block correction as pending or show measurements for a stale split.
   Verify the saved answer and caption before using those measurements.
   For earlier releases follow the [writer precautions](#protecting-corrections-during-an-upgrade).

## Protecting corrections during an upgrade

Upgrading from v0.3.0 to v0.3.1 updates the server. Keep your stick firmware, pairing and saved
workouts. No data conversion or MCP input changes are required.

1. Let pending recordings finish uploading over each route. Pause writes
   and drain outstanding jobs. Resolve conflicting recording IDs, pending
   corrections and differences between the local answers and the sheet.
   An empty server queue cannot rule out an older copy waiting on a phone.
2. Back up current accounts and sheets. Use the code switch procedure below
   with your existing configuration. Verify the checksums and restart.
   With a test account, check that a saved correction still appears once
   and the same count and source appear in the set and rep views.
3. In paired MCP reads, preserve the stated count when measurement details
   are withheld. A repeated count can still have an edit in flight. Check
   for missing summaries, source counts for each slowdown mean and warnings
   about duplicate IDs. A rejected stale upload may keep retrying. Compare
   its recording and answer with the saved set before resolving it.

**Rollback warning.** The previous upload handler can replace a newer
answer with a delayed older copy. For a problem confined to the coach
views, stage the prior version with the updated `sheet.py`, `uploads.py`
and `liftfiles.py` together under `stick-server/`. Check that the three
files match the new release before switching. Older views lose the new
measurement safeguards. If you also revert the writers, keep writes paused
until outstanding devices and sheet edits have been reconciled. Keep the
latest account data through code changes.

## Upgrading the coach connector

Version 0.3.0 changes how MCP clients read rest and speed. No firmware update,
new pairing or bulk data migration is required.

1. Update clients that read rest. In the paired connector, `get_sets` leaves
   `Rest before (s)` blank and `start_chat` omits `rest`. Optional
   `Recording gap (s)` and `gap_s` give elapsed seconds between visible
   recordings. Treat missing values as unknown. Ask the lifter about rest
   if it affects the decision.
2. Pause writes, drain jobs, stop the service and back up the private data
   and sheets. Stage a new code directory with the same configuration using
   `deploy/prepare.py`. Verify the checksums, including `stick-server/coach_evidence.py`.
   Keep the existing data root and the old code. Follow the code switch
   instructions below, restart and refresh the MCP tool list.
3. On a test account, read `get_sets`, then `setup_status`, then `get_sets`
   again. Check `sync.warning` and confirm `sync.latest_visible` matches the
   intended set. It can be absent. A fresh report of zero pending sets
   cannot rule out an unseen set. `sync.rest_verified` remains false.
   If the count or list changes, refresh before advising. Never repeat a
   set to test sync.
4. Inspect `Coach evidence` in a set, `latest_evidence` in `start_chat`
   and `coach_evidence` in `get_reps` when present. Preserve the count
   source. Respect `speed_use` even when raw speeds are available.
   The first reported crossing and final loss can differ. Rep details
   may be unavailable while a correction is pending.

For versions before 0.3.1, drain jobs and stop the service. Select the previous code
directory, restart and reconnect the client. Keep the current data and sheets.

## Upgrading for movement setup

Version 0.2.0 adds optional movement descriptions to Today and the MCP tools.
Existing accounts and sticks can continue without answering. No firmware update
or bulk data migration is required.

1. Pause writes, drain account jobs and stop the service. Back up the private
   data directory and sheets. Keep the old code and configuration for rollback.
2. Stage the new source with the same configuration and verify the checksums.
   Follow the installation instructions for the versioned code directory.
   Keep the existing data root, account permissions, credentials and pairing.
   Skip first-time account creation. Switch the current code link and restart.
3. Check Today and read the existing plan. Refresh the MCP client’s tool list
   or reconnect it. On a test account, save a new plan with an unfamiliar
   exercise. Look for `movement_question` and `movement_target` in the
   `set_plan` or `set_program` reply. Use `set_exercise` for confirmed
   defaults and `correct_set` for one recording. Clients decide how to
   present the question. Skipping it leaves the workout available.
4. Check that other clients preserve the optional Variation column before
   rewriting a weekly program. If a recording arrives late, a missing or
   ambiguous historical match can leave its description unknown. Check that
   recording before correcting it. To roll back, drain jobs and switch back
   to the saved code. Keep newer settings and sheet rows intact and avoid
   rewriting variations with an older client.

## Configure and stage

Copy [example.json](example.json) outside the source tree. Replace every example value.
Choose an HTTPS origin with a lowercase DNS name and default HTTPS port, no path or trailing
slash. Use at most 64 characters including `https://` so the pairing link fits on the stick.
Use this exact origin when building the first-install kit. Choose an unused loopback port and a new canonical directory such as `/srv/buddy-demo`
or `/opt/buddy`. The directory must be a direct child with no symlinks. The base fixes the
locations of the service data, account folders, virtual environment, operator tools and
read-only code. Changing it later requires a new install and a review of absolute paths in
the account records. The three public notices are plain text, escaped on display. Give an
operator contact and describe actual data use, retention, backups, deletion and terms
before accepting users. Keep credentials out of this configuration and the source tree.

```sh
stage=/path/to/new-stage
python3 -IB deploy/prepare.py /path/to/instance.json --kit /path/to/kit --stage "$stage"
(cd "$stage" && sha256sum -c SHA256SUMS)
visudo -cf "$stage/sudoers"
systemd-analyze verify "$stage/workout-buddy.service"
```

Review the files from a trusted revision. Use the manifest to check the rendered bytes
after copying. Keep this private deployment stage separate from a public source package.
The runtime list is `MODULES` in [prepare.py](prepare.py), plus the three helpers
`tester-admin`, `tester-run` and `wb` from `stick-server/testers/b3/`. Smoke additionally uses
`stick-server/testers/fake_google.py` and, for measurement, `lift/replay/madeup.py`.
Only the generated helpers belong in the install. Use the same origin when
[building a StickS3 installer](../stick/install/README.md#build-an-independent-kit).
The optional `--kit` checks the images, page, scripts, hashes and exact origin before
including a separate `installer/` directory in the stage. Use a kit you built and trust.
Omit it only for a service rehearsal or if everyone already has matching firmware.
Keep the kit out of writable state and out of any public document root. Proxy
`/install/` to the application along with Today so account checks apply to every file.

## Install on a new host (operator only)

Target a Debian-style Linux system with systemd, sudo including visudo, Bash, GNU
coreutils, grep, sed, findutils, tar, procps, useradd/groupadd, a system Python 3.12
at `/usr/bin/python3`, python3-venv, CA certificates and tzdata. Use a synchronized clock.
Allow room for recordings and backups. The upload code reserves 2 GiB free and accepts
up to 3 MiB per recording and 100 new recordings per account per day. The unit has a
1 GiB memory limit. Monitor disk and memory, job failures and retry receipts.

These example commands assume a reviewed, root-controlled stage, trusted wheels for
the host and a fresh machine. Run as administrator from the reviewed source root with
the service stopped. Set `base` to the exact configured base. Stop on any error or existing
name, group, file or path. Reserve the `wb-*` user namespace for this instance.

```bash
set -eu
umask 022
base=/srv/buddy-demo
stage=/path/to/reviewed-stage
wheels=/path/to/wheels
release=r1
test "$(realpath -m "$base")" = "$base"
grep -Fx "Environment=TESTERS_BASE=$base" "$stage/workout-buddy.service"
test ! -e /etc/sudoers.d/workout-buddy
test ! -e /etc/systemd/system/workout-buddy.service
if getent passwd wbsvc || getent group wbsvc || getent group wbtesters; then exit 1; fi
if getent passwd | grep -q '^wb-'; then exit 1; fi
mkdir -m 755 "$base"
groupadd --system wbtesters
useradd --system --user-group --no-create-home --home-dir "$base/service" --shell /usr/sbin/nologin wbsvc
install -d -o wbsvc -g wbsvc -m 700 "$base/service"
install -d -m 711 "$base/t"
install -d -m 700 "$base/removed"
install -d -m 755 "$base/bin" "$base/code"
install -m 755 "$stage"/bin/{wb,tester-run,tester-admin} "$base/bin/"
install -m 644 "$stage/site.json" "$base/site.json"
if test -d "$stage/installer"; then
    install -d -m 755 "$base/installer"
    install -m 644 "$stage"/installer/* "$base/installer/"
    (cd "$base/installer" && sha256sum -c SHA256SUMS)
fi
cp -R "$stage/code" "$base/code/$release"
find "$base/code/$release" -type d -exec chmod 755 {} +
find "$base/code/$release" -type f -exec chmod 644 {} +
bash deploy/state.sh select "$base" "$release"
/usr/bin/python3 -m venv "$base/venv"
"$base/venv/bin/python" -m pip install --only-binary=:all: --no-index --find-links "$wheels" -r "$stage/requirements.txt"
(cd "$base/code/current/lift" && "$base/venv/bin/python" -B -c 'import numpy, export_expected, replay.closed')
visudo -cf "$stage/sudoers"
install -m 440 "$stage/sudoers" /etc/sudoers.d/workout-buddy
visudo -c
install -m 644 "$stage/workout-buddy.service" /etc/systemd/system/workout-buddy.service
systemctl daemon-reload
"$base/bin/tester-admin" check
```

The front end runs as `wbsvc`. Only the installed argument-free `tester-run` may run via
sudo as members of `wbtesters`. Each account job runs as `wb-<id>`, checks the requesting
ID against its Unix identity and directory owner, and gets only short-lived Google
access for that sheet. The service holds the refresh tokens. Job paths are fixed in
the installed runner. Keep code, venv, bin and the base root-owned and unwritable by
the service and account users. Never set `TESTERS_SAME_USER`, `TESTER_RUN_*` or the
fake Google overrides on a host. The unit needs sudo to change users.

## Manual Google, HTTPS and account steps

1. Use your own Google project, Sheets API, consent setup and web OAuth client.
   Register exactly `https://buddy.example.org/google/callback` with your origin in
   place of the example. Review the consent screen, support information, permitted users
   and grant lifetime. The join flow requests `openid email` and
   `https://www.googleapis.com/auth/drive.file` with offline access. The connector,
   pairing and Today use the same callback. No Apps Script deployment is needed.
2. Prepare a private, flat JSON object with string fields `client_id` and
   `client_secret` using your secret-management process. Install it as
   `$base/service/google-web-client`, owner and group `wbsvc`, mode 0600. Keep its
   contents out of command lines, logs, examples and version control. The service
   generates its signing key on demand. Protect it and the rest of the service directory.
3. Set up DNS, TLS certificate renewal and your own reverse proxy for the entire
   origin. Forward only to `127.0.0.1:18109` using the configured port. Preserve methods,
   paths, query strings, raw upload bodies, content lengths, Authorization, Origin,
   cookies and stick headers. Overwrite `Cf-Connecting-Ip` with the trusted client
   address for sign-in limits. Disable caching and logging of sensitive URLs, headers
   and bodies. Allow 3 MiB uploads and time for long-running coach calls. Keep the
   backend on loopback. No tunnel or other application listener is needed.
4. Start with `systemctl start workout-buddy`. As an administrator use
   `"$base/bin/wb" pages on` before writing sets to enable Today and generate replay
   links. Check the public notices, a 401 from anonymous `/mcp`, a 302 from anonymous
   `/today` and the correct issuer in `/.well-known/oauth-authorization-server`.
   Confirm the landing page gives no way to register without an invitation.
5. Run `"$base/bin/wb" invite` in a private terminal for each person. This prepares
   an empty, isolated worker before giving you a one-use link. Deliver it privately.
   Anyone with the link can claim it. The first successful Google sign-in connects
   the account to that worker and opens setup without a second operator command.
   Check reservations with `"$base/bin/wb" invites`. Reclaim unused or expired slots
   with `"$base/bin/wb" cancel-invite ID`. Keep the older two-step commands for
   legacy invitations only. Verify isolation with `"$base/bin/tester-admin" check`.
   Check renewal and sheet reads with `"$base/bin/wb" signin_page.py check` (contacts Google).
6. Verify two independent test accounts. For each, check Today, connector sign-in at
   `/mcp`, writing and fetching a dated plan, pairing firmware built for this origin,
   upload, correction, replay, recovery from a restart and denied access to the other
   account. Check effective sudo permissions and verify each worker cannot read
   `service/`, the other account or write code. Check access after grant renewal
   and revocation. Enable startup at boot only when satisfied. No firmware is offered
   by default. A model-training service and the optional process diagram are omitted.

## Backup, restore and rollback

Stop the unit, block incoming requests and finish any operator jobs before **each**
operation. Check that account processes have exited. Use a private, encrypted backup
location outside the base on a filesystem supporting hard links. The tar file is plaintext.
Keep a verified digest separately,
control access, test restores and set retention. Run [state.sh](state.sh) as the
administrator for installed state. Use new destination names for every run.

```bash
systemctl stop workout-buddy
bash deploy/state.sh backup "$base" /private/backup/buddy-r1.tar
sha256sum /private/backup/buddy-r1.tar
# After checking the archive against the independently saved digest
bash deploy/state.sh restore /private/backup/buddy-r1.tar "$base/restore-r1"
```

The archive includes `service/` (Google credentials, signing key, accounts, connections,
stick keys, releases, switches, logs and account mappings), `t/` (recordings, settings,
replays, receipts and caches), `removed/` and `site.json`. Keep the verified installer kit, release and its manifest,
configuration, unit, sudo rule, dependency wheels and a protected record of the numeric
user/group mappings separately. **Drive sheets are external.** Arrange their recovery
with their owners. Restoring server state cannot undo a sheet edit or a revoked grant.

Restore only a trusted archive. Use the same base and matching UIDs, GIDs and memberships.
Inspect the staged files and owners. Keep the four existing entries together in a new
root-only hold directory. Move the corresponding restored entries into place on the same
filesystem. If any step fails, keep the unit stopped and recover the complete previous
set. Run `"$base/bin/tester-admin" check`, reconcile removed accounts, revoked sessions,
device keys and pending uploads against the current sheets before reopening access.
Old backups can revive credentials and deleted data. `wb remove` moves a folder aside.
It does not erase it or its backups.

For a code-only update, retain the last release and install the reviewed new code as a
new root-owned sibling (for example `code/r2`) with the same modes as above. Compare
the helpers, configuration, unit, dependencies and data formats first. If unchanged,
run `bash deploy/state.sh select "$base" r2` while stopped. This atomically switches
`code/current`. Start the unit and repeat the checks. For rollback, first check the [v0.3.1
writer precautions](#protecting-corrections-during-an-upgrade). Stop the service, select the
verified fallback the same way and restart. If those other components changed, restore the matching
versions and assess state compatibility before starting. Keep the proxy closed until
account separation and sheet consistency are confirmed.
