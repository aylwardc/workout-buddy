// lift_count.h: which count the Lift result screen shows, whether it asks, and what keeping a changed number writes

// test test_liftcount.cpp checks them.
//

// plan's reps; he changes it when it was not so (on the stick, the Today page or the coach). So for such a set the
// screen shows the plan's number marked "from plan", never asks by itself, and Side opens the change screen starting at
// the plan's number; keeping it unchanged writes nothing. A set with no plan, a plan row with no reps, or a set the
// stick did not count (no reps found, not worked out, the stick fell) is as before.
//
// The recording's format does not change: LiftResult.reps stays the stick's own count, the plan's reps are in the
// label, a change is in the answer block. service takes said, else plan, else counted.
#pragma once
#include <stdint.h>
#include "lift_fifo.h"

namespace lcn {

// why the question would be put (LiftAnswer.asked bits): 1 not learned yet (or the learned layer failed), 2 the
// confidence is low or medium, 4 the count is not the plan's reps, 8 the general maths and the profile disagree.
// 0: no reason. (Moved here from app_lift.cpp unchanged, 2026-12-06, so the host test can reach it.)
inline uint8_t askReasons(const lf::LiftResult &r, int tg) {
  if (!(r.flags & 1) || r.trust == 4 || r.mathsVersion < 3) return 0;
  uint8_t b = 0;
  if (r.countedBy == 1 || r.countedBy == 3) b |= 1;
  if (r.confidence == 1 || r.confidence == 2) b |= 2;
  if (tg && r.reps != tg) b |= 4;
  if (r.countedBy == 2 && r.generalReps != r.reps) b |= 8;
  return b;
}

// the stick counted reps in it (the same rule as lift_plan.h counted: only such a set moves the plan on)
inline bool countedReps(const lf::LiftResult &r) { return (r.flags & 1) && r.trust != 4 && r.reps > 0; }

// the set is taken to have the plan's reps: a plan row that gives reps, and a set the stick counted
inline bool fromPlan(const lf::LiftResult &r, int planReps) { return planReps > 0 && countedReps(r); }

// the set's reps as the result screen shows them: the number given on the stick, else the plan's, else its own count
inline int shownReps(const lf::LiftResult &r, int planReps, int answered) {
  if (answered >= 0) return answered;
  return fromPlan(r, planReps) ? planReps : r.reps;
}

// the question is put by itself only for a set with no plan reps (askBits: app_lift.cpp askReasons, 0 = no reason).
// A planned set whose count was not found (0 reps) is not asked either: the plan said how many; Side changes it.
inline bool asksByItself(const lf::LiftResult &r, int planReps, uint8_t askBits) {
  (void)r;
  return askBits && planReps <= 0;
}

// Side on the result opens the change screen: a set with an exercise name (as before) or from a plan row with reps,
// that was worked out and did not fall
inline bool canChange(const lf::LiftResult &r, int planReps, bool named) {
  return (r.flags & 1) && r.trust != 4 && (named || planReps > 0);
}

// where the change screen starts: the last number given, else the plan's (a planned set), else its own count
inline int changeStart(const lf::LiftResult &r, int planReps, int answered) {
  if (answered >= 0) return answered;
  return planReps > 0 ? planReps : r.reps;
}

// Front on the change screen: what to write in the answer block's "how" (0 = write nothing).
// A planned set (planMode): only a number that differs from where the screen started is written, as "a number of
// their own" (2). With no plan: as before, every keep is written, 1 when it is the stick's own count, else 2.
inline uint8_t keepHow(bool planMode, int start, int num, int ownCount) {
  if (planMode) return num == start ? 0 : 2;
  return num == ownCount ? 1 : 2;
}


// item 11: until then the only way out was saving). Hold Side is the way back on every other screen of the stick (the
// Lift result, the question, Calibrate, the menu), so here too it goes back to the result keeping nothing: "Hold Side:

// more often lowered than raised, so the plain press lowers it): Side -1, hold Front +1 ("Front: save, hold +1"). A
// hold never saves (a let-go after a hold is not a press).
enum ChangeAct : uint8_t { CA_SAVE, CA_PLUS, CA_MINUS, CA_CANCEL };
inline ChangeAct changeAct(bool front, bool hold) { return front ? (hold ? CA_PLUS : CA_SAVE) : (hold ? CA_CANCEL : CA_MINUS); }
// the number after a step (0 to 99, round at the ends as before)
inline int changeStep(int num, ChangeAct a) {
  if (a == CA_PLUS) return (num + 1) % 100;
  if (a == CA_MINUS) return (num + 99) % 100;
  return num;
}


// can be changed before the stick's own count exists. The answer block's "shown" (the stick's own count, as the 12-06
// build writes it for a planned set) is then given as SHOWN_LATER and filled in from the result as soon as it exists
// (lift.cpp: in liftSetAnswer when the result is already there, else in the saving task right after the maths, both
// under the file lock), so the block written is the same as if the change had been made after the result.
const uint8_t SHOWN_LATER = 255;
inline void fillShown(lf::LiftAnswer &a, const lf::LiftResult &r) {
  if (a.shown == SHOWN_LATER) a.shown = r.reps < SHOWN_LATER ? r.reps : SHOWN_LATER - 1;
}

// a set from a plan row that gives reps skips "Counting...": its result screen comes at once (the speeds later)
inline bool resultBeforeMaths(int planReps) { return planReps > 0; }

}  // namespace lcn
