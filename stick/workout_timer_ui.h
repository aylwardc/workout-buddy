// Timer's two-button controls and 135 x 240 screens. No recording or wall clock.
#pragma once
#include "workout_timer.h"
#include "lift_screens.h"

namespace workout_timer {

enum RowId { STOPWATCH, INTERVALS, WORK_TIME, REST_TIME, ROUNDS, BEEPS, ROW_COUNT };
enum class Cue { None, Change, Finish };

struct Controls {
  Timer timer;
  RowId row = STOPWATCH;
  bool beeps = false, countUp = false;
  int work = 30, rest = 15, rounds = 3;

  bool stopwatch() const { return row == STOPWATCH; }
  bool setup() const { return timer.phase() == Phase::Idle; }

  void close() {
    timer.reset();
    row = STOPWATCH;
    beeps = false;  // opt in again next time, keep the interval lengths
  }

  // A tap moves forward, a hold moves back. Short intervals are 5 seconds apart.
  void adjust(int step) {
    if (row == ROUNDS) {
      rounds = (rounds - 1 + step + 20) % 20 + 1;
    } else if (row == WORK_TIME || row == REST_TIME) {
      static const int times[] = {0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60,
                                  75, 90, 105, 120, 150, 180, 240, 300, 360, 480, 600};
      const int first = row == WORK_TIME ? 1 : 0;
      const int end = sizeof(times) / sizeof(times[0]);
      int &seconds = row == WORK_TIME ? work : rest;
      int i = first;
      while (i < end && times[i] != seconds) ++i;
      i += step;
      seconds = times[i < first ? end - 1 : i >= end ? first : i];
    }
  }

  void side() {
    if (setup()) row = RowId((row + 1) % ROW_COUNT);
    else if (timer.done()) timer.reset();
    else if (!stopwatch()) countUp = !countUp;
  }

  bool sideHold() {
    if (setup()) return false;  // the usual way back to the menu
    timer.reset();
    return true;
  }

  void frontHold() {
    if (setup()) adjust(-1);
  }

  void drawSetup(lsc::Painter &p) const {
    using namespace lsc;
    p.text("Timer", 4, 36, 18, true, TEXT, L, W - 8);
    const char *names[] = {"Stopwatch", "Intervals", "Work", "Rest", "Rounds", "Beeps"};
    const std::string values[] = {"Up", countUp ? "Up" : "Down", minSec(work),
                                  rest ? minSec(rest) : "Off", num(rounds), beeps ? "On" : "Off"};
    for (int i = 0; i < ROW_COUNT; ++i) {
      int y = 42 + 22 * i;
      if (i == row) p.box(2, y, W - 4, 22, 4, SEL);
      bool start = i <= INTERVALS;
      p.text(names[i], 6, y + 16, 15, start, i == row ? lsc::WHITE : TEXT, L, 81);
      p.text(values[i], W - 6, y + 16, 15, false, i == row ? lsc::WHITE : DIM, R, 40);
    }
    if (row <= INTERVALS) p.hints("Front: start", "Side: next", "Hold Side: menu");
    else if (row == BEEPS) p.hints("Front: toggle", "Side: next", "Hold Side: menu");
    else p.hints("Front: more", "Hold Front: less", "Side: next");
  }

  static void digits(lsc::Painter &p, uint32_t seconds, lsc::Ink color) {
    using namespace lsc;
    std::string time = minSec(seconds);
    int size = 22;
    for (int px : {56, 40, 36, 26}) {
      if (p.w(time, px, true) <= W - 4) { size = px; break; }
    }
    p.text(time, W / 2, 114, size, true, color, C, W - 4);
  }

  bool cueSoon() const {
    return beeps && !stopwatch() && timer.running() && timer.displaySeconds() <= 2;
  }

  Cue tick(uint32_t now) {
    Phase before = timer.phase();
    int round = timer.round();
    timer.tick(now);
    if (!beeps || (timer.phase() == before && timer.round() == round)) return Cue::None;
    return timer.done() ? Cue::Finish : Cue::Change;
  }

  Cue front(uint32_t now) {
    if (timer.running()) {
      Cue cue = tick(now);  // presses arrive before the loop tick, even on a boundary
      timer.pause(now);
      return cue;
    }
    if (timer.paused()) timer.resume(now);
    else if (row <= INTERVALS) timer.start(now, stopwatch() ? 0 : work, rest, rounds);
    else if (row == BEEPS) beeps = !beeps;
    else adjust(1);
    return Cue::None;
  }

  void draw(lsc::Painter &p) const {
    using namespace lsc;
    if (setup()) return drawSetup(p);
    const bool done = timer.done(), paused = timer.paused();
    const bool resting = timer.phase() == Phase::Rest;
    const Ink ink = paused ? DIM : resting ? WARN : OK;
    const char *phase = stopwatch() ? "Stopwatch" : resting ? "REST" : "WORK";
    p.text(done ? "DONE" : paused ? "PAUSED" : phase, W / 2, 53, stopwatch() ? 22 : 26, true, ink, C, W - 4);
    digits(p, done ? timer.elapsedMs() / 1000 : timer.displaySeconds(!countUp), paused ? TEXT : ink);
    if (stopwatch()) {
      p.text("Elapsed", W / 2, 155, 18, true, DIM, C, W - 4);
      p.hintsLow(paused ? "Front: resume" : "Front: pause", "Hold Side: reset");
      return;
    }

    int duration = resting ? rest : work;
    int elapsed = timer.displaySeconds(false) * 1000 + timer.elapsedMs() % 1000;
    int width = (W - 12) * elapsed / (duration * 1000);
    p.box(6, 127, W - 12, 6, 2, LINE);
    if (width) p.box(6, 127, width, 6, width >= 4 ? 2 : 0, ink);
    std::string label = done ? "Total time"
                             : (paused ? std::string(phase) + " " : "Round ") + num(timer.round()) + "/" + num(rounds);
    p.text(label, W / 2, 161, 18, true, TEXT, C, W - 4);
    if (done) p.hintsLow("Front: again", "Side: setup");
    else p.hints(paused ? "Front: resume" : "Front: pause",
                 countUp ? "Side: count down" : "Side: count up", "Hold Side: reset");
  }
};

}  // namespace workout_timer
