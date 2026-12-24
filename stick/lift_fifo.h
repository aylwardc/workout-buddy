// lift_fifo.h: the parts of the Lift recorder that need no hardware, so service can test them
// (hosttest/test_lift.cpp): the recording file's header, the motion chip's FIFO frames taken apart, and the
// sample rate worked out from the time marks.
//
// THE FILE (/lift/NNN.bin), all numbers little-endian:
//   1. the header, 128 bytes (struct LiftHeader below);
//   2. `samples` readings of 12 bytes each: int16 ax, ay, az, gx, gy, gz, raw from the BMI270, in the chip's
//      own axes (not turned to the stick's), accelerometer first. Times: reading i was taken at
//      i / measured_hz seconds after the first (the chip samples evenly; the rate is measured, below);
//   3. `marks` time marks of 12 bytes each: uint32 sample count (readings stored after that read of the
//      chip), uint32 microseconds since the recording started by the ESP32's own clock (crystal), uint32 the
//      chip's own clock at that read (24 bits, steps of 39.0625 us, wraps every 655 s). One about every
//      second. They let the maths fit the rate again, or see any drift.
//   4. (version 3, 2026-12-02 evening) the stick's own result: a 32-byte block (struct LiftResult below) right
//      after the marks, at headerBytes + samples*12 + marks*12. Readers that do not know it ignore it (every reader
//      takes the readings and marks by the header's counts and allows bytes after them); a file without one (versions
//      1 and 2, or a stick that could not work it out) simply ends after the marks.

//      LiftLabel below) right after the result block. A set done with no plan has none (the file ends after the result).
//   6. (version 5, 2026-12-04) when the set has a label: the answer block (struct LiftAnswer, 16 bytes) right after it.
// To m/s^2: count * acc_to_ms2; to rad/s: count * gyr_to_rads (both in the header).
#pragma once
#include <stdint.h>
#include <string.h>
#include <stddef.h>
#include <math.h>

namespace lf {

// Version 2 (2026-12-02, Calibrate): the 32 bytes at offset 96 that were reserved hold the calibration kept on the
// stick when the recording was made (lift_cal.h CalRec; its first byte 0 = none). Version 1 files have 32 zero bytes
// there, which read as "no calibration": every reader takes both. The readings themselves stay raw in both.
// Version 3 (2026-12-02 evening, the stick counts the reps itself): the same 128-byte header; the stick's own
// result follows the marks (LiftResult). `reps` stays 0 for recordings made in the app (nobody enters reps now).
// Version 4 (2026-12-03): the plan's label after the result (LiftLabel), when the set came from a plan.

// bytes) follows it: "how many did you do?" asked on the stick, its answer patched in place when given.
static const uint16_t VERSION = 5;
static const int SAMPLE_BYTES = 12;
static const int MARK_BYTES = 12;

#pragma pack(push, 1)
struct LiftHeader {
  char magic[4];          // "LFT1"
  uint16_t version;       // VERSION below: 5 since 2026-12-04 (4, 3, 2 and 1 before; every reader takes each)
  uint16_t headerBytes;   // 128
  char build[24];         // the program that recorded it, e.g. "Dec 02 2026 10:00:00"
  uint32_t startEpoch;    // when it started, seconds since 1970 UTC (0 = the stick's clock was not set)
  uint32_t samples;       // readings in the file
  uint32_t lost;          // readings the chip dropped because its FIFO overflowed (should be 0)
  uint32_t patched;       // readings where only one sensor came: the other's last value repeated
  uint16_t nominalHz;     // the rate asked of the chip (200)
  uint16_t reps;          // reps entered on the stick (0 = not given; always 0 from the app since version 3)
  float measuredHz;       // readings per second by the ESP32's clock (fit over the marks); 0 = unknown
  float sensorHz;         // readings per second by the chip's own clock; 0 = unknown
  float seconds;          // samples / measuredHz (or / nominalHz if unknown)
  uint16_t accRangeG;     // 16: +-16 g (8 before 2026-12-02 13:54)
  uint16_t gyrRangeDps;   // 2000: +-2000 degrees a second
  float accToMs2;         // one count of the accelerometer in m/s^2
  float gyrToRads;        // one count of the gyroscope in rad/s
  int8_t battStart;       // battery percent at the start (-1 = unknown)
  int8_t battStop;        // and at the stop
  int16_t tempC100;       // the motion chip's temperature at the start, hundredths of a degree C (-32768 = unknown)
  uint32_t marks;         // time marks after the readings
  uint32_t worstGapUs;    // the longest time between two reads of the chip's FIFO (it holds about 2.3 s)
  uint32_t fitResidUs;    // the largest distance of a mark from the fitted rate (timing check)
  uint8_t stopReason;     // 0 Front, 1 three minutes up, 2 room ran out, 3 test from afar, 4 chip error
  uint8_t flags;          // bit 0: a test recording (POST /lift/test)
  uint8_t accConf, gyrConf;   // the chip's settings while recording (ACC_CONF, GYR_CONF)
  uint8_t cal[32];        // version 2: the calibration (lift_cal.h CalRec), all zero = none; version 1: reserved, zero
};
#pragma pack(pop)
static_assert(sizeof(LiftHeader) == 128, "the Lift file header must be 128 bytes (service reads it)");

// ---------------------------------------------------------------- the stick's own result (version 3)
// What the stick worked out itself after the stop (lift_maths.h, a port of service's analyze.py), so service can
// see it beside its own. 32 bytes, little-endian.
#pragma pack(push, 1)
struct LiftResult {
  char magic[4];          // "LRS1"
  uint16_t bytes;         // 32
  uint8_t mathsVersion;   // lift_maths.h MATHS_VERSION (1: the port of analyze.py v3.1; 3 since 2026-12-04: + the learned layer)
  uint8_t trust;          // 0 good, 1 rep count doubtful, 2 speeds doubtful, 3 the stick turned on the bar,
                          // 4 the stick moved or fell, 255 not worked out (too short, no memory)
  uint8_t reps;           // full reps
  uint8_t partials;       // partial reps
  uint8_t limitPct;       // the limit set then (0 = Off)
  uint8_t limitRep;       // the full rep at which it was passed (0 = not passed, or Off)
  uint16_t bestMms;       // the best full rep's mean lifting speed, mm/s (0 = none)
  uint16_t lastMms;       // the last full rep's, mm/s
  uint16_t slowedPm;      // the slowdown, last against best, in tenths of a percent (215 = 21.5 %)
  uint16_t meanMms;       // the mean over the full reps (those with a sure speed), mm/s
  uint32_t mathsMs;       // how long the maths took on the stick, ms
  uint8_t flags;          // bit 0 worked out; bit 1 the stick fell; bit 2 the stick turned on the bar (any time);
                          // bit 3 a calibration was used
  
  // here, which means "the general maths, no exercise name" as before)
  uint8_t countedBy;      // 0 the general maths (no exercise name); 1 not learned yet (a name, no profile on the stick);
                          // 2 the exercise's learned profile; 3 the learned layer failed (the general maths' count stands);
                          // 4 a name, but the stick moved or fell
  uint8_t confidence;     // 0 not said; 1 low; 2 medium; 3 high
  uint8_t profileSets;    // the labelled sets the profile rests on (0: none)
  uint8_t generalReps;    // what the general maths alone counted (full reps)
  uint8_t runs[3];        // the full reps in each run when the set falls into 2 or 3 runs ("7 a side": 7, 7, 0);
                          // all 0: one run, or more than 3
};
#pragma pack(pop)
static_assert(sizeof(LiftResult) == 32, "the Lift result block must be 32 bytes (service reads it)");
inline size_t resultOffset(const LiftHeader &h) {
  return (size_t)h.headerBytes + (size_t)h.samples * SAMPLE_BYTES + (size_t)h.marks * MARK_BYTES;
}
// The result block of a whole file in memory (false: none: an older file, or not worked out).
inline bool resultOf(const uint8_t *file, size_t len, LiftResult &r) {
  if (len < sizeof(LiftHeader)) return false;
  LiftHeader h;
  memcpy(&h, file, sizeof h);
  size_t o = resultOffset(h);
  if (h.version < 3 || o + sizeof r > len) return false;
  memcpy(&r, file + o, sizeof r);
  return !memcmp(r.magic, "LRS1", 4) && r.bytes >= sizeof r;
}

// ---------------------------------------------------------------- the plan's label (version 4)
// Which planned set this recording is, so service files it labelled whenever and however the file arrives
// (stick-server/sheet.py). 64 bytes, little-endian, right after the result block.
#pragma pack(push, 1)
struct LiftLabel {
  char magic[4];          // "LLB1"
  uint16_t bytes;         // 64
  uint8_t flags;          // bit 0: from a plan; bit 1: the limit came from the plan (else the Limit row)
  uint8_t item;           // the plan's row, 1 = first
  uint8_t setNo;          // which set of this exercise, 1 = first
  uint8_t sets;           // sets planned
  uint8_t reps;           // reps planned (0 = not given)
  uint8_t limitPct;       // the limit used for this set (0 = Off)
  uint16_t weightTenths;  // the weight in tenths of a pound (0xFFFF = not given)
  uint16_t spare;
  uint32_t planRead;      // when service read the plan (seconds since 1970)
  uint32_t planId;        // the plan's id (service's, 8 hex letters)
  char exercise[40];      // the exercise's name, zero-padded
};
#pragma pack(pop)
static_assert(sizeof(LiftLabel) == 64, "the Lift label block must be 64 bytes (service reads it)");
inline bool labelOf(const uint8_t *file, size_t len, LiftLabel &l) {
  if (len < sizeof(LiftHeader)) return false;
  LiftHeader h;
  memcpy(&h, file, sizeof h);
  size_t o = resultOffset(h) + sizeof(LiftResult);
  if (h.version < 4 || o + sizeof l > len) return false;
  memcpy(&l, file + o, sizeof l);
  return !memcmp(l.magic, "LLB1", 4) && l.bytes >= sizeof l;
}

// ---------------------------------------------------------------- the answer (version 5, 2026-12-04 phase B)
// After a labelled set the stick may ask "7 reps?" (app_lift.cpp). The answer is kept here, right after the label, and
// goes to service with the recording: it is a labelled set there (the exercise is learned again from it). Written with
// "no answer" when the file is made, patched in place when the person answers (or changes the answer).
#pragma pack(push, 1)
struct LiftAnswer {
  char magic[4];          // "LAN1"
  uint16_t bytes;         // 16
  uint8_t reps;           // the count the person gave (0 to 99); 255 = no answer
  uint8_t how;            // 0 no answer; 1 "yes" to the count shown; 2 a number of their own
  uint8_t source;         // 1 on the stick
  uint8_t asked;          // why the stick asked (bits): 1 not learned yet, 2 confidence low or medium, 4 the count is not
                          // the plan's reps, 8 the general maths and the profile disagree; 0 = it did not ask (an answer
                          // given afterwards, by the person's own choice)
  uint8_t shown;          // the count the stick showed (full reps)
  uint8_t spare;
  uint32_t answeredAt;    // when (seconds since 1970; 0 = the clock was not set)
};
#pragma pack(pop)
static_assert(sizeof(LiftAnswer) == 16, "the Lift answer block must be 16 bytes (service reads it)");
inline size_t answerOffset(const LiftHeader &h) { return resultOffset(h) + sizeof(LiftResult) + sizeof(LiftLabel); }
inline bool answerOf(const uint8_t *file, size_t len, LiftAnswer &a) {
  if (len < sizeof(LiftHeader)) return false;
  LiftHeader h;
  memcpy(&h, file, sizeof h);
  size_t o = answerOffset(h);
  if (h.version < 5 || o + sizeof a > len) return false;
  memcpy(&a, file + o, sizeof a);
  return !memcmp(a.magic, "LAN1", 4) && a.bytes >= sizeof a;
}
inline LiftAnswer noAnswer() {
  LiftAnswer a;
  memset(&a, 0, sizeof a);
  memcpy(a.magic, "LAN1", 4);
  a.bytes = sizeof a;
  a.reps = 255;
  return a;
}

// Offsets service and a patch of the reps use.
static const int REPS_OFFSET = offsetof(LiftHeader, reps);

inline float accToMs2(int rangeG) { return 9.80665f * rangeG / 32768.0f; }
inline float gyrToRads(int rangeDps) { return (float)(rangeDps / 32768.0 * M_PI / 180.0); }

// ---------------------------------------------------------------- the chip's FIFO, header mode
// Frames (Bosch BMI270 data sheet, FIFO header mode): a header byte, then its data.
//   0b100 a g c xx: readings; a = aux (8 bytes), g = gyro (6), c = accelerometer (6), in that order;
//                   xx = interrupt tags (ignored)
//   0x40 skip frame: 1 byte, frames dropped by an overflow
//   0x44 sensor time: 3 bytes
//   0x48 input config changed: 4 bytes
//   0x80 (no sensors): read past the end, stop
struct Sample { int16_t ax, ay, az, gx, gy, gz; };

struct FifoStats {
  uint32_t frames = 0;     // full readings delivered
  uint32_t lost = 0;       // dropped by the chip (skip frames)
  uint32_t patched = 0;    // only one sensor in the frame
  uint32_t partialStart = 0;   // one-sensor frames before the first full one (thrown away)
  uint32_t unknown = 0;    // a header this parser does not know: the rest of that read is thrown away
  uint32_t configs = 0;    // config-change frames
};

// Takes apart one read of the FIFO (whole frames, as the chip gives them when its whole length is read at
// once). `emit` is called for each reading. `last` keeps the last reading between reads (for patching).
template <typename Emit>
inline void parseFifo(const uint8_t *b, int n, FifoStats &st, Sample &last, bool &haveFull, Emit emit) {
  int i = 0;
  while (i < n) {
    uint8_t h = b[i];
    if ((h & 0xE0) == 0x80) {   // readings
      bool aux = h & 0x10, gyr = h & 0x08, acc = h & 0x04;
      if (!aux && !gyr && !acc) return;   // 0x80: past the end
      int need = 1 + (aux ? 8 : 0) + (gyr ? 6 : 0) + (acc ? 6 : 0);
      if (i + need > n) { st.unknown++; return; }   // cut short (should not happen)
      const uint8_t *p = b + i + 1 + (aux ? 8 : 0);
      Sample s = last;
      if (gyr) {
        s.gx = (int16_t)(p[0] | p[1] << 8); s.gy = (int16_t)(p[2] | p[3] << 8); s.gz = (int16_t)(p[4] | p[5] << 8);
        p += 6;
      }
      if (acc) { s.ax = (int16_t)(p[0] | p[1] << 8); s.ay = (int16_t)(p[2] | p[3] << 8); s.az = (int16_t)(p[4] | p[5] << 8); }
      i += need;
      if (gyr && acc) haveFull = true;
      else if (!haveFull) { st.partialStart++; last = s; continue; }
      else st.patched++;
      last = s;
      st.frames++;
      emit(s);
      continue;
    }
    if (h == 0x40) { if (i + 2 > n) return; st.lost += b[i + 1]; i += 2; continue; }
    if (h == 0x44) { i += 4; continue; }
    if (h == 0x48) { st.configs++; i += 5; continue; }
    st.unknown++;
    return;
  }
}

// ---------------------------------------------------------------- the rate from the time marks
// Least squares of sample count against time: readings per second by the ESP32's clock, and the largest
// distance of a mark from that line (in microseconds). Needs at least 2 marks over 1 s.
struct Fit { double hz = 0; double residUs = 0; };
inline Fit fitRate(const uint32_t *count, const uint32_t *us, int n) {
  Fit f;
  if (n < 2 || us[n - 1] - us[0] < 1000000) return f;
  double mt = 0, mc = 0;
  for (int i = 0; i < n; i++) mt += us[i], mc += count[i];
  mt /= n; mc /= n;
  double sxy = 0, sxx = 0;
  for (int i = 0; i < n; i++) { double dt = us[i] - mt; sxy += dt * (count[i] - mc); sxx += dt * dt; }
  if (sxx <= 0) return f;
  double slope = sxy / sxx;   // readings per microsecond
  f.hz = slope * 1e6;
  for (int i = 0; i < n; i++) {
    double predUs = mt + (count[i] - mc) / slope;
    double r = fabs(predUs - us[i]);
    if (r > f.residUs) f.residUs = r;
  }
  return f;
}

// The chip's own clock (24 bits, 39.0625 us a step) unwrapped from one mark to the next.
inline uint32_t sensorTicksBetween(uint32_t a, uint32_t b) { return (b - a) & 0xFFFFFF; }

}  // namespace lf
