// Timer stays local. The stick's normal idle rules apply in setup and on pause.
#include "stick_painter.h"
#include "workout_timer_ui.h"

namespace {
struct TimerApp : App {
  TimerApp() : App("Timer") {}
  workout_timer::Controls controls;

  void close() override { controls.close(); }

  bool busy() override { return controls.timer.running(); }
  bool keepOnScreen() override { return busy() || controls.timer.paused(); }
  void draw() override {
    gCanvas.fillScreen(col::BG);
    drawStatus();
    StickPainter p;
    controls.draw(p);
  }

  void handle(workout_timer::Cue cue) {
    if (controls.timer.done()) screenSetIdle(0);  // leave time to read the result
    if (cue == workout_timer::Cue::None || toneActive() || alarmRinging()) return;
    if (cue == workout_timer::Cue::Finish) cuePlay(sg::CUE_DOUBLE, sg::CUE_DOUBLE_MS, 4);
    else cuePlay(sg::CUE_POSE, sg::CUE_POSE_MS, 4);
  }

  void tick() override {
    if (busy()) handle(controls.tick(millis()));
  }
  void front() override { handle(controls.front(millis())); }
  void frontHold() override { controls.frontHold(); }
  void side() override { controls.side(); }
  bool sideHold() override { return controls.sideHold(); }
};

TimerApp &instance() { static TimerApp app; return app; }
}  // namespace

App *timerApp() { return &instance(); }
bool timerCueSoon() { return instance().controls.cueSoon(); }
