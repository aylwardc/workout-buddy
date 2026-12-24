// guard.h: the door alarm service (guard.cpp) as the app, the page and the main loop see it.
#pragma once
#include <Arduino.h>
#include <vector>
#include "guard_math.h"

enum GuardMode : uint8_t { G_SIREN = 0, G_CHIME = 1, G_SILENT = 2, G_MODE_COUNT };
static const char *const G_MODE_NAMES[G_MODE_COUNT] = {"Siren", "Chime", "Silent"};
static const char *const G_MODE_KEYS[G_MODE_COUNT] = {"siren", "chime", "silent"};
// off; counting down (time to put it in place); taking "still"; watching; just moved (siren sounding, or
// waiting 10 s before watching again)
enum GuardPhase : uint8_t { G_OFF, G_COUNTDOWN, G_STILL, G_WATCHING, G_TRIGGERED };

struct GuardSettings {             // kept across a restart (whether it is armed is not)
  uint8_t mode = G_SILENT;
  uint8_t sens = gm::MEDIUM_S;
  bool delay30 = false;            // false: 10 s, true: 30 s
};
extern GuardSettings G;

struct GuardEvent {
  uint32_t n = 0;                  // the stick's own number for it (service keeps a resend once)
  int64_t epoch = 0;               // when (0 = the stick had no time)
  uint32_t atMs = 0;               // millis() when it happened (this run only), for the age sent
  float peak = 0;                  // the largest turning seen (deg/s)
  bool sent = false;
};

void guardBegin();
void guardLoop();                  // main loop
void guardNetWork();               // network task
void guardSaveSettings();
void guardArm();                   // starts the countdown
void guardDisarm();
void guardButtonTouched();         // a real button went down: ignore movement for a moment
void guardMeasure(uint32_t seconds);   // the still-noise measurement (POST /guard/measure)
void guardClearEvents();
int guardRestoreEvents(const String &body);   // POST /guard/restore: events from a backup put back
GuardPhase guardPhase();
int guardCountdownLeft();
time_t guardTriggerEpoch();
std::vector<GuardEvent> guardEventsCopy();
int guardUnsent();
String guardJson();
bool guardFakeEvent();             // test only: Silent mode, watching
void guardChipWatching(bool on);   // power.cpp: the motion chip watches while the stick sleeps (off: watch again)
bool guardWokenByMotion();
bool guardTestArm(uint8_t sens);   // TEST ONLY: Silent, his settings untouched, events kept off service
int guardForgetTestEvents();       // TEST ONLY: removes the test events from the stick         // power.cpp: the motion chip woke the stick: an event at once
