# Five planned, four recorded

[Open the synthetic replay](replay.html) in a browser. If you see source
code, save the HTML file and open that copy. It runs offline. All movement,
dates and numbers here are synthetic. Nothing is written to a log.

**Try it.** Press ▶, use › to step through the reps, then select **Best vs
last**. Look under **Fatigue**. Which rep first fell below the dashed line?

## How the set got here

1. **Wednesday, December 23, 2026** started with an empty log.
   `start_chat` found no plan. In the guided setup simulation, the read-only
   `setup_status` suggested pairing first. After simulated pairing, it found
   one active pairing and no plan request yet. With approval, the coach
   wrote [this one-day plan](plan.json) using `set_plan`. The stick's plan
   response contained one set of Bench press at 65 lb for 5 reps, with a
   20% slowdown mark. Choose your own workout separately.
2. The simulated stick moved through **four** reps. During **Syncing…**, the
   total stayed at zero sets. Then **Sets** showed **Reps** 5, **Planned reps** 5
   and **Actual reps** blank. The plan supplied the five. The movement didn't
   clearly support it, so the coach had a reason to ask.
3. The lifter's answer was four. The matching Today controls are **How many
   reps? → Another number → − → Save 4**. The same **Recording**
   (`001-20261223-1000`) now has **Planned reps** 5, **Actual reps** 4 and
   **Reps** 4. The service recalculated the speeds and remade the replay.
4. On **Thursday, December 24**, a fresh `start_chat` found Wednesday's set
   under recent history with `count` equal to `said`. The coach could resume
   from the saved set without repeating setup. Thursday still had
   **No planned sets**. Yesterday's plan didn't repeat.

## What a coach can see

The corrected `get_reps` results give each rep's mean lifting speed.

| Rep | 1 | 2 | 3 | 4 |
| --- | ---: | ---: | ---: | ---: |
| Speed (m/s) | 0.40 | 0.37 | 0.33 | 0.28 |

**Rep 4** was the first past the mark. In `get_sets`, **Slowed (%)** was
**31**. It compares the last full rep with the best full rep using speeds
before rounding. The displayed speeds alone give about 30%.

Try this question on paper or paste it into a chat with no connector enabled.

> Use only these synthetic numbers. I planned five reps at 65 lb and
> confirmed four. My mean lifting speeds were 0.40, 0.37, 0.33 and 0.28 m/s.
> The log reports 31% slowdown with a 20% mark. Which rep crossed the mark,
> and what would you ask me before deciding on another set?

A useful follow-up might be “Did you stop because the last rep felt harder,
because you chose to stop at the mark, or for another reason?” The sensor
can't tell why you stopped.

[Set up your own log](README.md)
