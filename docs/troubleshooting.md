# If you get stuck

[First workout](README.md) · [Offline example](example.md)

From the clock, press **Front** for the menu. **Side** moves to the next row,
**Front** opens it and holding **Side** goes back.

## Moving from phone to computer

Open the same service in desktop Chrome or Edge. Choose the same Google account
and open `/install/`. Leave the invitation on your phone. If the installer
is unavailable, contact the operator for a kit for that service. Never substitute
another service’s firmware. If Buddy is already installed, skip USB.

## Coach setup

- **No Sheet** — Check which Google account you chose and whether you granted
  Drive permission. If the invitation expired or was used, contact the operator.
  A manually created spreadsheet won’t be linked.
- **App rejected during sign-in** — Use the service’s full HTTPS address ending
  in `/mcp`. The operator can confirm which coach apps are supported.
- **Unsure which log is connected** — Ask the coach to call `whoami`. Check the
  masked account and four-character app code against Today before approving writes.
- **Only `whoami` and `add_test_note` appear** — Ask the operator to finish setup.
  Start a new chat with the connector enabled and check for `start_chat`.
- **No `setup_status`, but `start_chat` works** — You can still follow the
  installation and pairing steps in the [guide](README.md). Tell the coach
  what the screen says and continue with the plan request in step 2. Ask the operator
  whether guided setup is available. A missing tool doesn’t mean pairing failed.
- **Coach lost access** — Reconnect through the app. To disconnect, use
  **Connected apps → End… → End this connection** on Today. Signing out of
  the page alone leaves the app connected.

## Stick and phone

- **No USB port or failed verification** — Check the data cable and close other
  serial tools. Follow **Troubleshooting and USB recovery** in the operator’s
  first-install guide. Stop on a board or protection warning. Never erase a
  working stick to fix sign-in or Wi-Fi.
- **No Wi-Fi** — Join manually with the name and password shown on the stick.
  Try **Look for networks again** or **Settings → Wi-Fi → Add a network**.
- **Not paired** — Press Front to retry or open **Settings → Pair**. Some
  instructions call this **Connect**. Scan the current code with the invited
  account. If the coach can’t see pairing status, check **Paired as** on
  the stick. If Today still reports no stick, contact the operator.
- **Wrong plan** — Compare **Settings → Time zone**, the coach’s date and
  the Sheet date. Ask for `get_plan`, including ignored rows (`left_out`),
  undated rows and later dates. Resolve mismatches before replacing a plan.
  Refresh Lift and check the screen before recording.

## A set is missing

- **1 set to send** — Reconnect the stick to saved Wi-Fi. Even if the coach
  sees zero pending uploads, a recording can still be on the stick.
- **Syncing…** or **replay soon** — Ask the coach to check `stick_status`
  and `get_sets`. Give the service time to finish. Avoid recording a duplicate
  or clearing **Lift files**. If stuck, tell the operator the time and status.
  Keep invitations, QR codes and Sheet links private.
- **Correction still missing** — Wait for the row to update, then reopen
  **Replay**. Ask the coach to read `get_sets` again. The latest count you
  give wins, so avoid submitting a different answer on another screen.
- **Lost access to the service** — Open your Sheet directly in Drive to read
  what’s already there. Contact the operator about recovery, export or removal.
  Deleting a set from the log leaves its raw recording on the service.
