// stick: one program with apps for the M5StickS3 (design: SPEC.md in this folder).
//
// This file starts everything and runs the main loop: the two buttons (and presses from afar), the
// screen's brightness, which picture is on screen (an app, the ringing alarm, a message), and pushing it.
// Each app is its own app_*.cpp file; each service its own file (audio, alarm, note, ir, remotes,
// storage, net, web). See README.md.
#include "ui.h"
#include "screen.h"
#include "screen_idle.h"
#include "guard.h"
#include "power.h"
#include "bt.h"
#include "lift.h"
#include "update_screen.h"
#include "tester.h"

SemaphoreHandle_t gLock;
Settings S;
volatile bool gTimeKnown = false;
PowerState gPower;
#include "build_time.h"   // written by build.sh at each build
const char *BUILD = BUILD_TIME;

// ------------------------------------------------------------------ buttons
// Each button, real or pressed from afar, goes through the same steps: down, held 0.7 s, let go.
struct Btn {
  bool down = false;
  uint32_t since = 0;        // when it went down
  bool held = false;         // the 0.7 s hold has been reported
  bool swallow = false;      // this press only lit a dark screen
  uint32_t nextRepeat = 0;
  uint32_t virtUntil = 0;    // pressed from afar until this time
  bool ringDone = false;     // ringing: the 1.5 s stop already done
  bool dead = false;         // went down while an update screen was up: it went to that screen, nothing else until let go
};
static Btn bFront, bSide;
// a press from afar waiting for the main loop: which button and what kind (shared.h), -1 = none
static volatile int afarKind = -1;
static volatile bool afarFront = true;

void pressFromAfar(bool front, int kind) {
  Lock l;
  afarFront = front;
  afarKind = kind;
}

static bool physical(bool front) {
  bool a = M5.BtnA.isPressed(), b = M5.BtnB.isPressed();
  if (S.swapButtons) { bool t = a; a = b; b = t; }
  return front ? a : b;   // UNTESTED: BtnA assumed to be the big front button
}

static void onPress(bool front) {
  App *app = appCurrent();
  if (front) app->front(); else app->side();
}

static void onHold(bool front) {
  App *app = appCurrent();
  if (front) app->frontHold();
  else if (!app->sideHold()) appBack();
}

uint32_t frontDownMs() { return bFront.down ? millis() - bFront.since : 0; }

static void handleButton(Btn &b, bool front) {
  uint32_t now = millis();
  bool real = physical(front);
  if (real) guardButtonTouched();   // the press itself moves the stick: not a door opening
  bool pressed = real || (int32_t)(b.virtUntil - now) > 0;
  bool ringing = alarmRinging();
  if (pressed && !b.down) {   // went down
    b.down = true;
    b.since = now;
    b.held = false;
    b.ringDone = false;
    // an update screen is up (update_screen.cpp): the press is its own (stop an update that may be stopped, close a
    // "failed" or "Updated to" screen); the app under it gets nothing, neither this press nor its hold
    b.dead = !ringing && updScreenUp();
    if (b.dead) { screenPressed(); updPressed(); return; }
    // the first press on a dark screen only lights it, except where an app acts in the dark (the
    // Bluetooth app's media remote and slide clicker: used while watching or presenting in a dark room)
    bool actDark = screenIsDark() && !ringing && appCurrent()->actsInDark(front);
    b.swallow = screenIsDark() && !ringing && !actDark;
    if (!actDark) screenPressed();   // acting in the dark: the screen stays dark (the app shows a dim glance)
    if (front && !ringing && !messageShowing() && appCurrent()->talks()) notePrewarm(true);
    return;
  }
  if (!pressed && b.down) {   // let go
    b.down = false;
    if (b.dead) { b.dead = false; return; }
    if (front) notePrewarm(false);   // let go before the hold: the early microphone goes off again
    if (ringing) { if (!b.ringDone) alarmSnooze(); return; }
    if (b.ringDone) return;
    if (messageShowing() && !b.swallow) { messageClear(); return; }
    if (b.held) { if (!b.swallow && front) appCurrent()->frontRelease(); return; }
    if (!b.swallow) onPress(front);
    return;
  }
  if (!b.down) return;
  if (b.dead) return;
  uint32_t heldMs = now - b.since;
  if (ringing) {   // ringing: holding either button 1.5 s stops it for today
    if (!b.ringDone && heldMs >= RING_STOP_MS) { b.ringDone = true; alarmStopToday(); }
    return;
  }
  if (!b.held && heldMs >= HOLD_MS) {
    b.held = true;
    b.nextRepeat = now + SIDE_RUN_MS;
    if (messageShowing()) { messageClear(); b.swallow = true; return; }
    // on a dark screen only the clock's Front hold (a voice note) acts at once
    if (b.swallow && !(front && appCurrent() == appClock())) return;
    b.swallow = false;
    onHold(front);
    return;
  }
  if (b.held && !b.swallow && !front && (int32_t)(now - b.nextRepeat) >= 0) {
    b.nextRepeat = now + SIDE_RUN_MS;
    appCurrent()->sideRepeat();
  }
}

// ------------------------------------------------------------------ battery
// What the power chip (M5PM1) says, read every 3 seconds (found on the real stick, 2026-11-30):
//  - "charging" is the charger's own status line (M5Unified's isCharging(): the charger chip pulls a pin of
//    the power chip low while it is putting current into the battery). It goes false when the battery is
//    full, or nearly, even though USB is plugged in, so it is NOT the way to tell "plugged in".
//  - "plugged" is USB power arriving at the power chip (its power-source register says VIN); the USB
//    voltage is kept beside it for checking.
//  - the percent is worked out from the battery's voltage, which reads high while charging.
static void readPower() {
  static uint32_t last = 0;
  if (last && millis() - last < 3000) return;
  last = millis();
  int pct = M5.Power.getBatteryLevel();
  bool chg = M5.Power.isCharging();
  int vbus = M5.Power.getVBUSVoltage();
  int vbat = M5.Power.getBatteryVoltage();
  m5::M5PM1_Class::pwr_src_t src = m5::M5PM1_Class::none;
  bool srcOk = M5.Power.M5pm1.getPowerSource(&src);
  bool plugged = srcOk ? (src & (m5::M5PM1_Class::vin | m5::M5PM1_Class::vinout)) != 0 : (vbus > 4000);
  // The charger's status line flickers on and off every few seconds when the battery is nearly full (seen
  // on the real stick: 92 to 98%, true and false by turns), so "charging" means: plugged in and the charger
  // said so in the last 30 seconds. The percent jumps a few points with each flicker (it comes from the
  // voltage), so it is smoothed (about half a minute to follow a change).
  static uint32_t lastChg = 0;
  static float smooth = -1;
  if (chg) { lastChg = millis(); if (!lastChg) lastChg = 1; }
  if (pct >= 0 && pct <= 100) smooth = smooth < 0 ? pct : smooth + (pct - smooth) * 0.15f;
  Lock l;
  gPower.percent = smooth < 0 ? -1 : (int)(smooth + 0.5f);
  gPower.charging = plugged && lastChg && millis() - lastChg < 30000;
  gPower.chargePin = chg;
  gPower.plugged = plugged;
  gPower.vbusMv = vbus;
  gPower.vbatMv = vbat;
  gPower.source = srcOk ? (int)src : -1;
}

// ------------------------------------------------------------------ a look at a screen without its sound
// POST /preview shows the ringing screen or a voice note screen for a few seconds with no sound and no
// microphone, so the screens can be checked from service at night.
static bool drawPreview() {
  if (!gPreview.length()) return false;
  if ((int32_t)(millis() - gPreviewUntil) >= 0) { gPreview = ""; return false; }
  if (updPreview(gPreview)) return true;   // the start and update screens (update_screen.cpp)
  return testerPreview(gPreview);   // the testers' screens with made-up words (tester.h; the test flavour's page)
}

// ------------------------------------------------------------------ start
void setup() {
  Serial.begin(115200);
  gLock = xSemaphoreCreateRecursiveMutex();
  auto cfg = M5.config();
  // The testers' program: Lift, Timer and Settings. No asks or notes.
  cfg.internal_spk = true;
  cfg.output_power = false;   // Workout Buddy doesn't use external 5 V.
  M5.begin(cfg);
  irPowerOff();
  updStartScreen();    // "Workout Buddy", the version, "Starting" until the first app is drawn (update_screen.cpp)
  storageBegin();      // its own folder and settings (tester_fs.cpp, config.h)
  screenBegin();
  applyTimeZone();
  audioBegin();        // Lift cues and optional Timer beeps (audio.cpp)
  liftBegin();
  appGo(appClock());
  testerBegin();       // the pairing kept, and whether this program was pulled from the service and is on trial
  netBegin();
  testerFirstScreen(); // no Wi-Fi kept: the setup network; not paired: Pair; else the clock
  updAfterStart();     // just updated: "Updated to <version>" once on the first screen
}

// ------------------------------------------------------------------ the main loop
void loop() {
  {
    Lock l;   // every call into M5Unified's chips happens while holding the lock (see shared.h)
    M5.update();
    readPower();
    timeLoop();
    audioLoop();
    liftLoop();
    int k = afarKind;
    if (k >= 0) {
      afarKind = -1;
      Btn &b = afarFront ? bFront : bSide;
      uint32_t ms = k == 0 ? 80 : k == 1 ? HOLD_MS + 300 : k == 2 ? 30000 : 0;   // a "down" lets go by itself after 30 s
      b.virtUntil = millis() + ms;
      if (!b.virtUntil) b.virtUntil = 1;
    }
    handleButton(bFront, true);
    handleButton(bSide, false);
    doorMainLoop();
    App *app = appCurrent();
    app->tick();
    // back to the clock once the screen has been dark 15 minutes without a break (screen_idle.h; until 2026-12-06 it was
    // a minute without a press): not while recording, learning, ringing (keepOnScreen). A wake before that shows the
    // same app and screen as when it went dark.
    if (sidle::backToClock(app == appClock(), app->keepOnScreen(), alarmRinging(), screenBackToClockDue())) appGo(appClock());
    app = appCurrent();

    bool ringing = alarmRinging();
    float wake = alarmWakeLight();
    bool upd = updScreenUp();   // an update screen: lit and kept lit (update_screen.cpp)
    bool busy = app->busy() || ringing || messageShowing() || upd;
    screenBacklight(app == appClock(), busy, wake);

    static uint32_t lastDraw = 0;
    if (millis() - lastDraw >= 40) {   // about 25 pictures a second at most
      lastDraw = millis();
      if (ringing) drawRing(alarmRound());
      else if (upd) updDraw();
      else if (drawPreview()) {}
      else if (messageShowing()) drawMessage();
      else app->draw();
      if (!ringing && !upd) drawFlash();
      screenPush();
      updFirstFrame();   // the start screen is replaced now (timed: GET /state "update_screen")
    }
  }
  powerLoop();   // the battery log; rests (sleeps) when it may (power.cpp). Not holding the lock.
  delay(5);
}
