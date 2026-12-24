// alarm_math.h: when the alarm next rings, snoozes, and the ringing rounds. Plain C++ using only the C
// library's own clock functions (localtime_r, mktime), which behave the same on service and on the
// stick for a POSIX time zone such as "PST8PDT,M3.2.0,M11.1.0". Tested on service by hosttest/,
// including the two daylight-saving changes in America/Los_Angeles.
//
// The caller sets the time zone first (setenv("TZ", ...) and tzset()).
#pragma once
#include <stdint.h>
#include <time.h>

namespace am {

enum Repeat : uint8_t { ONCE, DAILY, WEEKDAYS };
static const char *const REPEAT_NAMES[] = {"Once", "Every day", "Weekdays"};
static const char *const REPEAT_KEYS[] = {"once", "daily", "weekdays"};

struct Alarm {
  bool on = false;
  uint8_t hour = 6, minute = 30;   // 24-hour clock
  Repeat repeat = DAILY;
};

const time_t SNOOZE_S = 9 * 60;    // a press snoozes 9 minutes
const time_t RING_S = 5 * 60;      // rings 5 minutes, then snoozes itself
const int GIVE_UP_ROUNDS = 3;      // after 3 rounds of ringing with nobody pressing, it gives up
const time_t LATE_S = 120;         // an alarm time more than 2 minutes past (clock jumped) is not rung
const time_t WAKE_LIGHT_S = 600;   // wake light: the 10 minutes before

// The local calendar day of a moment as one number, e.g. 20261130.
inline int dayKey(time_t t) {
  struct tm lt;
  localtime_r(&t, &lt);
  return (lt.tm_year + 1900) * 10000 + (lt.tm_mon + 1) * 100 + lt.tm_mday;
}

// The moment the alarm time falls on the calendar day `dayOffset` days after `now`'s day.
// When the clock jumps forward through that time (spring), it rings at the same distance after the
// jump (2:30 becomes 3:30). When a time happens twice (autumn), the first one is used; `lastRingDay`
// stops the second one from ringing again.
inline time_t momentOn(time_t now, int dayOffset, int hour, int minute, int *weekday, int *key) {
  struct tm lt;
  localtime_r(&now, &lt);
  struct tm want = {};
  want.tm_year = lt.tm_year;
  want.tm_mon = lt.tm_mon;
  want.tm_mday = lt.tm_mday + dayOffset;
  want.tm_hour = 12;   // first find the calendar day itself, at noon (never near a clock change)
  want.tm_isdst = -1;
  time_t noon = mktime(&want);
  struct tm day;
  localtime_r(&noon, &day);
  *weekday = day.tm_wday;
  *key = (day.tm_year + 1900) * 10000 + (day.tm_mon + 1) * 100 + day.tm_mday;
  time_t best = 0;
  for (int dst = 1; dst >= 0; dst--) {   // summer time first: in autumn the earlier of the two
    struct tm c = {};
    c.tm_year = day.tm_year; c.tm_mon = day.tm_mon; c.tm_mday = day.tm_mday;
    c.tm_hour = hour; c.tm_min = minute; c.tm_isdst = dst;
    time_t t = mktime(&c);
    struct tm back;
    localtime_r(&t, &back);
    if (back.tm_hour == hour && back.tm_min == minute && back.tm_mday == day.tm_mday) {
      if (!best || t < best) best = t;
    }
  }
  if (!best) {   // the time doesn't exist that day (spring forward): read it as standard time
    struct tm c = {};
    c.tm_year = day.tm_year; c.tm_mon = day.tm_mon; c.tm_mday = day.tm_mday;
    c.tm_hour = hour; c.tm_min = minute; c.tm_isdst = 0;
    best = mktime(&c);
  }
  return best;
}

// The next moment strictly after `now` that the alarm rings by itself (ignoring snooze), or 0 for none.
// `lastRingDay` is the dayKey of the day it last rang or was stopped (0 = none): that day is skipped.
inline time_t nextRing(time_t now, const Alarm &a, int lastRingDay) {
  if (!a.on) return 0;
  for (int off = 0; off <= 8; off++) {
    int wd, key;
    time_t t = momentOn(now, off, a.hour, a.minute, &wd, &key);
    if (t <= now) continue;
    if (key == lastRingDay) continue;
    if (a.repeat == WEEKDAYS && (wd == 0 || wd == 6)) continue;
    return t;
  }
  return 0;
}

// The next moment the alarm sounds, snooze included (0 = none).
inline time_t nextEvent(time_t now, const Alarm &a, int lastRingDay, time_t snoozeUntil) {
  time_t r = nextRing(now, a, lastRingDay);
  if (snoozeUntil > now && (!r || snoozeUntil < r)) return snoozeUntil;
  return r;
}

// Wake light: 0 when the alarm is more than 10 minutes away, rising evenly to 1 at the alarm time.
inline float wakeLight(time_t now, time_t ringAt) {
  if (!ringAt || ringAt < now) return 0;
  time_t left = ringAt - now;
  if (left >= WAKE_LIGHT_S) return 0;
  return 1.0f - (float)left / WAKE_LIGHT_S;
}

// One morning's ringing: rings, snoozes (by a press or by itself after 5 minutes), gives up.
struct Session {
  bool ringing = false;
  time_t ringStart = 0;
  time_t snoozeUntil = 0;
  int unattended = 0;   // rounds that ran their 5 minutes with nobody pressing

  void start(time_t now) { ringing = true; ringStart = now; snoozeUntil = 0; }
  void snooze(time_t now) { ringing = false; snoozeUntil = now + SNOOZE_S; }
  void stop() { ringing = false; snoozeUntil = 0; unattended = 0; }
  // Call every second while ringing. Returns true when it gave up (the caller then stops for today).
  bool tick(time_t now) {
    if (!ringing || now - ringStart < RING_S) return false;
    unattended++;
    if (unattended >= GIVE_UP_ROUNDS) { stop(); return true; }
    snooze(now);
    return false;
  }
};

}  // namespace am
