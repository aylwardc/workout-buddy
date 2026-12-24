// guard_math.h: the door alarm's arithmetic (SPEC section 9, Door alarm). Plain C++ (no Arduino), tested on
// service by hosttest/test_guard.cpp with made-up readings: still, a slow door swing, a knock, a bump on
// the table.
//
// The motion sensor (BMI270) is read about 24 times a second (as often as the main loop allows), turning in degrees a second (gyro, three
// axes) and acceleration in g (three axes). When the alarm starts watching it takes "still" as it is at
// that moment: the average acceleration (which way is down, and the sensor's own offsets) and the
// average turning (the gyro's own offset, never exactly zero). Then for each reading:
//   turn = how fast it is turning now, offset taken away (degrees a second, all axes together)
//   jolt = how far the acceleration is from "still" (g, all axes together)
// Movement = turn or jolt above the sensitivity's threshold for TWO readings in a row (one odd reading,
// e.g. a single electrical spike, never counts). A door swinging open is mostly a turn, which only the
// gyro sees; a knock or a bump is a short jolt.
//
// The thresholds come from the sensor's measured noise lying still (README, "Door alarm"): 5 minutes on
// service's desk, plugged in, 2026-11-30 22:49 (7,125 readings): turning mean 0.14, largest 0.46 deg/s
// (0.32 for two in a row); jolt mean 0.0014, largest 0.0043 g (0.0034 for two in a row). Even High is
// more than 6 times the largest turning noise and 14 times the largest jolt noise.
#pragma once
#include <math.h>
#include <stdint.h>

namespace gm {

enum Sensitivity : uint8_t { LOW_S = 0, MEDIUM_S = 1, HIGH_S = 2, SENS_COUNT };
static const char *const SENS_NAMES[SENS_COUNT] = {"Low", "Medium", "High"};
static const char *const SENS_KEYS[SENS_COUNT] = {"low", "medium", "high"};

// Measured still noise (largest over 5 minutes), for the record and for the tests.
const float NOISE_TURN = 0.46f;    // deg/s
const float NOISE_JOLT = 0.0043f;  // g
const float READINGS_PER_S = 24;   // measured: 7,125 in 300 s

// Thresholds per sensitivity. High: a door eased open very slowly (5 deg/s) or a knock. Medium: a door
// opened slowly or normally, a knock. Low: a door swinging (even slowly), but not a knock or a bump on
// the table (a jolt must last about 0.2 s at Low).
const float TURN_T[SENS_COUNT] = {10.0f, 6.0f, 3.0f};     // deg/s
const float JOLT_T[SENS_COUNT] = {0.35f, 0.12f, 0.06f};   // g
const int JOLT_RUN[SENS_COUNT] = {5, 2, 2};               // readings in a row
const int TURN_RUN = 2;

struct Reading { float ax, ay, az, gx, gy, gz; };

struct Detector {
  // "still"
  double sumA[3] = {0, 0, 0}, sumG[3] = {0, 0, 0};
  int nStill = 0;
  float base[3] = {0, 0, 0}, bias[3] = {0, 0, 0};
  bool ready = false;
  Sensitivity sens = MEDIUM_S;
  int turnRun = 0, joltRun = 0;
  float peakTurn = 0, peakJolt = 0;   // the largest seen since watching started (for the event and the page)
  float lastTurn = 0, lastJolt = 0;

  void start(Sensitivity s) {
    *this = Detector();
    sens = s;
  }
  // Readings while taking "still" (about half a second). finishStill() when enough have come.
  void addStill(const Reading &r) {
    sumA[0] += r.ax; sumA[1] += r.ay; sumA[2] += r.az;
    sumG[0] += r.gx; sumG[1] += r.gy; sumG[2] += r.gz;
    nStill++;
  }
  void finishStill() {
    if (!nStill) return;
    for (int i = 0; i < 3; i++) { base[i] = sumA[i] / nStill; bias[i] = sumG[i] / nStill; }
    ready = true;
    turnRun = joltRun = 0;
    peakTurn = peakJolt = 0;
  }
  float turnOf(const Reading &r) const {
    float x = r.gx - bias[0], y = r.gy - bias[1], z = r.gz - bias[2];
    return sqrtf(x * x + y * y + z * z);
  }
  float joltOf(const Reading &r) const {
    float x = r.ax - base[0], y = r.ay - base[1], z = r.az - base[2];
    return sqrtf(x * x + y * y + z * z);
  }
  // One reading while watching. True = movement.
  bool feed(const Reading &r) {
    if (!ready) return false;
    lastTurn = turnOf(r);
    lastJolt = joltOf(r);
    if (lastTurn > peakTurn) peakTurn = lastTurn;
    if (lastJolt > peakJolt) peakJolt = lastJolt;
    turnRun = lastTurn > TURN_T[sens] ? turnRun + 1 : 0;
    joltRun = lastJolt > JOLT_T[sens] ? joltRun + 1 : 0;
    return turnRun >= TURN_RUN || joltRun >= JOLT_RUN[sens];
  }
};

// Noise while lying still (the measurement that chose the thresholds): mean and largest of turn and jolt.
struct NoiseMeter {
  Detector d;
  int n = 0, stillN = 0;
  double sumTurn = 0, sumJolt = 0;
  float maxTurn = 0, maxJolt = 0, maxTurnPair = 0, maxJoltPair = 0, prevTurn = 0, prevJolt = 0;
  void feed(const Reading &r) {
    if (stillN < 25) { d.addStill(r); if (++stillN == 25) d.finishStill(); return; }
    float t = d.turnOf(r), j = d.joltOf(r);
    sumTurn += t; sumJolt += j; n++;
    if (t > maxTurn) maxTurn = t;
    if (j > maxJolt) maxJolt = j;
    // the smaller of two readings in a row: what "two in a row" would have to beat
    if (n > 1) {
      float tp = t < prevTurn ? t : prevTurn, jp = j < prevJolt ? j : prevJolt;
      if (tp > maxTurnPair) maxTurnPair = tp;
      if (jp > maxJoltPair) maxJoltPair = jp;
    }
    prevTurn = t; prevJolt = j;
  }
  float meanTurn() const { return n ? sumTurn / n : 0; }
  float meanJolt() const { return n ? sumJolt / n : 0; }
};

}  // namespace gm
