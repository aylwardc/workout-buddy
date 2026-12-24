// lift.h: the Lift recorder (lift.cpp) as the app, the page and the main loop see it. A trial: it records
// the motion chip's raw readings while the stick rides on a barbell, for the maths on service.
#pragma once
#include <Arduino.h>
#include "lift_fifo.h"

// L_COUNTING (2026-12-02 evening): after the stop, the stick works the set out itself (lift_maths.h) before the file
// is written; then L_SAVING as before.
enum LiftPhase : uint8_t { L_IDLE, L_RECORDING, L_SAVING, L_CALIBRATING, L_COUNTING };
enum LiftStop : uint8_t { LS_FRONT = 0, LS_TIME = 1, LS_ROOM = 2, LS_TEST = 3, LS_ERROR = 4 };

void liftBegin();                  // setup(): the folder and the next file number
void liftLoop();                   // main loop (holding the lock): reads the chip's FIFO while recording
// Starts recording now (main loop or web task, holding the lock). `seconds` 0 = the most allowed (3 min, or
// less when the room is short). A test recording (from afar) stops by itself after `seconds` and stores
// `reps`. False = could not; `why` is two short lines for the screen ("Door alarm on|turn it off first").
bool liftStart(bool test, uint32_t seconds, int reps, String &why);

// one place, so the Lift app checks it before the count-in (no beeps for nothing). A real set (not a test from afar)
// needs an exercise: the plan held gives the next set (planLabelNow). Calibrate and the tests are not sets.
bool liftMayStart(bool test, String &why);
// (2026-12-13b item 3) the last set carries a plan label and its result is not worked out yet: the plan moves on only
// when it is, so until then nothing may show the plan's next set (it would be the set just done)
bool liftPlanPending();
void liftStop(LiftStop reason);    // holding the lock
LiftPhase liftPhase();
bool liftBusy();                   // recording, counting, saving or calibrating (power.cpp: the stick must not rest)
bool liftTestRun();                // the current or last recording was a test from afar
uint32_t liftElapsedMs();          // while recording
uint32_t liftMaxSeconds();         // while recording: when it stops by itself
int liftLastNumber();              // the file number of the last recording stopped (0 = none yet)
int liftMathsVersion();            // lift_maths.h MATHS_VERSION: what the stick's own maths writes in a result
float liftLastSeconds();
LiftStop liftLastStop();
// Reps for recording n (patched into its file; held until saved if it is still being written).
bool liftSetReps(int n, int reps);
int liftFileCount();
uint32_t liftRoomSeconds();        // how many seconds more could be recorded (the room kept for asks left out)
int liftDelete(int n);             // n = -1: all. Returns how many went (-1: busy)
String liftListJson();             // GET /lift
String liftStateJson();            // GET /state "lift"
String liftRegsJson();             // test only: the chip's settings now (GET /lift/regs)
bool liftFilePath(int n, String &path);   // GET /lift/get

// byte for byte. Since 2026-12-03 a sent recording may be freed (all but the newest three); the marks are kept in the
// settings store and forgotten with the file.
int liftNextUnsent(int skip);      // the oldest kept recording not yet sent (not `skip`, not one being saved); 0 = none
int liftMarkSent(int n);        // since 2026-12-03 also frees sent ones but the newest three; returns how many
int liftSentCount();               // kept recordings that service has
// Test only (POST /lift/test beeps=): the Lift app's beeps at this volume (0 = silent, 1..3), not kept;
// -1 = as built (LIFT_BEEP_VOLUME).
extern int gLiftTestBeepVolume;
extern uint32_t gLiftTestBeepSetMs;

// ---- Calibrate (SPEC section 11, lift_cal.h): six still poses on a table give the accelerometer's offsets and
// scales and the gyroscope's bias. The chip is set up exactly as for a recording (the offsets belong to that set-up).
// Kept in the settings store (NVS "lift"/"cal", survives updates and USB flashes); each recording made after it
// carries it in its header (version 2). The readings stay raw: service's analysis applies it.
bool liftCalStart(String &why);    // main loop or web task, holding the lock. False: `why` as liftStart's
void liftCalCancel();              // hold Side: stops; the kept calibration is unchanged
struct LiftCalRun {
  int taken = 0;                   // poses taken (0..6)
  uint8_t status = 0;              // 0 moving, 1 holding still (stillS so far), 2 too like a pose taken: turn it
  float stillS = 0;
  uint8_t result = 0;              // 0 still running (or never run), 1 good and kept, 2 refused
  String why;                      // refused: "it moved", "poses too alike", "odd result"
  float maxOffMg = 0;              // the largest offset found (good or not)
  uint32_t ticks = 0;              // counts up at every pose taken (the app ticks when it changes)
};
LiftCalRun liftCalRun();
bool liftCalKept(uint32_t *when);  // a calibration is kept (and when it was made: 0 = the clock was not set)
String liftCalJson();              // GET /lift/cal
// Test only (POST /lift/cal/test): a made-up pose (acceleration m/s^2, turning deg/s) taken as if the stick had
// lain still so; real stillness ignored or not; the kept calibration cleared.
bool liftCalFeed(const double a[3], const double g[3], String &why);
void liftCalUseReal(bool use);
bool liftCalClear();


// (lift_maths.h, a port of service's analyze.py v3.1) runs on the recording still in memory, in the saving task
// (L_COUNTING), and its result goes into the file (lift_fifo.h LiftResult, version 3) and here.
// The last recording's result: false until it has been worked out. `number` = its file number (0 = no file).
bool liftLastResult(lf::LiftResult &r, int *number);
// The limit for the slowdown ("Limit 20%" row): 0 = Off, else 10, 15, 20, 25, 30, 40. Kept (NVS "lift"/"limit").
int liftLimitPct();
void liftSetLimitPct(int pct);
// Test only (POST /lift/analyze): the maths on a whole recording file in memory, nothing saved or kept; the answer as
// JSON with the milliseconds it took and the least free memory during it. "" = busy (the maths is already running).
String liftAnalyzeJson(const uint8_t *file, size_t len, const char *exercise = nullptr);

// 5); how 1 = yes to the count shown, 2 = a number of their own; asked = why the stick asked (LiftAnswer bits), shown =
// the count shown. A recording already sent goes again. liftAnswerOf: the last answer given here, for recording n.
bool liftSetAnswer(int n, int reps, uint8_t how, uint8_t asked, uint8_t shown);
bool liftAnswerOf(int n, lf::LiftAnswer &a);
// The learned profiles kept on the stick (liftprof.cpp)
namespace lm { struct ProfileWire; }
void profBegin();
bool profFind(const char *exercise, lm::ProfileWire &out);
int profCount();
void profNetWork();                // network task, after the plan's ask
String profJson();                 // GET /lift/profiles
bool profTestWrite(const uint8_t *b, size_t len);   // TEST ONLY: the file's bytes as given
void profTestClear();
// lift_maths.h's result block as JSON (GET /lift, /state, /lift/analyze)
String liftResultJson(const lf::LiftResult &r);

// plan is held, Ready leads with the next planned set, Start starts THAT set (its label goes into the recording, file
// version 4), and a counted set moves the plan on. With no plan held everything is as before.
struct PlanView {
  bool held = false;               // a plan with something in it
  bool done = false;               // every set of it done (nothing picked by hand)
  bool extra = false;              // the current exercise's sets are done: this would be an extra set
  bool today = true;               // the plan was read today (or the clock is not known)
  bool stale = false;              // service gave its last copy (the sheet did not answer)
  int n = 0, item = -1, setNo = 0, sets = 0, reps = 0, limit = -1;   // limit: -1 not given, 0 Off
  int setsTotal = 0, setsDone = 0;
  uint16_t weightTenths = 0xFFFF;
  uint32_t read = 0;
  String name;
};
void planBegin();                  // liftBegin()
void planAskSoon();                // the Lift app was opened: ask service at the next chance

void planActivity();               // a press in Lift, or a set: the minute asks go on for 20 minutes from now
uint32_t planAskNow();             // a person asks now (fresh); the number for planAskAnswer
bool planAskAnswer(uint32_t gen, String &words);   // that ask is answered: what came, in the stick's words
void planAfterSent();              // a set has just been sent: ask now (fresh)
void planAskCannot(const char *why);   // the asks waiting cannot be made (the testers' build: not paired)
int planLastAsk(String &words);    // seconds since the last ask (-1: none yet) and what it got
bool liftAppOnReady();             // app_lift.cpp: the Lift app is on a Ready screen
void planNetWork(bool signedTime = false);  // network task, after a signed answer and clock sync on testers
uint32_t planTodayId();            // holding the lock, read-only. 0 if no nonempty plan known to be today's
PlanView planView();               // holding the lock
void planOther();                  // the "Other exercise" row
bool planLabelNow(lf::LiftLabel &l, int rowLimit);   // the label for a set started now (false: none)
void planAfterSet(const lf::LiftLabel &l, const lf::LiftResult &r);   // a labelled set's result: move on if counted
void planClear();                  // forget the plan held and where he is in it (POST /lift/plan clear=1)
String planJson();                 // GET /lift/plan
// The label of the last recording (false: it had none).
bool liftLastLabel(lf::LiftLabel &l, int *number);
// Test only (POST /lift/test plan=1): the next test recording takes the plan's label as a real set would.
extern bool gLiftTestPlanLabel;
extern String gLiftTestLabelName;
extern int gLiftTestLabelReps;
extern bool gLiftTestOwn;
