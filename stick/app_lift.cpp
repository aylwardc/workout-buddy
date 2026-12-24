// app_lift.cpp: Lift (trial), SPEC section 11. Stick it on a barbell near the collar, Front, a 3-second count-in with
// ticks and a "go" beep (he is walking to the bar; those seconds are also the still stretch the maths needs), then it
// records the raw motion until Front (a press on a dark screen stops it at once) or 3 minutes. A double beep.

// ("Counting...", lift_maths.h, a port of service's analyze.py v3.1, in the saving task) and shows the result:
// reps (and partial reps), the best and the last rep's lifting speed, the slowdown between them, and whether the limit
// ("Limit 20%" row: Off, 10 ... 40 %) was passed, and at which rep. It stays until Front (he reads it during his rest).
// The recording itself: lift.cpp; getting it off: GET /lift on the page, stick.py lift.

// another; each pose is taken by itself after 3 s still (one beep), then the fit (lift_cal.h) and "Done" with a
// double beep, or "Try again" and why. Hold Side leaves and the kept calibration stays as it was.

// Ready leads with the next planned set ("Overhead press" / "65 lb, 5 reps"), Start starts THAT set (the recording
// carries its label), the result shows the target ("8 reps, plan 8"), and a counted set moves the plan on by itself.
// A row "Other exercise" picks another exercise of the plan. With no plan held the screens are exactly as before.

// recordings over Bluetooth; since 2026-12-09 its screen is app_phonelink.cpp, opened from Settings.

// gives reps shows the plan's number ("7 reps" / "from plan"), never asks by itself, and Side opens the change screen at
// the plan's number; keeping it unchanged writes nothing. A set with no plan reps: as before.

// plan row that gives reps has no "Counting..." (its result comes at once with the plan's number, the speeds when the
// maths has finished), the stick's own count is not shown beside "from plan", no limit line, no "Lift (trial)" title.

// strip on Result and Ready ("Rest 1:45" since the last set's recording ended: rest, a lsc::RestClock on the stick's
// own milliseconds, kept in memory only); Ready with a plan has no rows (Front: start, Side: other exercise, Hold
// Side: menu); Ready with no plan keeps Start and Limit; "Phone link" and "Delete all" moved to Settings.
// No set without an exercise, the plan asked for on a press, nothing stale between sets (2026-12-13b,

// set (Front); "Plan done" and Ready with no plan (no rows: the Limit row is gone, its setting kept) start nothing,
// Front asks for the plan there; holding Front on any Ready asks for it now; and until the last set's result is worked
// out Ready says "working it out" instead of showing the set just done as the next one.
#include <esp_timer.h>
#include "ui.h"
#include "screen.h"
#include "guard.h"
#include "bt.h"
#include "lift.h"
#include "tester_relay.h"
#include "lift_count.h"
#include "lift_screens.h"
#include "stick_painter.h"

// lift_screens.h draws through StickPainter (stick_painter.h): the screen's own text, boxes and hint lines

struct LiftApp : App {
  LiftApp() : App("Lift") {}
  enum St : uint8_t { READY, COUNT, REC, COUNTING, RESULT, CAL, CALEND, CALASK } st = READY;
  lsc::CalAsk calAsk;        // "Calibrate first?" when the person opens Lift and no calibration is kept (2026-12-08)
  // The rest counter (2026-12-09): when the last set's recording ended, on the stick's own milliseconds since it started
  // (esp_timer: millis()'s source, which runs on through the light sleep between sets and is never set or corrected,
  // unlike the wall clock). Set at the stop of a recording of his own that gave a file; put back if its saving then
  // could not start (no set). Read only when a screen is drawn: it never lights the screen or keeps the stick awake.
  lsc::RestClock rest, restBefore;
  static uint64_t nowMs() { return (uint64_t)(esp_timer_get_time() / 1000); }
  uint32_t pressedAt = 0, countFrom = 0;   // countFrom: the count-in's zero (when its first tick was heard)
  bool quiet = false, ownRec = false;
  int recNumber = 0;
  lsc::CalFeedback calFeedback;
  uint32_t calTicks = 0;   // liftCalRun().ticks last seen (a tick for each new pose)
  LiftCalRun calEnd;       // the finished run's result
  // test only (POST /lift/show): a given result shown in place of the real one
  bool testOn = false, testCounting = false;
  lf::LiftResult testRes;
  int testService = -1, testTarget = 0;
  // (2026-12-13b) the person's ask for the plan (planAskNow): its number, when it was made, when its answer came
  uint32_t askGen = 0, askMadeAt = 0, askDoneAt = 0;
  String askWords;
  
  // the count when it has reason to (askReasons). ask: 0 not asking, 1 the question, 2 changing the number. Nobody has
  // to answer: Hold Side, leaving the screen, the next set or 10 minutes mean "no answer" (never a yes). While the
  // question is open the recording is not sent (door.cpp), so it goes once, with the answer.
  uint8_t ask = 0, askBits = 0;
  int askNum = 0, askStart = 0, answered = -1, resFor = 0;   // askStart: the number the change screen opened at
  uint32_t askFrom = 0;
  bool testNamed = false;
  static const uint32_t ASK_MS = 600000;
  // (2026-12-08) a set from a plan row that gives reps: its result screen is shown while the maths is still working
  // (waiting), with the plan's number; the speeds come when the result does (arrive). waitPlan: that set's plan reps.
  bool waiting = false;
  int waitPlan = 0;

  // Which Ready is on the screen (lift_screens.h readyShows): "working it out" while the last set's result is not there,
  // else the plan's next set, "Plan done", or no plan
  lsc::ReadyShows readyNow() {
    PlanView pv = planView();
    return lsc::readyShows(liftPlanPending(), pv.held, pv.done);
  }
  // a person asks for the plan now (2026-12-13b): the note in the hint lines shows it going and what came
  void askNow() {
    askGen = planAskNow();
    askMadeAt = millis();
    if (!askMadeAt) askMadeAt = 1;
    askDoneAt = 0;
    askWords = "";
  }
  lsc::AskNote askNote() {
    lsc::AskNote n;
    if (!askGen) return n;
    if (!askDoneAt) {
      String w;
      if (planAskAnswer(askGen, w)) askWords = w;
      else if (millis() - askMadeAt > lsc::ASK_GIVE_UP_MS) askWords = "no answer";
      if (askWords.length()) { askDoneAt = millis(); if (!askDoneAt) askDoneAt = 1; }
    }
    if (!askDoneAt) { n.state = 1; return n; }
    if (millis() - askDoneAt > lsc::ASK_NOTE_MS) { askGen = 0; return n; }
    n.state = 2;
    n.words = askWords.c_str();
    return n;
  }

  // The test volume (POST /lift/test beeps=) holds for 5 minutes, then the built-in one is back by itself.
  // It used to hold until a restart: on 2026-12-02 the planning session set it to 0 for a silent check and
  
  static int beepVolume(int normal = LIFT_BEEP_VOLUME) {
    if (gLiftTestBeepVolume >= 0 && millis() - gLiftTestBeepSetMs > 300000UL) gLiftTestBeepVolume = -1;
    return gLiftTestBeepVolume >= 0 ? gLiftTestBeepVolume : normal;
  }

  // the result to show: the test one, or the last recording's own (and service's count of it, when known)
  bool result(lf::LiftResult &r, int &service) {
    if (testOn) { r = testRes; service = testService; return true; }
    int n = 0;
    if (!liftLastResult(r, &n)) return false;
    service = n ? doorLiftServiceReps(n) : -1;
    return true;
  }
  // the result shown came from a set with an exercise name (its plan label): only such a set can teach, so only it asks
  bool named() {
    if (testOn) return testNamed;
    lf::LiftLabel l;
    int n = 0;
    return liftLastLabel(l, &n) && n == resFor && l.exercise[0];
  }
  // why to ask (LiftAnswer.asked bits): 1 not learned yet (or the learned layer failed), 2 the confidence is low or
  // medium, 4 the count is not the plan's reps, 8 the general maths and the profile disagree. 0: no reason, no question.
  static uint8_t askReasons(const lf::LiftResult &r, int tg) { return lcn::askReasons(r, tg); }   // (lift_count.h)
  void beginResult() {
    endAsk();
    answered = -1;
    lf::LiftResult r;
    int gs = -1;
    if (!result(r, gs)) return;
    if (!testOn) liftLastResult(r, &resFor);
    int tg = target();
    uint8_t b = named() ? askReasons(r, tg) : 0;
    askBits = lcn::asksByItself(r, tg, b) ? b : 0;   // a planned set is not asked: the plan's reps are taken
    if (askBits) {
      ask = 1;
      askNum = r.reps;
      askFrom = millis();
      if (!testOn) gLiftAskingFor = resFor;
    }
  }
  void endAsk() {   // no answer (or the answer given): the recording may be sent
    ask = 0;
    gLiftAskingFor = 0;
  }
  // Written at once. Before the maths has finished (waiting) the stick's own count is not known yet: "shown" goes as
  // SHOWN_LATER and lift.cpp fills it in from the result under its file lock (lift_count.h fillShown), so the block is
  // the same as for a change made after the result, wherever the person is by then.
  void giveAnswer(int reps, uint8_t how) {
    lf::LiftResult r;
    int gs = -1;
    bool have = !waiting && result(r, gs);
    uint8_t shown = have ? r.reps : lcn::SHOWN_LATER;
    if (!testOn && !liftSetAnswer(resFor, reps, how, askBits, shown)) {
      flash("Not kept", "try again", 2000);
      return;
    }
    answered = reps;
    endAsk();
  }
  // the plan's reps of the set on the screen, also while its result is not there yet
  int planFor() {
    if (waiting) return testOn ? testTarget : waitPlan;
    return target();
  }
  // the result of a set whose screen came before it: the speeds fill in, or a bad result replaces the screen (the plan
  // moved on, or not, by itself in lift.cpp as always). A number kept before it stays; a change screen still open stays
  // open unless the result cannot be changed (the stick fell, or it was not worked out).
  void arrive() {
    waiting = false;
    askBits = 0;   // a planned set is never asked by itself
    lf::LiftResult r;
    int gs = -1;
    if (!result(r, gs)) { endAsk(); st = READY; return; }
    if (!testOn) liftLastResult(r, &resFor);
    if (ask == 2 && !lcn::canChange(r, planFor(), named())) endAsk();
    screenPressed();   // lit when it is ready, as before
  }
  // the plan's reps for the result shown (0 = none: a set with no plan, or none given)
  int target() {
    if (testOn) return testTarget;
    lf::LiftLabel l;
    int n = 0;
    lf::LiftResult r;
    int rn = 0;
    if (!liftLastLabel(l, &n) || !liftLastResult(r, &rn) || n != rn) return 0;
    return l.reps;
  }

  void open() override {
    relayLift(gOpenedByPerson);
    planAskSoon();   // the plan may have changed in the sheet: ask service at the next chance
    if (gOpenedByPerson) planActivity();   // opening Lift is a press: the minute asks go on from here
    if (liftPhase() == L_RECORDING) { st = REC; ownRec = !liftTestRun() || gLiftTestOwn; gLiftTestOwn = false; }
    else if (liftPhase() == L_CALIBRATING) { st = CAL; calTicks = liftCalRun().ticks; calFeedback = {}; }
    else if (st == CAL || st == CALEND || st == CALASK) st = READY;
    // "Calibrate first?": only when the person opened Lift from the menu, none is kept and nothing is going on
    bool idle = st == READY && liftPhase() == L_IDLE && !liftBusy() && !testOn && !waiting;
    if (calAsk.opened(gOpenedByPerson, liftCalKept(nullptr), idle)) st = CALASK;
  }
  void close() override {
    relayLift(false);
    if (st == CAL) liftCalCancel();   // left some other way than hold Side: nothing kept, the chip put back
    if (st == CAL || st == CALEND) st = READY;
    if (st == RESULT) { endAsk(); waiting = false; st = READY; }   // leaving the result: no answer
    if (st == CALASK) { calAsk.skip(); st = READY; }               // left without answering: skipped for this opening
  }

  void startCal() {
    String why;
    if (!liftCalStart(why)) {
      int k = why.indexOf('|');
      flash(why.substring(0, k), why.substring(k + 1), 3000);
      return;
    }
    calTicks = liftCalRun().ticks;
    calFeedback = {};
    st = CAL;
  }

  // The recording has stopped (Front, or by itself): the double beep, then Counting... until the maths is done.
  void stopped() {
    uint64_t stopAt = nowMs();   // the rest counts from here (the stop was this loop, or the one before)
    recNumber = liftLastNumber();
    if (!ownRec) { st = READY; return; }   // a test from afar: no beep, no screen of its own, no rest counter
    planActivity();   // a set: the plan is asked for every minute for 20 minutes from here (on Ready)
    int v = beepVolume();
    if (v > 0) cuePlay(sg::CUE_DOUBLE, sg::CUE_DOUBLE_MS, v);
    screenPressed();   // lit: the result comes in a moment
    if (!recNumber) { flash("Not saved", "no readings", 2500); st = READY; return; }   // no set: the counter goes on
    restBefore = rest;
    rest.ended(stopAt);
    testOn = testCounting = false;
    // a set from a plan row that gives reps: no "Counting...", its result screen at once (2026-12-08)
    lf::LiftLabel l;
    int ln = 0;
    waitPlan = liftLastLabel(l, &ln) && ln == recNumber ? l.reps : 0;
    if (lcn::resultBeforeMaths(waitPlan)) {
      endAsk();
      answered = -1;
      askBits = 0;
      resFor = recNumber;
      waiting = true;
      st = RESULT;
      return;
    }
    st = COUNTING;
  }

  void tick() override {
    if (st == COUNT) {
      if (!countFrom) {
        uint32_t h = toneHeardMs();
        if (h) countFrom = h;
        else if (millis() - pressedAt > 2000) countFrom = millis();   // the speaker did not start: count anyway
      }
      if (countFrom && millis() - countFrom >= 3000) {
        String why;
        if (liftStart(false, 0, 0, why)) { st = REC; ownRec = true; }
        else {
          toneStop();
          int k = why.indexOf('|');
          flash(why.substring(0, k), why.substring(k + 1), 3000);
          st = READY;
        }
      }
    } else if (st == REC) {
      if (liftPhase() != L_RECORDING) stopped();   // stopped by itself (3 minutes, room, chip)
    } else if (st == COUNTING) {
      lf::LiftResult r;
      int n = 0;
      if (!testCounting && liftLastResult(r, &n) && n == recNumber) {
        st = RESULT;
        beginResult();
        screenPressed();   // lit when it is ready (a set stopped by itself may have gone dark)
      }
    } else if (st == CAL) {
      LiftCalRun r = liftCalRun();
      // Consume each acceptance once, even during a silent test or an alarm.
      if (r.ticks != calTicks) {
        int volume = alarmRinging() ? 0 : beepVolume(CAL_BEEP_VOLUME);
        sg::calibrationCue(calTicks, r.ticks, r.result == 1, volume, cuePlay);
        calFeedback.accepted(millis(), volume > 0);
      }
      if (liftPhase() != L_CALIBRATING) {
        calEnd = r;
        screenPressed();
        st = r.result ? CALEND : READY;
      }
    } else if (st == RESULT) {
      if (waiting) {
        lf::LiftResult r;
        int n = 0;
        if (testOn) { if (!testCounting) arrive(); }
        else if (liftLastResult(r, &n) && n == recNumber) arrive();
        else if (liftLastNumber() != recNumber) {   // the saving could not start (lift.cpp): no result will come
          waiting = false;
          endAsk();
          rest = restBefore;   // no set: the rest counts on from the last real one
          st = READY;
          flash("Not saved", "try again", 2500);
          return;
        }
      }
      if (ask && millis() - askFrom > ASK_MS) endAsk();   // left unanswered: no answer, the recording may go
    } else if (st == CALEND) {
    } else if (liftPhase() == L_RECORDING) {   // a test from afar started while the app is open
      st = REC;
      ownRec = gLiftTestOwn;   // TEST ONLY (phase B, own=1): shown as its own (Counting, the result, the question)
      gLiftTestOwn = false;
    }
  }

  // ---------------------------------------------------------------- drawing
  // the result screen (lift_screens.h): waiting for the speeds, a planned set, its own count, or a bad result
  void drawResult() {
    lsc::ResultIn in;
    in.waiting = waiting;
    in.plan = planFor();
    in.answered = answered;
    in.named = named();
    in.rest = rest.seconds(nowMs());
    if (!waiting && !result(in.r, in.service)) { st = READY; return; }
    StickPainter p;
    lsc::drawResult(p, in);
  }

  // "7 reps?" and changing the number (2026-12-04 phase B; larger and with no title since 2026-12-08)
  void drawAsk() {
    lf::LiftResult r;
    int gs = -1;
    bool have = !waiting && result(r, gs);
    if (!have && !waiting) { endAsk(); return; }
    StickPainter p;
    if (ask == 1 && have) lsc::drawQuestion(p, r, askBits, planFor());
    else lsc::drawChange(p, askNum, planFor(), have ? r.reps : -1);
  }

  void draw() override {
    const int W = lay::W;
    gCanvas.fillScreen(col::BG);
    drawStatus();   // no "Lift (trial)" title since 2026-12-08 (Calibrate and Phone link keep theirs)
    if ((st == READY || st == RESULT) && relayPairing()) {
      txt("Phone code", W / 2, 76, 16, true, col::TEXT, CENTER);
      txt(relayStatus(), W / 2, 115, 26, true, col::TEXT, CENTER);
      txt("Enter on phone", W / 2, 157, 14, false, col::DIM, CENTER);
      return;
    }
    if (st == COUNT) {
      int n = 3;
      if (countFrom) n = 3 - (int)((millis() - countFrom) / 1000);
      if (n < 1) n = 1;
      txt("Starting in", W / 2, 68, 16, false, col::DIM, CENTER);
      txt(String(n), W / 2, 122, 40, true, col::TEXT, CENTER);
      txt("Walk to the bar", W / 2, 152, 14, false, col::DIM, CENTER);
      drawHints("Front: cancel");
      return;
    }
    if (st == REC) {
      StickPainter p;
      lsc::drawRecording(p, liftElapsedMs() / 1000, liftMaxSeconds(), ownRec);
      return;
    }
    if (st == COUNTING) {   // only a set with no plan reps comes here (a planned one goes straight to its result)
      StickPainter p;
      lsc::drawCounting(p, (int)(liftLastSeconds() + 0.5f));
      return;
    }
    if (st == RESULT) {
      if (ask) drawAsk();
      else drawResult();
      return;
    }
    if (st == CAL) {
      drawCal();
      return;
    }
    if (st == CALEND) {
      gCanvas.fillScreen(col::BG);
      drawStatus();
      drawTitle("Calibrate");
      if (calEnd.result == 1) {
        txt("Done", W / 2, 84, 22, true, col::OK, CENTER);
        txt("largest offset", W / 2, 112, 14, false, col::DIM, CENTER);
        txt(String((int)lroundf(calEnd.maxOffMg)) + " mg", W / 2, 138, 22, true, col::TEXT, CENTER);
        drawHints("Front: back");
      } else {
        txt("Try again:", W / 2, 84, 20, true, col::WARN, CENTER);
        txt(calEnd.why, W / 2, 110, 16, false, col::TEXT, CENTER, W - 4);
        txt(liftCalKept(nullptr) ? "the last one stays" : "nothing kept", W / 2, 140, 14, false, col::DIM, CENTER, W - 4);
        drawHints("Front: start again", "Hold Side: leave");
      }
      return;
    }
    if (st == CALASK) {
      StickPainter p;
      lsc::drawCalQuestion(p);
      return;
    }
    lsc::ReadyShows rs = readyNow();
    lsc::AskNote an = askNote();
    if (rs == lsc::RS_PENDING) {   // the last set's result not there yet: nothing of any set as the next
      StickPainter p;
      lsc::drawPending(p, rest.seconds(nowMs()), an);
      return;
    }
    if (rs == lsc::RS_NO_PLAN) {
      lsc::NoPlanIn in;
      in.rest = rest.seconds(nowMs());
      String w;
      in.askedAgo = planLastAsk(w);
      if (!wifiUp() && !relayReady()) in.words = relayEnabled() ? "Connect in Today" : "offline", in.bad = true;
      else if (in.askedAgo >= 0) {
        in.words = w.c_str();
        in.bad = !w.startsWith("got ") && w != "nothing planned";
      }
      in.ask = an;
      StickPainter p;
      lsc::drawNoPlan(p, in);
      return;
    }
    drawPlanReady(planView(), an);
  }

  // ---------------------------------------------------------------- Ready with a plan (2026-12-03; version C 2026-12-09)
  // No rows: the exercise, the weight, "x 5" and "set 2 of 3", the rest strip; one warning when it applies (room running
  // out, or the plan not read today). Side goes to another exercise (planOther); with a plan of one exercise that
  // changes nothing on the screen, so the Side hint is left out then (the press still does what it always did).
  void drawPlanReady(const PlanView &pv, const lsc::AskNote &an) {
    lsc::PlanReadyIn in;
    in.done = pv.done;
    in.setsDone = pv.setsDone;
    in.setsTotal = pv.setsTotal;
    in.name = pv.name.c_str();
    in.weight = lsc::weightText(pv.weightTenths);
    in.reps = pv.reps;
    in.setNo = pv.setNo;
    in.sets = pv.sets;
    in.extra = pv.extra;
    in.warn = lsc::planWarning(liftRoomSeconds(), pv.today, shortDate(pv.read).c_str());
    if (in.warn.empty() && relayEnabled() && !relayReady()) in.warn = "Connect in Today";
    in.other = pv.n > 1 || pv.done;
    in.rest = rest.seconds(nowMs());
    in.ask = an;
    StickPainter p;
    lsc::drawPlanReady(p, in);
  }

  static String shortDate(uint32_t when) {   // "Dec 2"
    time_t t = when;
    struct tm lt;
    localtime_r(&t, &lt);
    static const char *const M[12] = {"Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"};
    return String(M[lt.tm_mon % 12]) + " " + String(lt.tm_mday);
  }

  void drawCal() {
    const int W = lay::W;
    gCanvas.fillScreen(col::BG);
    drawStatus();
    drawTitle("Calibrate");
    LiftCalRun r = liftCalRun();
    StickPainter p;
    uint32_t heardAt = toneHeardMs();
    lsc::drawCalPose(p, r.taken, r.status, (int)r.stillS, calFeedback.showing(millis(), heardAt));
    // six dots: the poses taken
    for (int k = 0; k < 6; k++) {
      int x = W / 2 - 40 + k * 16;
      if (k < r.taken) gCanvas.fillCircle(x, 152, 5, col::OK);
      else gCanvas.drawCircle(x, 152, 5, col::DIM);
    }
  }

  // ---------------------------------------------------------------- buttons
  void front() override {
    switch (st) {
      case CALASK:   // the Calibrate screens; they end at Ready, done or not (a refusal says why, then Ready)
        calAsk.start();
        st = READY;
        startCal();
        return;
      case CAL:
        return;   // nothing: the poses are taken by themselves (hold Side leaves)
      case CALEND:
        if (calEnd.result == 1) st = READY;
        else startCal();
        return;
      case COUNTING:
        return;   // a moment: the result comes by itself
      case RESULT: {
        lf::LiftResult r;
        int gs = -1;
        bool have = !waiting && result(r, gs);
        if (ask == 1 && have) { giveAnswer(r.reps, 1); return; }                       // yes
        if (ask == 2 && (have || waiting)) {   // their own number (a planned set: only a changed one is written)
          uint8_t how = lcn::keepHow(planFor() > 0, askStart, askNum, have ? r.reps : -1);
          if (how) giveAnswer(askNum, how);
          else endAsk();   // kept as it was: nothing written, back to the result
          return;
        }
        endAsk();
        waiting = false;   // left before the speeds came: the result is still worked out and kept, the plan moves on
        st = READY;        // (2026-12-13b) Ready says "working it out" until it has: never the set just done as the next
        return;
      }
      case READY: {
        planActivity();
        lsc::ReadyShows rs = readyNow();
        if (rs == lsc::RS_PENDING) return;   // a second or two: the next set is not known yet
        if (!lsc::frontStarts(rs)) { askNow(); return; }   // "Plan done", or no plan: Front asks for the plan
        // the same refusals as liftStart (one rule, lift.cpp liftMayStart), before the count-in (no beeps for nothing)
        String why;
        if (!liftMayStart(false, why)) {
          int k = why.indexOf('|');
          flash(why.substring(0, k), why.substring(k + 1), 3000);
          return;
        }
        int v = beepVolume();
        quiet = v == 0;
        pressedAt = millis();
        countFrom = quiet ? pressedAt : 0;
        if (!quiet) cuePlay(sg::CUE_COUNT_IN, sg::CUE_COUNT_IN_MS, v);
        st = COUNT;
        return;
      }
      case COUNT:
        toneStop();
        st = READY;
        flash("Cancelled");
        return;
      case REC:
        if (!ownRec) return;   // a test from afar ends by itself
        liftStop(LS_FRONT);
        stopped();
        return;
    }
  }
  void side() override {
    if (st == RESULT && waiting) {   // the speeds not there yet: Side changes the number all the same
      if (ask == 2) { askNum = lcn::changeStep(askNum, lcn::changeAct(false, false)); askFrom = millis(); return; }
      ask = 2;
      askNum = askStart = answered >= 0 ? answered : planFor();
      askFrom = millis();
      if (!testOn) gLiftAskingFor = resFor;
      return;
    }
    if (st == RESULT) {
      lf::LiftResult r;
      int gs = -1;
      if (!result(r, gs)) return;
      if (ask == 1) { ask = 2; askNum = askStart = r.reps; askFrom = millis(); return; }
      if (ask == 2) { askNum = lcn::changeStep(askNum, lcn::changeAct(false, false)); askFrom = millis(); return; }
      int tg = target();
      if (lcn::canChange(r, tg, named())) {   // a change afterwards (it did not ask, the answer was wrong, or a planned set)
        ask = 2;
        askNum = askStart = lcn::changeStart(r, tg, answered);
        askFrom = millis();
        if (!testOn) gLiftAskingFor = resFor;
      }
      return;
    }
    if (st == CALASK) { calAsk.skip(); st = READY; return; }   // skip: Ready, asked again at the next opening
    if (st == READY) {
      planActivity();
      lsc::ReadyShows rs = readyNow();
      if (rs == lsc::RS_PLAN || rs == lsc::RS_DONE) planOther();   // "Side: other exercise" (an extra set after done)
    }
  }
  bool sideHold() override {
    if (st == COUNT) { toneStop(); st = READY; return true; }
    if (st == CALASK) return false;   // the menu, as its hint says (close() counts it as skipped)
    if (st == CAL) { liftCalCancel(); st = READY; flash("Left", "no change"); return true; }
    if (st == CALEND) { st = READY; return true; }
    if (st == RESULT) {
      // the change screen: back to the result, nothing kept (2026-12-13; Side is -1 and holding Front +1 now)
      if (ask == 2) { endAsk(); return true; }   // lcn::CA_CANCEL
      endAsk();   // no answer
      waiting = false;
      st = READY;
      return true;
    }
    if (st == READY) { planActivity(); return false; }
    return true;   // recording or counting: holding Side does not leave
  }
  
  // (2026-12-13b) on Ready: holding Front asks for the plan now ("Front: go, hold: plan")
  void frontHold() override {
    if (st == RESULT && ask == 2) { askNum = lcn::changeStep(askNum, lcn::changeAct(true, true)); askFrom = millis(); }
    else if (st == READY) askNow();
  }
  // lit for the count-in and all through Calibrate (he has to see what it wants); while recording it may go dark,
  // and the result may dim and go dark like any screen: it stays on the Lift app until Front (read during the rest)
  bool busy() override {
    if (relayPairing() && (st == READY || st == RESULT)) return true;
    return st == COUNT || st == CAL;
  }
  bool keepOnScreen() override { return (st != READY && st != CALASK) || liftBusy(); }
  bool actsInDark(bool front) override { return front && st == REC && ownRec; }   // Front stops at once

  void show(const LiftShow &s) {
    if (s.clear) {
      testOn = testCounting = false;
      if (st == RESULT || st == COUNTING) { endAsk(); waiting = false; st = READY; }
      return;
    }
    if (st == REC || st == COUNT || st == CAL || liftBusy()) return;   // never over a recording, count or Calibrate
    // (2026-12-08) a test result for a set already on screen waiting for its speeds: it arrives as a real one would
    // (a change screen open or a number kept stays)
    bool late = st == RESULT && waiting && testOn && !s.counting;
    if (st == CALASK) { calAsk.skip(); st = READY; }   // a test from afar: never under the question
    testOn = true;
    testRes = s.r;
    testService = s.service;
    testTarget = s.target;
    testCounting = s.counting;
    testNamed = s.named;
    if (late) { arrive(); return; }
    // counting=1 with target>0: a planned set before its maths has finished (no "Counting...", the plan's number)
    if (s.counting && lcn::resultBeforeMaths(s.target)) {
      endAsk();
      answered = -1;
      askBits = 0;
      waiting = true;
      st = RESULT;
      return;
    }
    waiting = false;
    st = s.counting ? COUNTING : RESULT;
    if (st == RESULT) beginResult();
  }
};

static LiftApp &liftInstance() { static LiftApp a; return a; }
App *liftApp() { return &liftInstance(); }
bool liftAppOnReady() { return liftInstance().st == LiftApp::READY; }
void liftAppShow(const LiftShow &s) { liftInstance().show(s); }
