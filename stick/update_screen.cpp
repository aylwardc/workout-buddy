// update_screen.cpp: the start screen and the screens of an update, in both programs (2026-12-13,

//
// The network task tells what an update is doing; the main loop draws it in place of the app, keeps the screen lit, and
// gives it every press: a press stops only an update the stick started pulling by itself while nobody was using it
// (before this build the person picking the stick up and leaving the clock stopped such a pull: a press is that now);
// an update sent from service by ./ota.sh, or one asked for in Settings > Check for update, has no way to stop it,
// as before, so the buttons do nothing until it is over. A failed or refused update says why for 6 s (or until a
// press), then the screen is what it was. After the restart into the new program its first screen says "Updated to
// <version>" once (update_note.h: a note kept in the settings store across the restart).
#include "config.h"
#include <Preferences.h>
#include <esp_ota_ops.h>
#include "ui.h"
#include "screen.h"
#include "sys_screens.h"
#include "update_note.h"
#include "stick_painter.h"
#include "update_screen.h"
#include "tester.h"

enum Phase : uint8_t { P_NONE, P_GETTING, P_RESTARTING, P_FAILED, P_UPDATED };
static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
static volatile uint8_t phase = P_NONE;
static volatile uint32_t got_ = 0, size_ = 0, until_ = 0;
static volatile bool canStop_ = false, stopAsked_ = false;
static char code_[24];
static uint32_t startDrawnMs = 0, firstFrameMs = 0;
static bool noteToClear = false;   // "Updated to" is up: the note is cleared once it has been drawn

static const uint32_t FAILED_MS = 6000, UPDATED_MS = 12000;

String programVersion() {
  return WB_VERSION;
}

// the note in the settings store (one name of its own in each program: config.h NVS_UPDNOTE)
struct NvsNote : upn::Store {
  std::string get() override {
    Preferences p;
    if (!p.begin(NVS_UPDNOTE, true)) return "";   // read-only: false when nothing was ever kept
    String s = p.getString("slot", "");
    p.end();
    return s.c_str();
  }
  void put(const std::string &slot) override {
    Preferences p;
    if (!p.begin(NVS_UPDNOTE, false)) return;
    p.putString("slot", slot.c_str());
    p.end();
  }
  void clear() override {
    Preferences p;
    if (!p.begin(NVS_UPDNOTE, false)) return;
    p.remove("slot");
    p.end();
  }
};

// ------------------------------------------------------------------ the start
void updStartScreen() {
  // the rotation and brightness kept (read only here; storageBegin reads every setting again)
  Preferences p;
  if (p.begin(NVS_SETTINGS, true)) {
    if (p.getUChar("v", 0) == 1) {
      S.rotation = p.getUChar("rot", S.rotation) == 2 ? 2 : 0;
      uint8_t b = p.getUChar("bright", S.brightness);
      if (b >= 1 && b <= 5) S.brightness = b;
    }
    p.end();
  }
  screenBegin();   // the screen's picture (screenBegin makes it once; setup calls it again after the settings)
  gCanvas.fillScreen(col::BG);
  StickPainter sp;
  ssc::drawStart(sp, programVersion().c_str());
  screenPush();
  startDrawnMs = millis();
  if (!startDrawnMs) startDrawnMs = 1;
}

void updFirstFrame() {
  if (!firstFrameMs && startDrawnMs) {
    firstFrameMs = millis();
    if (!firstFrameMs) firstFrameMs = 1;
  }
}

void updAfterStart() {
  NvsNote n;
  const esp_partition_t *run = esp_ota_get_running_partition();
  if (run && upn::atStart(n, run->label)) {
    portENTER_CRITICAL(&mux);
    phase = P_UPDATED;
    until_ = millis() + UPDATED_MS;
    portEXIT_CRITICAL(&mux);
    noteToClear = true;
  }
}

// ------------------------------------------------------------------ the network task
void updGetting(uint32_t size, bool canStop) {
  portENTER_CRITICAL(&mux);
  phase = P_GETTING;
  got_ = 0;
  size_ = size;
  canStop_ = canStop;
  stopAsked_ = false;
  portEXIT_CRITICAL(&mux);
}
void updProgress(uint32_t got) { got_ = got; }
bool updStopAsked() { return stopAsked_; }

void updRestarting(const char *slot) {
  NvsNote n;
  upn::arm(n, slot ? slot : "");
  portENTER_CRITICAL(&mux);
  phase = P_RESTARTING;
  got_ = size_;
  portEXIT_CRITICAL(&mux);
  delay(1200);   // the main loop draws "Restarting" (it draws every 40 ms); then the caller restarts
}

void updFailed(const char *code) {
  portENTER_CRITICAL(&mux);
  strncpy(code_, code ? code : "", sizeof code_ - 1);
  code_[sizeof code_ - 1] = 0;
  phase = P_FAILED;
  until_ = millis() + FAILED_MS;
  portEXIT_CRITICAL(&mux);
}

// ------------------------------------------------------------------ the main loop
bool updScreenUp() {
  uint8_t ph = phase;
  if ((ph == P_FAILED || ph == P_UPDATED) && (int32_t)(millis() - until_) >= 0) {
    portENTER_CRITICAL(&mux);
    if (phase == ph) phase = P_NONE;
    portEXIT_CRITICAL(&mux);
    return false;
  }
  return ph != P_NONE;
}

void updPressed() {
  portENTER_CRITICAL(&mux);
  if (phase == P_GETTING && canStop_) stopAsked_ = true;   // the network task stops before the next piece
  else if (phase == P_FAILED || phase == P_UPDATED) phase = P_NONE;
  portEXIT_CRITICAL(&mux);
}

void updDraw() {
  portENTER_CRITICAL(&mux);
  uint8_t ph = phase;
  uint32_t g = got_, z = size_;
  bool stop = canStop_ && !stopAsked_;
  char code[sizeof code_];
  memcpy(code, code_, sizeof code);
  portEXIT_CRITICAL(&mux);
  gCanvas.fillScreen(col::BG);
  drawStatus();
  StickPainter sp;
  if (ph == P_GETTING) ssc::drawUpdating(sp, g, z, stop);
  else if (ph == P_RESTARTING) ssc::drawRestarting(sp);
  else if (ph == P_FAILED) {
    ssc::FailWords w = ssc::failWords(code);
    ssc::drawUpdateFailed(sp, w.head, w.why);
  } else if (ph == P_UPDATED) {
    ssc::drawUpdated(sp, programVersion().c_str());
    if (noteToClear) {   // drawn: never again for this update
      noteToClear = false;
      NvsNote n;
      upn::shown(n);
    }
  }
}

// POST /preview: the screens with made-up numbers (nothing is downloaded or kept). Drawn every frame while it lasts.
bool updPreview(const String &what) {
  StickPainter sp;
  const uint32_t SIZE = 2732144;   
  gCanvas.fillScreen(col::BG);
  if (what == "start") { ssc::drawStart(sp, programVersion().c_str()); return true; }
  drawStatus();
  if (what == "update0") ssc::drawUpdating(sp, 0, SIZE, false);
  else if (what == "update60") ssc::drawUpdating(sp, SIZE * 6 / 10 + 1, SIZE, false);
  else if (what == "update60stop") ssc::drawUpdating(sp, SIZE * 6 / 10 + 1, SIZE, true);
  else if (what == "restarting") ssc::drawRestarting(sp);
  else if (what == "updatefailed") {
    ssc::FailWords w = ssc::failWords("cut off");
    ssc::drawUpdateFailed(sp, w.head, w.why);
  } else if (what == "updated") ssc::drawUpdated(sp, programVersion().c_str());
  else return false;
  return true;
}

String updStateJson() {
  static const char *const NAMES[] = {"none", "getting", "restarting", "failed", "updated"};
  uint8_t ph = phase;
  String s = String("{\"phase\":\"") + NAMES[ph < 5 ? ph : 0] + "\",\"got\":" + String(got_) + ",\"size\":" + String(size_) +
             ",\"start_screen_at_ms\":" + String(startDrawnMs) + ",\"start_screen_up_ms\":" +
             (firstFrameMs && startDrawnMs ? String(firstFrameMs - startDrawnMs) : String("null")) + "}";
  return s;
}
