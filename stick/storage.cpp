// storage.cpp: the settings (kept in the ESP32's own settings store, NVS) and the file area (LittleFS,
// the "spiffs" slot of partitions.csv: about 2.9 MB) that holds remotes and voice notes waiting to be sent.
#include "fsx.h"   // the file area (LittleFS; in the testers' program only its own folder)
#include <Preferences.h>
#include "shared.h"

static Preferences prefs;
static bool fsOk = false;

void storageBegin() {
  // A file area that won't mount (first start, or damaged) is formatted: remotes and waiting notes would
  // be lost then, but the stick still starts.
  // The testers' program: its own folder only (tester_fs.cpp), its own settings, and no time zone until the phone's
  // setup page gives one or the person picks one in Settings ("" = not known yet: the clock runs in UTC meanwhile).
  fsOk = FSX.begin();
  S.tz[0] = 0;
  prefs.begin(NVS_SETTINGS, false);
  if (prefs.getUChar("v", 0) == 1) {
    S.sound = prefs.getUChar("sound", S.sound) % sg::SOUND_COUNT;
    S.volume = prefs.getUChar("vol", S.volume);
    if (S.volume < 1 || S.volume > 10) S.volume = 5;
    S.timerIdx = prefs.getUChar("timer", S.timerIdx) % TIMER_COUNT;
    S.alarm.on = prefs.getBool("aon", S.alarm.on);
    S.alarm.hour = prefs.getUChar("ah", S.alarm.hour) % 24;
    S.alarm.minute = prefs.getUChar("am", S.alarm.minute) % 60;
    S.alarm.repeat = (am::Repeat)(prefs.getUChar("arep", S.alarm.repeat) % 3);
    S.tone = prefs.getUChar("tone", S.tone) % sg::TONE_COUNT;
    S.wakeLight = prefs.getBool("wake", S.wakeLight);
    S.brightness = prefs.getUChar("bright", S.brightness);
    if (S.brightness < 1 || S.brightness > 5) S.brightness = 3;
    S.clockLit = prefs.getUChar("clit", S.clockLit) ? 1 : 0;
    prefs.getString("tz", S.tz, sizeof S.tz);
    S.swapButtons = prefs.getBool("swap", S.swapButtons);
    S.rotation = prefs.getUChar("rot", S.rotation) == 2 ? 2 : 0;
    S.speakerGain = prefs.getUChar("spkgain", S.speakerGain);
    if (S.speakerGain < 1 || S.speakerGain > 16) S.speakerGain = 4;
  }
}

void saveSettings() {
  prefs.putUChar("v", 1);
  prefs.putUChar("sound", S.sound);
  prefs.putUChar("vol", S.volume);
  prefs.putUChar("timer", S.timerIdx);
  prefs.putBool("aon", S.alarm.on);
  prefs.putUChar("ah", S.alarm.hour);
  prefs.putUChar("am", S.alarm.minute);
  prefs.putUChar("arep", S.alarm.repeat);
  prefs.putUChar("tone", S.tone);
  prefs.putBool("wake", S.wakeLight);
  prefs.putUChar("bright", S.brightness);
  prefs.putUChar("clit", S.clockLit);
  prefs.putString("tz", S.tz);
  prefs.putBool("swap", S.swapButtons);
  prefs.putUChar("rot", S.rotation);
  prefs.putUChar("spkgain", S.speakerGain);
}

size_t storageFree() {
  if (!fsOk) return 0;
  size_t total = FSX.totalBytes(), used = FSX.usedBytes();
  return used < total ? total - used : 0;
}
