// tester_stubs.cpp: what the shared parts of the program (the main loop, Lift, the screen, resting) ask of the parts

// asks, the door alarm, infrared, Bluetooth and Phone link. Each answers as that part would when it is off: nothing
// ringing, recording, watching or waiting.
#include "config.h"
#include <driver/gpio.h>
#include "shared.h"
#include "ui.h"
#include "guard.h"
#include "bt.h"

// the alarm (alarm.cpp): never set, never ringing
bool alarmRinging() { return false; }
void alarmSnooze() {}
void alarmStopToday() {}
time_t alarmNext() { return 0; }
float alarmWakeLight() { return 0; }
int alarmRound() { return 0; }
time_t alarmSnoozedUntil() { return 0; }

// voice notes and asks (note.cpp): none
void notePrewarm(bool) {}
bool noteRecording() { return false; }
bool notesBusy(bool) { return false; }
int notesWaiting() { return 0; }
void notesRetrySoon() {}

// the door alarm (guard.cpp): off
GuardSettings G;
GuardPhase guardPhase() { return G_OFF; }
void guardButtonTouched() {}
void guardChipWatching(bool) {}
bool guardWokenByMotion() { return false; }
int guardUnsent() { return 0; }

// infrared (ir.cpp): never listening
bool irReceiving() { return false; }
void irPowerOff() {
  if (M5.getBoard() != m5::board_t::board_M5StickS3) return;
  // M5.begin() drives the active-high IR transmitter high during board detection.
  gpio_set_level(GPIO_NUM_46, 0);
  gpio_set_direction(GPIO_NUM_46, GPIO_MODE_OUTPUT);
  gpio_sleep_sel_dis(GPIO_NUM_46);   // Keep driving low in light sleep.
}

// Bluetooth and Phone link (bt.cpp, phonelink.cpp): off
bool btrOn() { return false; }
bool plOn() { return false; }
