# What happened on rep four? Building Workout Buddy on an M5StickS3

By Chris Aylward

Say I planned five reps and stopped after four. Once I log the four, my AI coach can see that I stopped short. I wanted to give it one more clue. Did the bar slow down a little on every rep, or did something change right at the end?

That question shaped Workout Buddy. The little screen on the M5StickS3 shows the next set. I press the front button once to start recording motion and again to stop. On my phone I can fix the count and replay the set. Then I can ask an AI coach to read the same log and talk through the next set.

[Try the interactive walkthrough](demo.html) or use the table below. Both use the same two fictional sets. The [full offline replay](replay.html) is a separate generated recording.

## Try reading a set

Here’s a **synthetic example**. You can do the whole exercise on this page, without hardware, a service account or a workout history.

Imagine a coach has written two sets of five for today’s Demo press. After the first set, Today shows **5 · from the plan**. You did four. Save **4** as your count. These are the example speeds after that correction, in metres per second. Each number is the average speed during the lifting part of one full rep.

| Example | Rep 1 | Rep 2 | Rep 3 | Rep 4 |
| --- | ---: | ---: | ---: | ---: |
| A | 0.58 | 0.60 | 0.57 | 0.45 |
| B | 0.60 | 0.55 | 0.50 | 0.45 |

Pick the fastest rep in each row. How much speed did the last one lose compared with that rep? Which row would make you ask what happened on rep four?

Both rows give **25%** in the log’s **Slowed (%)** column. Take the drop in speed, 0.60 − 0.45, and divide by the best speed, 0.60. But in A the third rep is still close to the best. In B the slowdown starts on rep two.

Here’s a prompt to try with just the table, even in a chat with no connector.

> I planned two sets of five and did four in the first set. Compare A and B as two possible versions of that set. Tell me when speed changed in each. Ask me one question before suggesting what to do about set two. Leave the plan alone.

For A, I’d want to hear something like “Rep three was still at 0.57. What felt different on the fourth?” The recording can point to the moment. It takes a person to explain it.

## Getting a useful signal off the stick

One early problem was finding where a rep ends. Waiting for the bar to rest sounds reasonable until you watch a set where the next rep starts as soon as the last one ends.

In Lift, the stick’s motion chip samples acceleration and rotation at a target of 200 times a second. It queues samples in its own memory. The firmware drains that queue into RAM, keeps timing marks and waits until recording stops to write the file to flash. That separates the work of catching the next sample from the work of saving the set.

There’s a catch when turning acceleration into speed and then distance. A tiny error keeps adding up. Over a whole set, even a small bias can turn into metres of imaginary travel.

A better starting point was a single repeat. Imagine following the bar from the bottom of one rep to the next bottom. For a repeat that comes back to the same place, the net travel should be zero. The analysis uses that constraint to limit drift. Long rests give it another clue about when speed should be zero. A single lift between rests can finish at a different height.

This is why a count correction matters. It changes how many repeats the analysis looks for. The service goes back to that recording and works out the rep measurements again. If the motion is unclear, the speeds can still be flagged as doubtful.

## Teaching the stick to count

The motion sensor also sees the trip off the rack and back. A network can learn to give those movements little weight. I trained it to answer two questions at once. How many reps were there? At each moment, was I lifting, lowering or doing neither? When I only know the total, I can still teach the first part.

One version reads speed and acceleration. Another can use rotation, which helps describe a machine that swings through an arc. I check the count against alternating lifts and returns. Those signals come from the same model, so I still want a way to correct it.

You can [train both versions](../learning/README.md) on generated recordings and compare the Python and C++ results. The example starts from scratch. My recordings and trained parameters stay private. The regular workout log below works independently of the experiment.

## From a plan to a replay

For the connected workflow I use a paired M5StickS3 running Lift, Wi-Fi, the Workout Buddy service and a coach app connected through the Model Context Protocol (MCP). Here’s how I’d follow the example from the chat to the replay.

1. **Plan today’s sets.** In an empty example log, ask the coach to write both sets of five for today. A plan write replaces that day’s plan. The weekly program is a separate schedule. Lift needs a planned exercise to start. If the screen says **No plan**, check the date on Today and press Front to refresh. If a different set is on screen, hold Front to refresh.
2. **Record one set.** Check the exercise on the lit screen. Press the front button, wait for the countdown and look for **Recording**. Press the front button again at the end. The stick sends the recording to the service.
3. **Check the source of the count.** On Today, **Syncing…** means the service has received a set and the row is still pending. Once the row appears, use **Change** to go from five to four and tap **Save 4**. If the row asks **How many reps?**, open that instead, choose **Another number** if offered and save four. Wait for **your count** and give the service time to recalculate.
4. **Look at the fourth rep.** Open **Replay** when it’s available. In **Speed of each rep**, find the tallest bar. For A it’s the second. Choose **Best vs last** to compare reps two and four. The replay is drawn from motion data. There’s no camera view of your form.
5. **Bring the coach back in.** Ask it to read the latest set, check the count source and compare the last two speeds before discussing set two. A new chat can fetch the plan and recent sets from the log.

The log uses **your stated count first**, then the planned reps as an assumption. With neither, the count stays blank and Today asks. Treat any speeds shown without a count as doubtful. Automatic counting is experimental. Neither a model’s guess nor the number of bars in a replay sets the logged count.

One snag turned up between sets. Changing a count used to keep the service busy rereading older sets while new ones waited. Now a correction rereads just the edited set. The service saves a receipt for an upload so Today can show work in progress. In an isolated test, two uploads arrived during a stalled correction and each reached the sheet once.

## What I’d trust a replay to tell me

I’d start with the relative speeds of full reps in one set. When the log can separate the two sides of a one-sided exercise, each side gets its own comparison and **Slowed (%)** reports the larger slowdown.

The video checks so far cover one lifter and a limited selection of barbell sets. A hard landing can distort the speed estimate for the next lift. A lowering speed can be blank when the movement ends in an impact. A blank is missing information, never zero. Machine movements and other lifters still need independent checks.

The mount is part of the measurement, too. If the stick shifts, its motion includes that slip. That’s why a useful [mount report](mount-report.md) starts with the exact part, the surface it touched and what moved. A photo of a gap on a workbench can be enough to help with the next revision.

## Where the log lives

The hosted pilot is **invitation-only**. The service creates a Google Sheet in your Drive for the plan, sets and rep rows. It also keeps raw motion recordings, settings and replay pages on the server. Removing a set from the visible log leaves the recording on the service. A coach you connect can read the log and write plans. If the service is unreachable, the sheet in Drive is still yours, but Today, replays and the coach connector depend on the service.

You can start with the two rows above. Give a coach only the percentage first, then add the rep speeds. See how its next question changes.
