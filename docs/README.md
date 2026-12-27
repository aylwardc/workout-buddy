# Your first set with Workout Buddy

[Try the four-rep example offline](example.md) without a stick, account or AI app.

Bring a **StickS3**, a phone, 2.4 GHz Wi-Fi with internet and a Google account.
For a factory-new stick, also bring a computer with desktop Chrome or Edge and a
USB-C **data** cable. Once Buddy is installed, updates can arrive over Wi-Fi.
A coach app with a remote MCP connector can guide you from sign-in onward.

## 1. Get your own log

Open your private invitation. Review **Privacy** and **Terms**. Choose **Sign in
with Google** and allow access to files Buddy creates. Use **Open sheet** to
bookmark your new Sheet, then **Continue setup in Today**. Keep the invitation
private. You only need it once, even when you switch to your computer.

Running your own service? Start with the [Linux operator guide](../deploy/README.md).

**Use the same Google account throughout.** Your Sheet stays in Drive. The
service keeps sign-in access, recordings, settings and replays. Losing access
may interrupt syncing, Today and coaching.

## 2. Connect a coach

Tap **Copy setup prompt** in Today or on the pairing screen. Paste it into
a chat you trust. You can do this before or after pairing. If the chat
cannot connect directly, let it guide you. If it asks for a server URL,
open **Need just the MCP address?** in Buddy.

Choose the same Google account and review the permissions. Ask the coach
to run `whoami` and compare the masked account and four-character app code
with Today. If either differs, stop and switch connections. Once confirmed,
ask the coach to check your stick and guide you through a first set.

A profile and weekly schedule are optional. Keep passwords, invitations,
QR codes and sign-in approvals out of chat.
[Missing a coach tool?](troubleshooting.md#coach-setup)

## 3. Install and pair

**First install erases everything, including unsent sets.** Skip installation
if you already see the Wi-Fi code. Already paired? Check **Settings → Paired
as** and continue to step 4.

1. **New or expendable StickS3 only** — Sign in on your computer with the same
   Google account. Open **Today → Stick** and follow the installer link, or go
   to `/install/` on that service. Check the case label, version and service.
   Connect the data cable. Hold Power until the green light blinks, then release.
   Choose the stick’s USB port. You decide whether to erase it. Keep it connected
   until all four files pass verification. No terminal or Arduino tools are needed.
2. **Wi-Fi** — Scan the network code on the stick. Stay connected even if
   your phone reports no internet. If needed, open `http://192.168.4.1/`.
   Choose your 2.4 GHz network. Enter its password only on that local page.
3. **Pair** — Once your phone is back online, tap **Pair this stick** or
   scan the pairing code on the stick. Check the service and sign in with
   your invited account. Match **Paired as** and **Settings → Version**.
   Check that Today has a fresh report from that stick.

[USB installation and recovery](../stick/install/README.md)

## 4. Check your plan

Sign in at the service address with `/today` appended. Bookmark **Today** and
check **Connected apps**. **No planned sets** is normal on an empty day.
Lift uses today’s dated **Plan**, then undated rows if today has none.
A weekly **Program** alone leaves Lift empty.

Tell your coach you’re paired. Check the proposed date and set before approving.
**`set_plan` replaces the whole date.** Look for **Up next** on Today.
On the exercise card, set placement, which half starts each rep and whether
you do one side at a time. For **On the bar**, drag the stick into position
and tap to flip the USB end. Tap **Done** and wait for **Saving…** to clear.

## 5. Record once

No mount yet? On an empty day you can ask your coach for a single **Hand test**
with no weight. After approval this saves a real plan and recording in your log.
Hold the stick steady, move it up and down a few times during recording, and count
the movements. Use this to check delivery and replay only. For an actual lift, use
a mount verified for your setup. For a practice run without saving anything, use
the [offline example](example.md).

1. From the clock, press **Front** for the menu and again on **Lift**.
   At **Calibrate?**, press Front and follow the six still positions on a
   table. Wait for a beep before turning each time. Finish screen down.
   A double beep confirms the save. Check the screen if you hear only one.
2. On **No plan** or **Plan done**, Front refreshes. With an exercise displayed,
   **hold Front** to refresh. Confirm the exercise, weight and reps match Today.
   Your coach can see a plan request but can’t see the screen.
3. Tap **Front** to start. Wait through the countdown for **Recording**.
   Press Front to stop after the set, then Front at the result to finish.
   Upload is automatic.

## 6. Check the count and replay

**Received** with **Syncing…** means the set is waiting for its row. A count
**from the plan** is assumed. Your count wins. With neither, the count stays
unknown. Automatic counting is experimental.

Planned five but did four? Tap **How many reps? → Another number** or **Change**.
Use **−** or **+**, then **Save 4**. Check **Actual reps** on the same row in
**Sets**. Open **Replay** there or on Today. Press ▶ and try **Best vs last** when available.

> Check get_sets with days=1. If my set is missing, check stick_status before
> I record again. Otherwise pass its Recording value to get_reps. Check the
> count source and warnings. Show the replay if available. Based on rep speeds
> and Slowed (%), what would you ask before another set? Don’t write anything.

If the replay opens a Google account chooser, return to Today in your
signed-in browser and tap **Replay** there. Alternatively, use **Copy replay
link** on the access page and paste it in that browser. Keep the link private.

**Tomorrow, start a fresh chat** with the connector enabled.

> Call start_chat first. Use get_sets with days=2 to find yesterday’s set.
> Did I give a count or was it assumed? Check get_plan for today. If empty,
> ask when I next train and wait for approval before writing a new dated plan.

[Installation, pairing, missing sets and other troubleshooting](troubleshooting.md)

## Timer

From the clock, press **Front** for the menu, **Side** to select **Timer**
and **Front** to open it. Timer works offline without a plan. It does not
record sets or change your workout log.

- **Stopwatch** counts up. Press Front to start.
- **Intervals** starts with three rounds of 30 seconds of work and 15 seconds
  of rest between rounds. Press Side to select Intervals, then Front to start.
  The timer stops after the last work period and shows the total time.
- **Work, Rest and Rounds** let you change the defaults. Press Side to move
  through the rows. Press Front to increase a value or hold Front to decrease
  it. Choose from 5 seconds to 10 minutes and 1 to 20 rounds. Set Rounds to 1
  for a single countdown or Rest to Off for consecutive work periods.
- **Beeps** starts off each time you open Timer. Press Front on that row to
  enable one beep at each interval change and two at the finish.

Press Front to pause or resume. During intervals, press Side to switch between
elapsed and remaining time for the current work or rest period. Hold Side to
reset. After the last round, press Front to repeat or Side for setup. Hold
Side in setup to return to the menu. Interval settings last until restart.

If Timer is missing, your stick may be running an earlier build. Ask your
operator about a firmware update. The first-install USB kit erases the stick.
Timer requires no service update or data migration.
