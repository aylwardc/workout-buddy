

// through a Painter that calls txt / textW / fillRound / drawHints; the host test test_liftscreen.cpp draws the very same
// code into pictures with the stick's own fonts (fonts_data.h) and checks what each screen says. So the pictures come
// from this code, not from a copy of it.
//

// assuming plan reps"; "Don't show limit %, make the text larger, we don't need the lift app title". So:
//   - a set from a plan row that gives reps has no "Counting..." screen: its result comes at once with the plan's
//     number, and the speeds are filled in when the maths has finished ("speeds coming" until then);
//   - the stick's own count is never shown beside "from plan" (nor on the change screen);
//   - no limit line on any result screen, nothing about the limit on the plan's Ready screen (the Limit ROW of Ready
//     with no plan stays, and the limit is still worked out and written to the file);
//   - no "Lift (trial)" title (Calibrate keeps its own);

// there's a place to add a rest counter Somewhere on the screens That are visible between sets ... remove from the stick
// [what is not needed] to clear up more screen real estate to increase text size." So, on Result and Ready:
//   - a strip under the status line: "Rest" and the time since the last set's recording ended in 40 px digits
//     (RestClock below), blank before the first set; a thin line under it at y 61;
//   - Ready with a plan has no rows: the name, the weight in 40 px digits with "lb", "x 5" in 36 px digits and "set 2
//     of 3" in green; Front starts, Side goes to another exercise, Hold Side the menu (the hints say so);
//   - Result: the reps in 40 px digits, where the number came from, the speeds (16 px label, 20 px value), the doubt
//     line; two hint lines only, so its divider sits 19 px lower (hintsLow, y 200) and the content may reach y 196;
//   - "Phone link" and "Delete all" left Lift for Settings (app_settings.cpp).

// at once on a press, and no screen showing an earlier set's numbers after fast presses. So "Plan done" and Ready with
// no plan start nothing (Front asks for the plan there; no rows, no Limit row), holding Front on any Ready asks for the
// plan (the note in the hint lines, readyHints), and Ready shows "working it out" until the last set's result is there.
// Nothing here decides a count, a question or what is written: lift_count.h does (and the app).
//
// Screen: 135 x 240 upright. The status line (clock, battery) is drawn by the app above y = 18; the hint lines below
// y = 181 (drawHints), or below y = 200 (hintsLow). Every text's y is its baseline.
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <string>
#include <vector>
#include "lift_fifo.h"
#include "lift_count.h"

#ifndef SERVER_WORD
#define SERVER_WORD "service"
#endif

namespace lsc {

const int W = 135;
const int BOTTOM = 177;       // three hint lines: nothing drawn below this line but the hints (they start at 181)
const int BOTTOM_LOW = 196;   // two hint lines (hintsLow): the divider at 200, the content down to here

// (2026-12-13) LINE: the hint divider's grey (the update bar); HINT: a hint line's grey (the pairing screen's last line)
enum Ink : uint8_t { TEXT, DIM, WARN, OK, REC, WHITE, SEL, BAD, SUB_ON, LINE, HINT };
enum Al : uint8_t { L, C, R };

struct Painter {
  virtual ~Painter() {}
  virtual int w(const std::string &s, int px, bool bold) = 0;   // width as drawn
  virtual void text(const std::string &s, int x, int y, int px, bool bold, Ink c, Al a, int maxW) = 0;
  virtual void box(int x, int y, int w, int h, int r, Ink c) = 0;   // a filled rounded box
  virtual void hints(const char *a, const char *b = nullptr, const char *c = nullptr) = 0;
  // (version C) one or two hint lines with the divider 19 px lower (y 200), the same spacing: screens whose buttons
  // fit in two lines give the third line's room to the content
  virtual void hintsLow(const char *a, const char *b = nullptr) = 0;
  virtual void hline(int y) = 0;   // a thin line across the screen, the hint divider's colour
};

inline std::string num(int n) { return std::to_string(n); }
inline std::string speed(uint16_t mms) {   // "0.52"
  char b[16];
  snprintf(b, sizeof b, "%.2f", mms / 1000.0);
  return b;
}
inline int slowedPct(const lf::LiftResult &r) { return (r.slowedPm + 5) / 10; }
inline std::string minSec(uint32_t s) {   // "1:05"
  char b[16];
  snprintf(b, sizeof b, "%lu:%02lu", (unsigned long)(s / 60), (unsigned long)(s % 60));
  return b;
}
inline std::string repsWord(int n) { return n == 1 ? " rep" : " reps"; }
// the largest regular size from 16 down to 13 at which s fits in maxW
inline int fitRegular(Painter &p, const std::string &s, int maxW) {
  for (int px : {16, 15, 14})
    if (p.w(s, px, false) <= maxW) return px;
  return 13;
}

// ---------------------------------------------------------------- the rest counter (version C, 2026-12-09)
// "Rest 1:45": the time since the last set's recording ENDED (the stop, by Front or by itself), counting up. Kept in
// memory only. The clock is the stick's own milliseconds since it started (app_lift.cpp gives esp_timer_get_time() /
// 1000, the source of millis(): it runs on through the light sleep between sets, as power.cpp's own sleep measurement
// and screen_idle.h rely on; nothing ever sets or corrects it, so it never goes backwards; 64 bits, so it never wraps).
// Never the wall clock, which service's time and the drift correction after a sleep can move. Nothing before the
// first set after a start; gone at 15:00, and the next set is then the first of a session again. It only answers a
// look: it keeps nothing lit and nothing awake, and draws nothing when it is not sure.
const uint32_t REST_SHOW_MS = 15UL * 60UL * 1000UL;
struct RestClock {
  bool have = false;
  uint64_t endMs = 0;
  void ended(uint64_t nowMs) { have = true; endMs = nowMs; }
  void forget() { have = false; }
  // whole seconds since the end (0 .. 899), or -1: nothing to show (no set yet, 15 minutes up, or a time that cannot be)
  int seconds(uint64_t nowMs) {
    if (!have) return -1;
    if (nowMs < endMs || nowMs - endMs >= REST_SHOW_MS) { have = false; return -1; }
    return (int)((nowMs - endMs) / 1000);
  }
};
inline bool restShown(int s) { return s >= 0 && s < (int)(REST_SHOW_MS / 1000); }

// The strip under the status line: "Rest" at the left (grey), the time at the right (white) on one baseline, then the
// thin line at y 61. Up to 9:59 the time is in the 40 px digits beside "Rest" at 18 px bold (the widest, "0:04", leaves
// 6 px between them); from 10:00 the digits are a size smaller (36 px) beside "Rest" at 14 px, so "10:00" fits. The size
// depends only on that, never on which digits are showing, so the number does not change size while it counts. Blank
// (the line only) when there is nothing to show, so nothing else on the screen moves.
const int STRIP_LINE = 61;
inline void restStrip(Painter &p, int rest) {
  if (restShown(rest)) {
    bool small = rest >= 600;
    p.text("Rest", 4, 52, small ? 14 : 18, !small, DIM, L, W - 8);
    p.text(minSec(rest), W - 4, 54, small ? 36 : 40, true, TEXT, R, W - 8);
  }
  p.hline(STRIP_LINE);
}

// ---------------------------------------------------------------- pieces
// a run of pieces on one baseline (a number in the digit font beside words in a bold font)
struct Seg {
  std::string s;
  int px;
  bool bold;
  Ink c;
};
inline int runW(Painter &p, const std::vector<Seg> &r) {
  int w = 0;
  for (auto &g : r) w += p.w(g.s, g.px, g.bold);
  return w;
}
inline void drawRun(Painter &p, const std::vector<Seg> &r, int x, int y, Al a) {
  int w = runW(p, r);
  int cx = a == L ? x : a == R ? x - w : x - w / 2;
  for (auto &g : r) {
    int gw = p.w(g.s, g.px, g.bold);
    p.text(g.s, cx, y, g.px, g.bold, g.c, L, gw + 1);
    cx += gw;
  }
}
// the first run of the list that fits in maxW (the last one whatever)
inline const std::vector<Seg> &firstFit(Painter &p, const std::vector<std::vector<Seg>> &opts, int maxW) {
  for (auto &o : opts)
    if (runW(p, o) <= maxW) return o;
  return opts.back();
}

// ---------------------------------------------------------------- the result screen
struct ResultIn {
  bool waiting = false;   // a set from a plan row with reps whose maths has not finished: r is not known yet
  int plan = 0;           // the plan's reps for this set (0: no plan, or a plan row without reps)
  int answered = -1;      // the number kept on the change screen for this set (-1: none)
  lf::LiftResult r = {};  // the stick's own result (not read while waiting)
  int service = -1;     // service's count of it, when known (-1)
  bool named = false;     // the set had an exercise name (it may be asked about / fixed)
  int rest = -1;          // seconds since the set's recording ended (RestClock; -1: none shown)
};

// What the result screen is showing (for the host test and the report): which of the screens below.
enum Kind : uint8_t { K_WAITING, K_PLANNED, K_OWN, K_NO_REPS, K_FELL, K_NOT_COUNTED };
inline Kind kindOf(const ResultIn &in) {
  if (in.waiting) return K_WAITING;
  const lf::LiftResult &r = in.r;
  if (!(r.flags & 1)) return K_NOT_COUNTED;
  if (r.trust == 4) return K_FELL;
  if (!r.reps) return K_NO_REPS;
  return lcn::fromPlan(r, in.plan) ? K_PLANNED : K_OWN;
}

inline const char *speedDoubt(uint8_t trust) {   // about the speeds (trust 1 "count doubtful" is about the count)
  return trust == 2 ? "speeds doubtful" : trust == 3 ? "stick turned on bar" : nullptr;
}

// Under the strip (version C): "7 reps" with the number in 40 px digits and the word at 22 px, one line under it
// ("from plan", "you said", a note about the count), the speeds (16 px grey label, 20 px value, right-aligned), and one
// last line (a doubt about the speeds, or a second note). With that last line everything sits a little higher.
const int RES_BIG_Y = 102, RES_MARK_Y = 121, RES_SPEED_Y = 145, RES_SPEED_STEP = 22;
const int RES_BIG_Y2 = 98, RES_MARK_Y2 = 116, RES_SPEED_Y2 = 138, RES_SPEED_STEP2 = 19, RES_EXTRA_Y = 196;
inline void repsRun(Painter &p, int n, int y) {
  drawRun(p, {{num(n), 40, true, TEXT}, {repsWord(n), 22, true, TEXT}}, W / 2, y, C);
}
inline void markLine(Painter &p, const std::string &s, Ink c, int y) {
  p.text(s, W / 2, y, fitRegular(p, s, W - 6), false, c, C, W - 4);
}
inline void speedLines(Painter &p, const lf::LiftResult &r, int y, int step) {
  auto line = [&](int yy, const char *label, const std::string &v) {
    int vw = p.w(v, 20, true);
    p.text(label, 4, yy, 16, false, DIM, L, W - 12 - vw);
    p.text(v, W - 4, yy, 20, true, TEXT, R, W - 8);
  };
  line(y, "best", speed(r.bestMms) + " m/s");
  line(y + step, "last", speed(r.lastMms) + " m/s");
  line(y + 2 * step, "slowed", num(slowedPct(r)) + "%");
}
inline void saidLine(Painter &p, int answered, int y) {
  if (answered >= 0) p.text("you said " + num(answered), W / 2, y, 16, false, OK, C, W - 4);
}
// the number, its mark, the speeds (or "speeds coming") and the last line: the one shape of the counted results
inline void countedBody(Painter &p, int n, const std::string &mk, Ink mkC, const lf::LiftResult *r,
                        const std::string &extra, Ink extraC) {
  bool low = !extra.empty();
  repsRun(p, n, low ? RES_BIG_Y2 : RES_BIG_Y);
  if (!mk.empty()) markLine(p, mk, mkC, low ? RES_MARK_Y2 : RES_MARK_Y);
  if (!r) p.text("speeds coming", W / 2, 158, 16, false, DIM, C, W - 4);
  else if (low) speedLines(p, *r, RES_SPEED_Y2, RES_SPEED_STEP2);
  else speedLines(p, *r, RES_SPEED_Y, RES_SPEED_STEP);
  if (low) markLine(p, extra, extraC, RES_EXTRA_Y);
}

inline void drawResult(Painter &p, const ResultIn &in) {
  const lf::LiftResult &r = in.r;
  restStrip(p, in.rest);
  switch (kindOf(in)) {
    case K_WAITING: {   // the plan's number at once; the speeds when the maths has finished
      int n = in.answered >= 0 ? in.answered : in.plan;
      countedBody(p, n, in.answered >= 0 ? "you said" : "from plan", in.answered >= 0 ? OK : DIM, nullptr, "", DIM);
      p.hintsLow("Front: done", "Side: change");
      return;
    }
    case K_PLANNED: {   // the plan's number (or the one given here), marked where it came from; never the stick's own
      const char *d = speedDoubt(r.trust);
      countedBody(p, lcn::shownReps(r, in.plan, in.answered), in.answered >= 0 ? "you said" : "from plan",
                  in.answered >= 0 ? OK : DIM, &r, d ? d : "", WARN);
      p.hintsLow("Front: done", "Side: change");
      return;
    }
    case K_OWN: {   // no plan reps: the stick's own count (there the count is the stick's)
      // notes about the count, most important first; the first goes under the number, the next on the last line when
      // the speeds have no doubt of their own
      std::vector<std::pair<std::string, Ink>> notes;
      bool canFix = lcn::canChange(r, in.plan, in.named);
      if (in.answered >= 0) notes.push_back({"you said " + num(in.answered), OK});
      if (in.service >= 0 && in.service != r.reps)
        notes.push_back({SERVER_WORD ": " + num(in.service) + repsWord(in.service), WARN});
      if (r.trust == 1) notes.push_back({"count doubtful", WARN});
      if (r.partials) notes.push_back({"+" + num(r.partials) + " partial", DIM});
      if (in.answered < 0 && canFix && in.plan <= 0 && r.mathsVersion >= 3)
        notes.push_back({r.countedBy == 2 ? "learned, " + num(r.profileSets) + (r.profileSets == 1 ? " set" : " sets")
                                          : std::string("not learned yet"), DIM});
      std::string mk = notes.size() ? notes[0].first : "";
      Ink mkC = notes.size() ? notes[0].second : DIM;
      std::string ex;
      Ink exC = WARN;
      if (const char *d = speedDoubt(r.trust)) ex = d;
      else if (notes.size() > 1) ex = notes[1].first, exC = notes[1].second;
      countedBody(p, r.reps, mk, mkC, &r, ex, exC);
      if (canFix) p.hintsLow("Front: done", in.plan > 0 ? "Side: change" : "Side: fix count");
      else p.hintsLow("Front: done");
      return;
    }
    case K_NO_REPS: {
      p.text("No reps", W / 2, 92, 26, true, TEXT, C, W - 4);
      p.text("found", W / 2, 120, 26, true, TEXT, C, W - 4);
      int y = 146;
      if (r.partials) { p.text("(" + num(r.partials) + " partial)", W / 2, y, 16, false, DIM, C, W - 4); y += 22; }
      if (in.plan > 0) { p.text("plan " + num(in.plan), W / 2, y, 16, false, DIM, C, W - 4); y += 22; }
      saidLine(p, in.answered, y);
      if (lcn::canChange(r, in.plan, in.named)) p.hintsLow("Front: done", in.plan > 0 ? "Side: change" : "Side: fix count");
      else p.hintsLow("Front: done");
      return;
    }
    case K_FELL:
      p.text("Stick moved", W / 2, 94, 22, true, WARN, C, W - 4);
      p.text("or fell", W / 2, 120, 22, true, WARN, C, W - 4);
      p.text("no numbers", W / 2, 146, 16, false, DIM, C, W - 4);
      saidLine(p, in.answered, 172);
      p.hintsLow("Front: done");
      return;
    case K_NOT_COUNTED:
      p.text("Not counted", W / 2, 94, 22, true, WARN, C, W - 4);
      p.text("too short, or no", W / 2, 122, 16, false, DIM, C, W - 4);
      p.text("memory for it", W / 2, 142, 16, false, DIM, C, W - 4);
      saidLine(p, in.answered, 172);
      p.hintsLow("Front: done");
      return;
  }
}

// ---------------------------------------------------------------- changing the number ("Reps you did")
// Front saves, Side -1, hold Front +1, hold Side goes back to the result keeping nothing (lift_count.h changeAct).
// plan > 0: "as planned" / "plan 7" under it (never the stick's own count); no plan: "as counted" / "counted 9"
inline void drawChange(Painter &p, int number, int plan, int ownCount) {
  p.text("Reps you did", W / 2, 46, 16, false, DIM, C, W - 4);
  p.box(W / 2 - 40, 58, 80, 62, 8, SEL);
  p.text(num(number), W / 2, 109, 56, true, WHITE, C, 78);
  std::string under = plan > 0 ? (number == plan ? std::string("as planned") : "plan " + num(plan))
                               : (number == ownCount ? std::string("as counted") : "counted " + num(ownCount));
  p.text(under, W / 2, 146, 16, false, DIM, C, W - 4);
  p.hints("Front: save, hold +1", "Side: -1", "Hold Side: cancel");   // (2026-12-13: lift_count.h changeAct)
}

// "9 reps?" (a set with no plan reps, when the stick has a reason to ask: unchanged but for the title and sizes)
inline void drawQuestion(Painter &p, const lf::LiftResult &r, uint8_t askBits, int plan) {
  p.text("How many?", W / 2, 46, 16, false, DIM, C, W - 4);
  p.text(num(r.reps), W / 2, 110, 56, true, TEXT, C, W - 4);
  std::string rt;
  if (r.runs[0] && r.runs[1]) {
    rt = num(r.runs[0]) + "+" + num(r.runs[1]);
    if (r.runs[2]) rt += "+" + num(r.runs[2]);
  }
  p.text(rt.size() ? "(" + rt + ")?" : std::string(r.reps == 1 ? "rep?" : "reps?"), W / 2, 138, 22, true, TEXT, C, W - 4);
  std::string why = (askBits & 4) ? "plan " + num(plan) : (askBits & 1) ? std::string("not learned yet")
                    : (askBits & 8) ? "or " + num(r.generalReps) + "?" : std::string("not sure");
  p.text(why, W / 2, 162, 16, false, DIM, C, W - 4);
  p.hints("Front: yes", "Side: change", "Hold Side: skip");
}

// ---------------------------------------------------------------- the moments around a set
inline void drawCounting(Painter &p, int seconds) {   // only for a set with no plan reps
  p.text("Counting...", W / 2, 96, 22, true, TEXT, C, W - 4);
  p.text(num(seconds) + " s recorded", W / 2, 124, 16, false, DIM, C, W - 4);
}

inline void drawRecording(Painter &p, uint32_t seconds, uint32_t maxSeconds, bool own) {
  p.text("Recording", W / 2, 54, 26, true, REC, C, W - 4);
  p.text(minSec(seconds), W / 2, 116, 56, true, TEXT, C, W - 4);
  std::string under = own ? "Stops by itself at " + minSec(maxSeconds) : std::string("A test from afar");
  p.text(under, W / 2, 150, fitRegular(p, under, W - 6), false, DIM, C, W - 4);
  p.hints(own ? "Front: stop" : "");
}

// ---------------------------------------------------------------- Ready with a plan (version C)
// No rows: Front starts the set shown (holding it asks for the plan, 2026-12-13b), Side goes to another exercise of the plan (plan.cpp planOther: the next one in
// order, round the end, done ones included; with a plan of one exercise that is the same one, so nothing changes on
// the screen and the Side hint is left out), Hold Side the menu.

// goes and for about 2 s after (the screen above, the rest strip included, stays as it is): "Refreshing plan", then
// "Plan refresh:" and what came, in the stick's words ("got 5 exercises", "no way to service")
struct AskNote {
  uint8_t state = 0;                 // 0 none (the usual hints), 1 asking, 2 answered
  std::string words;                 // what came (state 2)
};
const uint32_t ASK_NOTE_MS = 2000;   // how long the answer stays
const uint32_t ASK_GIVE_UP_MS = 20000;   // no answer by then (the server's 15 s and a little): "no answer"
inline std::vector<std::string> wrapWords(Painter &p, const std::string &s, int px, int maxW, bool bold = true);
// the hint lines: the ask's note when there is one, else a, b, c
inline void readyHints(Painter &p, const AskNote &ask, const char *a, const char *b = nullptr, const char *c = nullptr) {
  if (ask.state == 1) { p.hints("Refreshing plan..."); return; }
  if (ask.state == 2) {
    std::vector<std::string> l = wrapWords(p, ask.words, 14, W - 8, false);
    p.hints("Plan refresh:", l.size() > 0 ? l[0].c_str() : "", l.size() > 1 ? l[1].c_str() : nullptr);
    return;
  }
  p.hints(a, b, c);
}

struct PlanReadyIn {
  bool done = false;
  int setsDone = 0, setsTotal = 0;   // when done
  std::string name;                  // the exercise (up to 32 letters, never cut)
  std::string weight;                // "225", "187.5" ("" = the plan gives none)
  int reps = 0;                      // the plan's reps (0 = none given)
  int setNo = 0, sets = 0;
  bool extra = false;                // the exercise's sets are done: this would be an extra set
  std::string warn;                  // a warning that applies ("plan from Dec 3", "room 30 s"), else ""
  bool other = true;                 // Side goes to another exercise (false: the plan has only this one)
  int rest = -1;                     // seconds since the last set ended (-1: none shown)
  AskNote ask;                       // (2026-12-13b) the person's ask for the plan, if any
};

// The one warning Ready with a plan may carry (they are rare): room running out first, else the plan not read today.
// planFrom: "Dec 3" (the day the plan was read).
inline std::string planWarning(uint32_t roomSeconds, bool readToday, const std::string &planFrom) {
  if (roomSeconds < 60) return "room " + num((int)roomSeconds) + " s";
  if (!readToday) return "plan from " + planFrom;
  return "";
}
// the plan's weight as written on Ready: "225", "187.5" ("" for none: 0xFFFF)
inline std::string weightText(uint16_t tenths) {
  if (tenths == 0xFFFF) return "";
  char b[16];
  if (tenths % 10) snprintf(b, sizeof b, "%u.%u", (unsigned)(tenths / 10), (unsigned)(tenths % 10));
  else snprintf(b, sizeof b, "%u", (unsigned)(tenths / 10));
  return b;
}

// "225 lb" / "187.5 lb": the digits in the big digit font (it has no "." so the point is a 26 px bold one between them),
// then " lb" smaller and grey
inline std::vector<Seg> weightSegs(const std::string &w, int digits, int lbPx) {
  size_t k = w.find('.');
  std::string whole = w.substr(0, k), frac = k == std::string::npos ? "" : w.substr(k + 1);
  std::vector<Seg> r = {{whole, digits, true, TEXT}};
  if (frac.size()) r.push_back({".", 26, true, TEXT}), r.push_back({frac, digits, true, TEXT});
  r.push_back({" lb", lbPx, true, DIM});
  return r;
}

// the exercise's name, never cut: one line at the largest of `one` that fits, else two lines at the largest of `two`
// that fits; returns the last line's baseline
inline int drawName(Painter &p, const std::string &name, int y1, const std::vector<int> &one, const std::vector<int> &two) {
  int px = 0;
  std::vector<std::string> l;
  for (int s : one)
    if (p.w(name, s, true) <= W - 6) { px = s; l.push_back(name); break; }
  if (!px)
    for (int s : two) {
      px = s;
      l = wrapWords(p, name, s, W - 6);
      bool fits = l.size() <= 2;
      for (auto &x : l) fits = fits && p.w(x, s, true) <= W - 6;
      if (fits) break;
    }
  int y = y1;
  for (size_t k = 0; k < l.size() && k < 2; k++) {
    p.text(l[k], W / 2, y, px, true, TEXT, C, W - 4);
    if (k + 1 < l.size() && k + 1 < 2) y += px + 2;
  }
  return y;
}

// (2026-12-13b) "Front: go, hold: plan": Front starts the set shown, holding Front asks for the plan now (item 1);
// "Front: start, hold: plan" is 11 px too wide for the line, so "start" became "go"
const char *const HINT_GO = "Front: go, hold: plan";
const char *const HINT_ASK = "Front: refresh plan";
inline void planReadyHints(Painter &p, const PlanReadyIn &in) {
  const char *f = in.done ? HINT_ASK : HINT_GO;
  if (in.other) readyHints(p, in.ask, f, "Side: other exercise", "Hold Side: menu");
  else readyHints(p, in.ask, f, "Hold Side: menu");
}

// "Plan done" (2026-12-13b item 2): Front no longer starts a set with no exercise ("Start: no plan label" is gone).
// More is done with Side (another exercise of the plan: an extra set, which carries its name) or with a new plan from
// the coach, which Front asks for.
inline void drawPlanDone(Painter &p, const PlanReadyIn &in) {
  restStrip(p, in.rest);
  bool warn = !in.warn.empty();
  int y = warn ? 98 : 90;
  if (warn) p.text(in.warn, W / 2, 76, 14, false, WARN, C, W - 4);
  p.text("Plan done", W / 2, y, 22, true, OK, C, W - 4);
  std::string total = num(in.setsDone) + " of " + num(in.setsTotal) + " sets done";
  if (p.w(total, 16, false) > W - 4) total = num(in.setsDone) + " sets done";
  p.text(total, W / 2, y + 22, 16, false, TEXT, C, W - 4);
  int ly = y + 42;
  for (auto &l : wrapWords(p, in.other ? "More: Side for an extra set, or a new plan from the coach"
                                       : "More: a new plan from the coach",
                           14, W - 6, false)) {
    if (ly > BOTTOM) break;
    p.text(l, W / 2, ly, 14, false, DIM, C, W - 4);
    ly += 16;
  }
  planReadyHints(p, in);
}

inline void drawPlanReady(Painter &p, const PlanReadyIn &in) {
  if (in.done) { drawPlanDone(p, in); return; }
  restStrip(p, in.rest);
  bool warn = !in.warn.empty();
  // with a warning (rare): it goes first, right under the strip, and the rest sits lower and a size smaller
  if (warn) p.text(in.warn, W / 2, 76, 14, false, WARN, C, W - 4);
  int y1 = warn ? 98 : 84;
  int y = warn ? drawName(p, in.name, y1, {22, 20, 18}, {13}) : drawName(p, in.name, y1, {26, 22, 20, 18}, {16, 14, 13});
  bool two = y > y1;
  if (!in.weight.empty()) {
    int wy = warn ? y + (two ? 31 : 37) : y + (two ? 34 : 38);
    if (warn) drawRun(p, firstFit(p, {weightSegs(in.weight, 36, 18)}, W - 4), W / 2, wy, C);
    else drawRun(p, firstFit(p, {weightSegs(in.weight, 40, 20), weightSegs(in.weight, 36, 18)}, W - 4), W / 2, wy, C);
  }
  // "x 5" (36 px digits) and "set 2 of 3" in green on one line ("extra set" past the plan's sets)
  std::string set = in.extra ? "extra set" : "set " + num(in.setNo) + " of " + num(in.sets);
  std::string setShort = in.extra ? "extra" : "set " + num(in.setNo) + "/" + num(in.sets);
  int ly = warn ? 176 : two ? 174 : 168;
  if (in.reps > 0)
    drawRun(p, firstFit(p, {{{"x ", 20, true, DIM}, {num(in.reps), 36, true, TEXT}, {"   " + set, 18, true, OK}},
                            {{"x ", 18, true, DIM}, {num(in.reps), 36, true, TEXT}, {"  " + set, 16, true, OK}},
                            {{"x ", 16, true, DIM}, {num(in.reps), 36, true, TEXT}, {" " + set, 14, true, OK}},
                            {{"x ", 16, true, DIM}, {num(in.reps), 36, true, TEXT}, {"  " + setShort, 14, true, OK}}},
                        W - 4),
            W / 2, ly, C);
  else p.text(set, W / 2, ly - 4, 18, true, OK, C, W - 4);   // a plan row with no reps: the set alone
  planReadyHints(p, in);
}

// ---------------------------------------------------------------- which Ready (2026-12-13b)

// the current set"): the plan moves on only once the set's own result is worked out (lift.cpp liftLoop, planAfterSet),
// so in the second or two before that, Ready with a plan showed the set just done as the next one. Now Ready shows
// "working it out" until then (PENDING), and the plan's next set once it is known.
enum ReadyShows : uint8_t { RS_PENDING, RS_PLAN, RS_DONE, RS_NO_PLAN };
inline ReadyShows readyShows(bool pending, bool held, bool done) {
  if (pending) return RS_PENDING;
  if (!held) return RS_NO_PLAN;
  return done ? RS_DONE : RS_PLAN;
}
// Only Ready with the plan's next set starts one (item 2: no set without an exercise).
inline bool frontStarts(ReadyShows r) { return r == RS_PLAN; }

// The last set's result is still being worked out (a second or two): nothing of any set is shown as the next.
inline void drawPending(Painter &p, int rest, const AskNote &ask) {
  restStrip(p, rest);
  p.text("Last set", W / 2, 96, 16, false, DIM, C, W - 4);
  p.text("working it out", W / 2, 120, 18, true, TEXT, C, W - 4);
  p.text("the next set", W / 2, 146, 14, false, DIM, C, W - 4);
  p.text("in a moment", W / 2, 162, 14, false, DIM, C, W - 4);
  readyHints(p, ask, "Hold Side: menu");
}

// ---------------------------------------------------------------- Ready with no plan (2026-12-13b item 2)
// No rows and no Start: a set without an exercise is not recorded. The screen says there is no plan for today, that a
// coach writes it, when the stick last asked and what it got; Front asks again. (The Limit row went with the rows: a
// plan's rows carry their own limit; the setting is kept and still used for a plan row that gives none.)
struct NoPlanIn {
  int rest = -1;
  int askedAgo = -1;      // seconds since the stick last asked (-1: not yet)
  std::string words;      // what that ask got ("nothing planned", "no way to service"), or "no Wi-Fi now"
  bool bad = false;       // the words are a failure (warning colour)
  AskNote ask;
};
inline std::string agoWords(int s) {   // "Refreshed 45 s ago", "Refreshed 3 min ago", "Refreshed 2 h ago", "Not refreshed yet"
  if (s < 0) return "Not refreshed yet";
  if (s < 60) return "Refreshed " + num(s) + " s ago";
  if (s < 3600) return "Refreshed " + num(s / 60) + " min ago";
  return "Refreshed " + num(s / 3600) + " h ago";
}
inline void drawNoPlan(Painter &p, const NoPlanIn &in) {
  restStrip(p, in.rest);
  p.text("No plan", W / 2, 86, 22, true, TEXT, C, W - 4);
  p.text("for today", W / 2, 105, 16, false, TEXT, C, W - 4);
  p.text("A coach writes it.", W / 2, 124, fitRegular(p, "A coach writes it.", W - 6), false, DIM, C, W - 4);
  std::string ago = agoWords(in.askedAgo) + (in.words.empty() ? "" : ":");
  p.text(ago, W / 2, 145, fitRegular(p, ago, W - 6), false, TEXT, C, W - 4);
  if (!in.words.empty()) {   // one line at 16 down to 13 px, else two at 13
    int px = fitRegular(p, in.words, W - 6);
    std::vector<std::string> l = p.w(in.words, px, false) <= W - 6 ? std::vector<std::string>{in.words}
                                                                    : wrapWords(p, in.words, 13, W - 6, false);
    int y = l.size() > 1 ? 160 : 163;
    for (size_t k = 0; k < l.size() && k < 2; k++, y += 15)
      p.text(l[k], W / 2, y, l.size() > 1 ? 13 : px, false, in.bad ? WARN : TEXT, C, W - 4);
  }
  readyHints(p, in.ask, HINT_ASK, "Hold Side: menu");
}

// The rows (no Lift screen has rows since 2026-12-13b; the mockups of 2026-12-09, hosttest/mock_liftrest.cpp, draw them)
struct RowIn {
  std::string text;
  Ink c = TEXT;
  std::string right;   // small, on the right of the row
  Ink rightC = DIM;
};
inline int drawRows(Painter &p, const std::vector<RowIn> &rows, int chosen, int top, int h, int &first);

// whether the rows below the last shown are hidden (the app draws a small mark)
inline bool moreBelow(int first, int fit, int n) { return first + fit < n; }

// ---------------------------------------------------------------- "Calibrate first?" (2026-12-08, second round)

// you open the Lift app. It can be skipped." Asked only when the PERSON opens Lift from the menu, no calibration is kept
// and nothing is going on (no recording, saving, result, test or phone link: the app is on Ready). Once per opening:
// skipping, starting (whatever the Calibrate screens end in) or leaving answers it until Lift is opened again; a wake of
// the screen is not an opening. A calibration kept means it never comes (clear=1 brings it back at the next opening).
struct CalAsk {
  bool showing = false;
  // Lift opened; returns whether the question is the first screen
  bool opened(bool byPerson, bool calKept, bool idleOnReady) {
    showing = byPerson && !calKept && idleOnReady;
    return showing;
  }
  void skip() { showing = false; }    // Side, or leaving the app
  void start() { showing = false; }   // Front: the Calibrate screens; they end at Ready, done or not
};

inline void drawCalQuestion(Painter &p) {
  p.text("Calibrate?", W / 2, 44, 22, true, TEXT, C, W - 4);
  int y = 68;
  for (auto &l : wrapWords(p, "Six positions on a table. Wait for a beep each time. About a minute.", 16,
                           W - 8, false)) {
    p.text(l, W / 2, y, 16, false, DIM, C, W - 4);
    y += 19;
  }
  p.hints("Front: calibrate", "Side: skip", "Hold Side: menu");
}

// Keep the completed pose visible through the beep. Sensor sampling continues.
// A muted cue gets the same brief confirmation. A failed speaker cannot stall the UI.
struct CalFeedback {
  uint32_t acceptedAt = 0;
  bool active = false, audible = false;

  void accepted(uint32_t now, bool sound) {
    acceptedAt = now;
    active = true;
    audible = sound;
  }

  bool showing(uint32_t now, uint32_t heardAt) {
    if (!active) return false;
    uint32_t elapsed = now - acceptedAt;
    if (elapsed >= 350 && (!audible || (heardAt && now - heardAt >= 250) || elapsed >= 1600))
      active = false;
    return active;
  }
};

// Suggested poses only. The fit accepts any six sufficiently different orientations.

inline void drawCalPose(Painter &p, int taken, int status, int seconds, bool done = false) {
  static const char *const poses[] = {"Screen up", "On left side", "On right side", "On bottom end",
                                      "On top end", "Screen down"};
  int i = done && taken > 0 ? taken - 1 : (taken < 6 ? taken : 5);
  p.text(num(i + 1) + " of 6", W / 2, 63, 18, true, TEXT, C, W - 4);
  p.text(poses[i], W / 2, 90, 16, true, TEXT, C, W - 4);
  if (done) {
    p.text("Done", W / 2, 125, 22, true, OK, C, W - 4);
    p.hints("Hold Side: leave");
    return;
  }
  if (i == 3 || i == 4) {
    p.text("Lean it against", W / 2, 112, 14, false, DIM, C, W - 4);
    p.text("a book if needed", W / 2, 129, 14, false, DIM, C, W - 4);
  } else if (i == 5) {
    p.text("Pick it up after", W / 2, 112, 14, false, DIM, C, W - 4);
    p.text("the beep", W / 2, 129, 14, true, TEXT, C, W - 4);
  }
  std::string state = status == 2 ? "Change position" : status == 1 ? "Still for " + num(seconds) + " s" : "Hold still";
  p.text(state, W / 2, 174, 14, status == 2, status == 2 ? WARN : TEXT, C, W - 4);
  p.hints("Wait for beep", "Hold Side: leave");
}

// words broken into lines no wider than maxW (the exercise's name on Ready)
inline std::vector<std::string> wrapWords(Painter &p, const std::string &s, int px, int maxW, bool bold) {
  std::vector<std::string> out;
  std::string line, word;
  auto flushWord = [&]() {
    if (word.empty()) return;
    std::string t = line.empty() ? word : line + " " + word;
    if (line.empty() || p.w(t, px, bold) <= maxW) line = t;
    else { out.push_back(line); line = word; }
    word.clear();
  };
  for (char ch : s) {
    if (ch == ' ') flushWord();
    else word += ch;
  }
  flushWord();
  if (!line.empty()) out.push_back(line);
  return out;
}

// The rows, h px each, 16 px text, from `top` down to BOTTOM, scrolling to keep the chosen one in view. Returns how
// many fit.
inline int drawRows(Painter &p, const std::vector<RowIn> &rows, int chosen, int top, int h, int &first) {
  int fit = (BOTTOM - top) / h, n = (int)rows.size();
  if (fit < 1) fit = 1;
  int row = chosen < n ? chosen : 0;
  if (row < first) first = row;
  if (row >= first + fit) first = row - fit + 1;
  if (first > n - fit) first = n - fit > 0 ? n - fit : 0;
  for (int i = first; i < n && i < first + fit; i++) {
    int ry = top + (i - first) * h;
    bool on = i == row;
    const RowIn &rw = rows[i];
    if (on) p.box(2, ry + 1, W - 4, h - 2, 4, SEL);
    int rightW = rw.right.empty() ? 0 : p.w(rw.right, 14, false) + 6;
    p.text(rw.text, 6, ry + h / 2 + 6, 16, false, on ? WHITE : rw.c, L, W - 12 - rightW);
    if (!rw.right.empty()) p.text(rw.right, W - 7, ry + h / 2 + 6, 14, false, on ? SUB_ON : rw.rightC, R, rightW);
  }
  return fit;
}

}  // namespace lsc
