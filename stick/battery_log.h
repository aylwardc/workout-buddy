// battery_log.h: the battery log's records and the arithmetic on them (plain C++, no Arduino), used by the
// stick (power.cpp) and by the tests on service (hosttest/test_battery.cpp).
//
// A record is written each minute while awake, at each wake from a sleep, and when the state changes. Its
// `state` is what the stick was doing during the time since the record before it (so the record written on
// waking says "resting" for the sleep that just ended). From records on battery the hours a full battery
// lasts in each state are worked out.
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <vector>

namespace bl {

enum State : uint8_t {
  AWAKE = 0,         // awake, Wi-Fi on (the screen lit or dark)
  REST = 1,          // resting: Wi-Fi off, the chip asleep, waking every 15 minutes
  GUARD_SLEEP = 2,   // door alarm armed, asleep, the motion chip watching
  BLUETOOTH = 3,     // the Bluetooth app (Wi-Fi off)
  WAKE = 4,          // a timed wake from resting (Wi-Fi on for about 20 seconds)
  START = 5,         // the program started (the time before it is unknown)
  STATE_COUNT
};
static const char *const STATE_KEYS[STATE_COUNT] = {"awake", "rest", "door_sleep", "bluetooth", "wake", "start"};
static const char *const STATE_NAMES[STATE_COUNT] = {"Awake", "Resting", "Door alarm asleep", "Bluetooth", "Timed wake", "Start"};

enum Flags : uint8_t { PLUGGED = 1, CHARGING = 2, TIME_KNOWN = 4, DRIFT = 8, SCREEN_LIT = 16 };

#pragma pack(push, 1)
struct Rec {
  uint32_t epoch;    // seconds since 1970 (UTC); 0 = the stick had no time
  uint32_t up_s;     // seconds since the program started (counts through sleep)
  uint16_t mv;       // battery voltage
  uint8_t pct;       // percent (from the voltage; 255 = unknown)
  uint8_t state;     // State: what the stick did since the record before
  uint8_t flags;     // Flags
  uint8_t pad;
  int16_t drift_ds;  // with DRIFT: the clock's error found at this wake, in tenths of a second (+ = ahead)
};
#pragma pack(pop)
static_assert(sizeof(Rec) == 16, "a record is 16 bytes");

const size_t KEEP = 6000;   // records kept (about 4 days at one a minute; more when it sleeps)
const size_t TRIM_TO = 4500;

// One line of /battery.csv (no newline). `local` = the local time as text ("" when unknown).
inline int csvLine(const Rec &r, const char *local, char *out, size_t n) {
  char drift[16] = "";
  if (r.flags & DRIFT) snprintf(drift, sizeof drift, "%.1f", r.drift_ds / 10.0);
  char pct[8] = "";
  if (r.pct <= 100) snprintf(pct, sizeof pct, "%u", r.pct);
  return snprintf(out, n, "%lu,%s,%lu,%s,%u,%s,%d,%d,%s", (unsigned long)r.epoch, local, (unsigned long)r.up_s,
                  r.state < STATE_COUNT ? STATE_KEYS[r.state] : "?", r.mv, pct, (r.flags & PLUGGED) ? 1 : 0,
                  (r.flags & CHARGING) ? 1 : 0, drift);
}
inline const char *csvHeader() { return "epoch,local,uptime_s,state,battery_mv,percent,plugged,charging,clock_drift_s"; }

// Seconds between two records, or -1 when it can't be told (the program restarted with no time known).
inline long gap(const Rec &a, const Rec &b) {
  if (b.up_s >= a.up_s && b.state != START) return (long)(b.up_s - a.up_s);
  if ((a.flags & TIME_KNOWN) && (b.flags & TIME_KNOWN) && b.epoch >= a.epoch) return (long)(b.epoch - a.epoch);
  return -1;
}

// What the log says about one state, on battery only.
struct Estimate {
  double hours = 0;     // time on battery in this state, in stretches long enough to count
  double drop = 0;      // percent used in those stretches
  int stretches = 0;
  // percent an hour (0 when not enough is known)
  double perHour() const { return hours >= MIN_HOURS && drop > 0 ? drop / hours : 0; }
  // hours from full to empty at that rate (0 when not known)
  double fullHours() const { double r = perHour(); return r > 0 ? 100.0 / r : 0; }
  static constexpr double MIN_HOURS = 0.5;   // less than half an hour in a state tells nothing yet
};

// Works out each state's use from the records (oldest first). A stretch is a run of records on battery
// with no gap longer than `maxGapS` and no restart; within it each record's time goes to that record's
// state. The percent used in a state is taken over each run of that state as (first - last), because the
// voltage (and so the percent) reads differently asleep and awake: comparing a reading taken awake with
// one taken just after a sleep would mix the two. A run must last at least 20 minutes to count.
inline void estimate(const Rec *r, size_t n, Estimate out[STATE_COUNT], long maxGapS = 40 * 60) {
  for (int s = 0; s < STATE_COUNT; s++) out[s] = Estimate();
  size_t i = 0;
  while (i < n) {
    // a run: consecutive records on battery, same state, gaps small
    if ((r[i].flags & PLUGGED) || r[i].pct > 100) { i++; continue; }
    size_t j = i;
    double secs = 0;
    while (j + 1 < n && !(r[j + 1].flags & PLUGGED) && r[j + 1].pct <= 100 && r[j + 1].state == r[i].state) {
      long g = gap(r[j], r[j + 1]);
      if (g < 0 || g > maxGapS) break;
      secs += g;
      j++;
    }
    uint8_t st = r[i].state;
    if (secs >= 20 * 60 && st < STATE_COUNT) {
      out[st].hours += secs / 3600.0;
      double d = (double)r[i].pct - (double)r[j].pct;
      out[st].drop += d > 0 ? d : 0;
      out[st].stretches++;
    }
    i = j + 1;
  }
}

// The clock's drift from the records with a measurement. A measurement is made just after the internet
// time arrives at a timed wake, so the error it found built up since the measurement before (which set the
// clock right); the time between two measurements is nearly all asleep. Returns parts per million (+ = the
// stick's clock runs fast), averaged over pairs of measurements no more than `maxGapS` apart; 0 with none;
// `count` gets how many pairs.
inline double driftPpm(const Rec *r, size_t n, int *count, long maxGapS = 40 * 60) {
  double sum = 0;
  int c = 0;
  long prev = -1;
  for (size_t i = 0; i < n; i++) {
    if (!(r[i].flags & DRIFT)) continue;
    if (prev >= 0) {
      long g = gap(r[prev], r[i]);
      // a restart in between (gap -1) or too long apart: not a pair
      bool restart = false;
      for (size_t k = prev + 1; k <= i; k++) if (r[k].state == START) restart = true;
      if (!restart && g >= 60 && g <= maxGapS) {
        sum += (r[i].drift_ds / 10.0) / g * 1e6;
        c++;
      }
    }
    prev = (long)i;
  }
  if (count) *count = c;
  return c ? sum / c : 0;
}

}  // namespace bl
