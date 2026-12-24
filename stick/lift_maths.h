
// set, the whole recording (still in memory) is worked out here: reps, partial reps, the speed of each lift, the
// best and the last, the slowdown, and how far the numbers can be trusted. No network, no hardware in this file:

// made-up sets, and check it agrees with service's own maths.
//

// v3.1 until then) and the steps it takes from
// analyze_v2.py, rule for rule, in the same order and with the same names. Every rule's reason is written beside
// it there (RULES in analyze.py and analyze_v2.py); a comment here names the Python function each part copies.
// What is left out: the report's words, the pictures, the heights and the lowerings' shapes drawn for the picture,
// and the switches analyze.py keeps for experiments (KNOCK_FIT, MEASURE, ITER > 0 are off there and are not ported;
// EDGE, FLOOR, PICKSTOP, GAP, REFIND, and v3.2's LEAVE, RACK, LOO, CLOSE_RACK, TOP_END, SETUP are on there and always on
// here). numpy's least squares (lstsq) is done by the
// normal equations in double precision (its matrix is small and kept well away from singular by its own pull terms).
//
// NUMBERS: the ESP32-S3 has a single-precision floating point unit; double precision is done in software and is
// many times slower. So the long arrays (one value per reading) are float, and every running sum, mean and least
// squares is done in double (a sum over 36,000 readings in float would carry an error of about 0.002 m/s).
// The host test compiles this file with the same types.
#pragma once
#include <stdint.h>
#include <string.h>
#include <math.h>
#include <stdlib.h>
#include <new>
#include <vector>
#include <algorithm>
#include <utility>
#include "lift_fifo.h"
#include "lift_cal.h"
#ifdef ARDUINO
#include <esp_heap_caps.h>
#endif

namespace lm {

static const int MATHS_VERSION = 3;   // 3: v3.2 + the learned layer (lift_learn.h, learn.py's count with a profile,
                                      // 2026-12-04 phase B); 2: this port of analyze.py v3.2; 1 was v3.1 (in each result block)
typedef float real;                   // one value per reading

// ------------------------------------------------------------------ memory and time
// Everything is allocated through here: on the stick from the extra memory (PSRAM), counted, so the test can say
// how much the maths needed; `tick` is called every few thousand steps (the stick lets other tasks run there and
// notes the least free memory).
struct MemCount { size_t now = 0, peak = 0; };
inline MemCount &memCount() { static MemCount m; return m; }
inline void (*&tickHook())() { static void (*h)() = nullptr; return h; }
inline void tick() { if (tickHook()) tickHook()(); }

inline void *memGet(size_t bytes) {
  size_t *p;
#ifdef ARDUINO
  p = (size_t *)heap_caps_malloc(bytes + 16, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
#else
  p = (size_t *)malloc(bytes + 16);
#endif
  if (!p) {
#if defined(__cpp_exceptions) || defined(__EXCEPTIONS)
    throw std::bad_alloc();
#else
    abort();
#endif
  }
  p[0] = bytes;
  MemCount &m = memCount();
  m.now += bytes;
  if (m.now > m.peak) m.peak = m.now;
  return (uint8_t *)p + 16;
}
inline void memPut(void *q) {
  if (!q) return;
  size_t *p = (size_t *)((uint8_t *)q - 16);
  memCount().now -= p[0];
  free(p);
}
template <class T> struct Alloc {
  typedef T value_type;
  Alloc() = default;
  template <class U> Alloc(const Alloc<U> &) {}
  T *allocate(size_t n) { return (T *)memGet(n * sizeof(T)); }
  void deallocate(T *p, size_t) { memPut(p); }
  template <class U> bool operator==(const Alloc<U> &) const { return true; }
  template <class U> bool operator!=(const Alloc<U> &) const { return false; }
};
template <class T> using Vec = std::vector<T, Alloc<T>>;

// ------------------------------------------------------------------ the rules (analyze_v2.RULES + analyze.RULES)
struct Rules {
  // analyze_v2.py
  double JERK = 3.0, KNOCK_GROUP = 0.15, WINDOW = 0.25, ACC_TOL = 0.30, GYRO_TOL = 0.20, GYRO_WOBBLE = 1.0, RING = 1.5,
         MIN_REST = 0.20, SPEED_GATE = 0.35, SURE_REST = 0.60, HOVER = 0.50, TAU = 0.30, CAL_GYRO = 0.15,
         REP_MIN_M = 0.10, REP_REL = 0.40;
  // analyze.py v3 and v3.1
  double WIN0 = 4.0, WIN_REL = 1.0, WIN_MIN = 1.5, WIN_MAX = 15.0, TURN_V = 0.03, MERGE_M = 0.04, SIZE_TOL = 0.33,
         LOWER_TOL = 0.20, SPREAD_TOL = 0.15, FALL_ACC = 1.0, FALL_T = 0.10, SPIN = 20.0, ADJ = 0.30, OFFSET_PULL = 1.0,
         REST_V = 0.05, REST_REL = 0.10, STILL_GYR = 0.03, TOUCH_REL = 2.0, STICK_TURN = 60.0, PICK_GO = 0.25,
         STOP_REL = 0.10, CLOSE_MAX = 4.0, V0_TOL = 0.05, V0_MAX = 1.5, MOVE_REL = 0.10, PARTIAL = 0.30, ROLL_RATE = 8.0,
         HOLD = 0.10, HOLD_MAX = 0.60, IMPACT = 10.0, REFIND_T = 0.10, TURN_NEAR = 0.5, SPEED_DOUBT = 0.34,
         KNOT_REL = 2.0, BIAS_SIGMA = 0.05, TURN_SIGMA = 0.03, DRIFT_STIFF = 10.0, CLIP_FRAC = 0.98;
  // analyze.py v3.2 (2026-12-04)
  double LEAVE_DV = 0.10, LEAVE_T = 1.0, STOP_DV = 0.10, CLOSE_RACK_M = 0.30, RUN_GAP = 3.0, LEAD_REL = 2.0;
  // by name (the host test's expected results carry analyze.py's --set rules)
  bool set(const char *name, double v) {
    struct E { const char *n; double Rules::*p; };
    static const E T[] = {
        {"JERK", &Rules::JERK}, {"KNOCK_GROUP", &Rules::KNOCK_GROUP}, {"WINDOW", &Rules::WINDOW}, {"ACC_TOL", &Rules::ACC_TOL},
        {"GYRO_TOL", &Rules::GYRO_TOL}, {"GYRO_WOBBLE", &Rules::GYRO_WOBBLE}, {"RING", &Rules::RING},
        {"MIN_REST", &Rules::MIN_REST}, {"SPEED_GATE", &Rules::SPEED_GATE}, {"SURE_REST", &Rules::SURE_REST},
        {"HOVER", &Rules::HOVER}, {"TAU", &Rules::TAU}, {"CAL_GYRO", &Rules::CAL_GYRO}, {"REP_MIN_M", &Rules::REP_MIN_M},
        {"REP_REL", &Rules::REP_REL}, {"WIN0", &Rules::WIN0}, {"WIN_REL", &Rules::WIN_REL}, {"WIN_MIN", &Rules::WIN_MIN},
        {"WIN_MAX", &Rules::WIN_MAX}, {"TURN_V", &Rules::TURN_V}, {"MERGE_M", &Rules::MERGE_M},
        {"SIZE_TOL", &Rules::SIZE_TOL}, {"LOWER_TOL", &Rules::LOWER_TOL}, {"SPREAD_TOL", &Rules::SPREAD_TOL},
        {"FALL_ACC", &Rules::FALL_ACC}, {"FALL_T", &Rules::FALL_T}, {"SPIN", &Rules::SPIN}, {"ADJ", &Rules::ADJ},
        {"OFFSET_PULL", &Rules::OFFSET_PULL}, {"REST_V", &Rules::REST_V}, {"REST_REL", &Rules::REST_REL},
        {"STILL_GYR", &Rules::STILL_GYR}, {"TOUCH_REL", &Rules::TOUCH_REL}, {"STICK_TURN", &Rules::STICK_TURN},
        {"PICK_GO", &Rules::PICK_GO}, {"STOP_REL", &Rules::STOP_REL}, {"CLOSE_MAX", &Rules::CLOSE_MAX},
        {"V0_TOL", &Rules::V0_TOL}, {"V0_MAX", &Rules::V0_MAX}, {"MOVE_REL", &Rules::MOVE_REL},
        {"PARTIAL", &Rules::PARTIAL}, {"ROLL_RATE", &Rules::ROLL_RATE}, {"HOLD", &Rules::HOLD},
        {"HOLD_MAX", &Rules::HOLD_MAX}, {"IMPACT", &Rules::IMPACT}, {"REFIND_T", &Rules::REFIND_T},
        {"TURN_NEAR", &Rules::TURN_NEAR}, {"SPEED_DOUBT", &Rules::SPEED_DOUBT}, {"KNOT_REL", &Rules::KNOT_REL},
        {"BIAS_SIGMA", &Rules::BIAS_SIGMA}, {"TURN_SIGMA", &Rules::TURN_SIGMA}, {"DRIFT_STIFF", &Rules::DRIFT_STIFF},
        {"CLIP_FRAC", &Rules::CLIP_FRAC}, {"LEAVE_DV", &Rules::LEAVE_DV}, {"LEAVE_T", &Rules::LEAVE_T},
        {"STOP_DV", &Rules::STOP_DV}, {"CLOSE_RACK_M", &Rules::CLOSE_RACK_M}, {"RUN_GAP", &Rules::RUN_GAP},
        {"LEAD_REL", &Rules::LEAD_REL}};
    for (auto &e : T)
      if (!strcmp(e.n, name)) { this->*e.p = v; return true; }
    return false;
  }
};

// ------------------------------------------------------------------ what goes in and what comes out
struct Input {
  const uint8_t *samples = nullptr;   // n readings of 12 bytes (int16 ax ay az gx gy gz, little-endian), as in the file
  uint32_t n = 0;
  double rate = 0;                    // readings a second (the header's measured rate, else its nominal one)
  double accToMs2 = 0, gyrToRads = 0;
  int accRangeG = 0, gyrRangeDps = 0;
  bool haveCal = false;               // the calibration to use (the header's, or one given)
  double calOffMs2[3] = {0, 0, 0}, calScale[3] = {1, 1, 1}, calGyrRads[3] = {0, 0, 0};
  int entered = 0;                    // reps entered on the stick (0: none; recordings from the app never have one)
};

enum Trust : uint8_t { T_GOOD = 0, T_COUNT = 1, T_SPEEDS = 2, T_TURNED = 3, T_FELL = 4, T_NONE = 255 };
inline const char *trustWords(uint8_t t) {   // analyze.py's phrases, exactly
  switch (t) {
    case T_GOOD: return "good";
    case T_COUNT: return "rep count doubtful";
    case T_SPEEDS: return "speeds doubtful";
    case T_TURNED: return "the stick turned on the bar";
    case T_FELL: return "the stick moved or fell";
    default: return "not worked out";
  }
}

struct Lift {            // one lift (a rep's lifting half), as analyze.py's rep table
  float mean = 0, peak = 0, net = 0, secs = 0;   // m/s, m/s, m, s
  int32_t start = 0, end = 0;                    // readings
  bool partial = false, speedSure = true;
};

struct Result {
  bool ran = false;          // false: not worked out (too short, no memory)
  const char *error = "";
  int full = 0, partials = 0;
  uint8_t trust = T_NONE;
  bool fell = false;
  Vec<Lift> lifts;           // every lift in order, partial ones included
  float best = 0, last = 0, loss = 0, meanSpeed = 0;   // m/s, m/s, share (0.21 = 21 %), m/s
  int bestNo = 0, lastNo = 0;                          // their numbers in `lifts` (1-based, as analyze.py's table)
  int turns = 0;
  double window = 0, g0 = 0;
  int pickStop = -1;
  bool calUsed = false;
  // v3.2: the runs the reps fall into (full reps per run; empty when there is one run), the set-up lifts left out (the
  // lift into position), whether the set started on the floor, and the drift taken out to close a rack set (m; 0: none)
  Vec<int> runs;
  int setupLifts = 0;
  bool onFloor = true;
  double closed = 0;
  bool haveClosed = false;
  // the learned layer (lift_learn.h, 2026-12-04 phase B): how the set was counted (C_* below), how sure (CONF_*), how many
  // labelled sets the profile rests on, what the general maths (v3.2) alone counted, and where the stick turned
  uint8_t countedBy = 0, confidence = 0, profileSets = 0;
  int generalReps = 0;
  Vec<int> turnAt;
};
// Result::countedBy: C_GENERAL no exercise name (the general maths, as before phase B); C_NOT_LEARNED a name with no
// profile in use on the stick; C_PROFILE counted by the exercise's learned profile; C_FAILED the learned layer failed
// (the general maths' count stands); C_FELL a name, but the stick moved or fell (nothing is counted after it)
enum CountedBy : uint8_t { C_GENERAL = 0, C_NOT_LEARNED = 1, C_PROFILE = 2, C_FAILED = 3, C_FELL = 4 };
enum Confidence : uint8_t { CONF_NONE = 0, CONF_LOW = 1, CONF_MEDIUM = 2, CONF_HIGH = 3 };
inline const char *confWords(uint8_t c) { return c == CONF_HIGH ? "high" : c == CONF_MEDIUM ? "medium" : c == CONF_LOW ? "low" : ""; }

// What the learned layer needs from the general maths' first steps (filled only when asked: a set with an exercise
// name). learn.py's physics(): the acceleration along up at the full rate, and the motion averaged over 0.12 s twice
// and taken down to about 25 readings a second (all three axes, with "up" at those readings).
struct LearnCap {
  int step = 1, m = 0;          // readings of the full rate per 25-a-second reading; how many of those
  double rate = 0, fs = 0, g0 = 0;
  Vec<float> upAcc;             // n: acceleration along up, gravity taken out (m/s^2)
  Vec<double> lin, ud;          // 3*m: the smoothed motion (m/s^2) and up, at fs
  
  // else changes) what lift_closed.h needs: the acceleration along up as replay/closed.py's _read has it (with the
  // accelerometer's offset as the stick turns, nothing held at zero), the knocks, and where the readings end (a fall)
  bool wantClosed = false;
  Vec<float> upClosed;          // n
  Vec<std::pair<int, int>> knocks;
  int hi = 0;
  
  // general maths as soon as this capture is filled, before the solve step: analyze() then returns false with
  // res.error "stopped after the capture" and res.ran false. Off: nothing changes.
  bool stopAfterCap = false;
};

// ------------------------------------------------------------------ the slowdown mark (the limit)

// "After a set is complete, it should take the best rep and see if any other reps are below the slowdown relative to the
// best rep"; a single slow rep counts: "It should be counted as a slow rep"): K is the first full rep slower than the
// BEST full rep of the whole set by more than N %, wherever in the set the best rep was. The best is over the reps whose
// speed is sure, or over all full reps when none is sure. Partial reps are left out of all of it. Nothing when there
// are fewer than 2 full reps, the mark is Off (pct <= 0) or the best is not above 0. K counts full reps only (1 = the
// first full rep). Returns 0 when no rep is past the mark. (Until this build a rep was held against the best rep BEFORE
// it and had to be followed by another past the mark.) The stick's number is only a fallback: it goes into the
// recording's result block and report, service works out its own, and no screen of the stick shows it.
// The same cases give the same answer on both sides: hosttest/limit_cases.txt, read by hosttest/test_liftmaths.cpp and by
// stick-server/test_limit_rule.py (against sheet.limit_rep itself).
inline int limitRep(const float *mean, const uint8_t *sure, int n, int pct) {
  if (pct <= 0 || n < 2) return 0;
  bool anySure = false;
  double bestSure = 0, bestAll = 0;
  for (int i = 0; i < n; i++) {
    if (i == 0 || mean[i] > bestAll) bestAll = mean[i];
    if (sure[i] && (!anySure || mean[i] > bestSure)) bestSure = mean[i], anySure = true;
  }
  double best = anySure ? bestSure : bestAll;
  if (!(best > 0)) return 0;
  double lim = (1.0 - pct / 100.0) * best;
  for (int k = 0; k < n; k++)
    if (mean[k] < lim) return k + 1;
  return 0;
}
inline int limitRep(const Result &r, int pct) {
  float m[64];
  uint8_t ok[64];
  int n = 0;
  for (auto &x : r.lifts)
    if (!x.partial && n < 64) { m[n] = x.mean; ok[n] = x.speedSure; n++; }
  return limitRep(m, ok, n, pct);
}

namespace detail {

struct V3 { real x, y, z; };
inline V3 v3(real x, real y, real z) { V3 v; v.x = x; v.y = y; v.z = z; return v; }
inline real dot(const V3 &a, const V3 &b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
inline real norm(const V3 &a) { return sqrtf(a.x * a.x + a.y * a.y + a.z * a.z); }
inline V3 scale(const V3 &a, real s) { return v3(a.x * s, a.y * s, a.z * s); }
inline V3 add(const V3 &a, const V3 &b) { return v3(a.x + b.x, a.y + b.y, a.z + b.z); }
inline V3 sub(const V3 &a, const V3 &b) { return v3(a.x - b.x, a.y - b.y, a.z - b.z); }
inline V3 unit(const V3 &a) { real k = norm(a); return v3(a.x / k, a.y / k, a.z / k); }
inline V3 cross(const V3 &a, const V3 &b) { return v3(a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x); }
inline double degAcos(double c) { return acos(c < -1 ? -1 : c > 1 ? 1 : c) * 180.0 / M_PI; }

typedef std::pair<int, int> Span;
typedef Vec<Span> Spans;
typedef Vec<uint8_t> Mask;
typedef Vec<real> Arr;
typedef Vec<V3> Arr3;
typedef Vec<double> DArr;

// analyze_v2.turn: a direction fixed in the room, in the stick's axes, after the stick turns by w (rad/s) for dt
inline V3 turn(const V3 &u, const V3 &w, real dt) {
  real wn = norm(w);
  real th = wn * dt;
  if (th < 1e-12f) return u;
  V3 k = scale(w, 1 / wn);
  real c = cosf(th), s = -sinf(th);
  return add(add(scale(u, c), scale(cross(k, u), s)), scale(k, dot(k, u) * (1 - c)));
}

// analyze_v2.spans: [(start, end)] of the true runs of m[a:b] (absolute indices, end exclusive)
inline Spans spans(const uint8_t *m, int a, int b) {
  Spans out;
  int i = a;
  while (i < b) {
    if (m[i]) {
      int s = i;
      while (i < b && m[i]) i++;
      out.push_back(Span(s, i));
    } else i++;
  }
  return out;
}
inline Spans spans(const Mask &m) { return spans(m.data(), 0, (int)m.size()); }
inline Spans spansNot(const Mask &m) {
  Spans out;
  int n = (int)m.size(), i = 0;
  while (i < n) {
    if (!m[i]) {
      int s = i;
      while (i < n && !m[i]) i++;
      out.push_back(Span(s, i));
    } else i++;
  }
  return out;
}
// analyze_v2.long_runs, in place
inline void longRuns(Mask &m, int len) {
  for (auto &sp : spans(m))
    if (sp.second - sp.first < len) memset(m.data() + sp.first, 0, sp.second - sp.first);
}

// np.convolve(x, ones(k)/k, 'same') with numpy's zero padding: out[i] = the mean over [i - k/2, i + (k-1)/2]
inline void smooth1(const real *x, int n, int k, real *out) {
  int lo = k / 2, hi = (k - 1) / 2;
  double s = 0;
  for (int j = 0; j <= hi && j < n; j++) s += x[j];
  for (int i = 0; i < n; i++) {
    out[i] = (real)(s / k);
    int add_ = i + hi + 1, drop = i - lo;
    if (add_ < n) s += x[add_];
    if (drop >= 0 && drop < n) s -= x[drop];
  }
}
// the same, per axis of a 3-vector array (V3 holds three reals in a row)
inline void smooth3(const Arr3 &x, int k, Arr3 &out) {
  int n = (int)x.size();
  out.resize(n);
  int lo = k / 2, hi = (k - 1) / 2;
  double s[3] = {0, 0, 0};
  for (int j = 0; j <= hi && j < n; j++) s[0] += x[j].x, s[1] += x[j].y, s[2] += x[j].z;
  for (int i = 0; i < n; i++) {
    out[i] = v3((real)(s[0] / k), (real)(s[1] / k), (real)(s[2] / k));
    int a = i + hi + 1, d = i - lo;
    if (a < n) s[0] += x[a].x, s[1] += x[a].y, s[2] += x[a].z;
    if (d >= 0 && d < n) s[0] -= x[d].x, s[1] -= x[d].y, s[2] -= x[d].z;
  }
}
// |smooth3(x, k)| without keeping the smoothed vectors
inline void smoothNorm(const Arr3 &x, int k, Arr &out) {
  int n = (int)x.size();
  out.resize(n);
  int lo = k / 2, hi = (k - 1) / 2;
  double s[3] = {0, 0, 0};
  for (int j = 0; j <= hi && j < n; j++) s[0] += x[j].x, s[1] += x[j].y, s[2] += x[j].z;
  for (int i = 0; i < n; i++) {
    real a0 = (real)(s[0] / k), a1 = (real)(s[1] / k), a2 = (real)(s[2] / k);
    out[i] = sqrtf(a0 * a0 + a1 * a1 + a2 * a2);
    int a = i + hi + 1, d = i - lo;
    if (a < n) s[0] += x[a].x, s[1] += x[a].y, s[2] += x[a].z;
    if (d >= 0 && d < n) s[0] -= x[d].x, s[1] -= x[d].y, s[2] -= x[d].z;
  }
}

template <class T> inline double median(Vec<T> v) {   // np.median (a copy)
  int n = (int)v.size();
  if (!n) return NAN;
  std::nth_element(v.begin(), v.begin() + n / 2, v.end());
  double hi = v[n / 2];
  if (n % 2) return hi;
  double lo = *std::max_element(v.begin(), v.begin() + n / 2);
  return (lo + hi) / 2;
}
inline double percentile(const real *x, int n, double q, bool absval) {   // np.percentile, linear
  Vec<real> v(x, x + n);
  if (absval) for (auto &a : v) a = fabsf(a);
  double idx = q / 100.0 * (n - 1);
  int lo = (int)floor(idx);
  double t = idx - lo;
  std::nth_element(v.begin(), v.begin() + lo, v.end());
  double a = v[lo];
  if (lo + 1 >= n || t == 0) return a;
  double b = *std::min_element(v.begin() + lo + 1, v.end());
  return t >= 0.5 ? b - (b - a) * (1 - t) : a + (b - a) * t;
}

// solve a small symmetric positive system A x = b (p x p, row-major) by Gaussian elimination with pivoting
inline bool solveSmall(DArr &A, DArr &b, int p) {
  for (int c = 0; c < p; c++) {
    int piv = c;
    for (int r = c + 1; r < p; r++) if (fabs(A[r * p + c]) > fabs(A[piv * p + c])) piv = r;
    if (fabs(A[piv * p + c]) < 1e-300) return false;
    if (piv != c) {
      for (int k = 0; k < p; k++) std::swap(A[c * p + k], A[piv * p + k]);
      std::swap(b[c], b[piv]);
    }
    for (int r = c + 1; r < p; r++) {
      double f = A[r * p + c] / A[c * p + c];
      if (f == 0) continue;
      for (int k = c; k < p; k++) A[r * p + k] -= f * A[c * p + k];
      b[r] -= f * b[c];
    }
  }
  for (int c = p - 1; c >= 0; c--) {
    double s = b[c];
    for (int k = c + 1; k < p; k++) s -= A[c * p + k] * b[k];
    b[c] = s / A[c * p + c];
  }
  return true;
}

enum Kind : uint8_t { K_REST, K_KNOCK, K_AFTER, K_TURN, K_PAUSE, K_STOP };
struct Stop { int i; uint8_t k; };
inline bool stopLess(const Stop &a, const Stop &b) {   // Python's sort of (index, 'pause'|'turn')
  if (a.i != b.i) return a.i < b.i;
  return (a.k == K_PAUSE ? 0 : 1) < (b.k == K_PAUSE ? 0 : 1);
}
struct Seg { int s, e; uint8_t k0, k1; bool inknock; double d; bool hasArr; double arrival; };
struct KeptPause { int a, b; bool whole; };

// everything one run of the maths works on
struct Ctx {
  const Rules *R;
  int n;
  double rate, dt;
  Arr3 acc, g;           // m/s^2 (calibrated when there is one), rad/s with the bias taken out
  Arr am, jerk;
  Mask knock;
  Spans knocks;          // (a, b) end exclusive
  Arr3 asm_;             // acc averaged over WINDOW
  Mask rest0, hard, floorRest, clip;
  Arr stillGyr;
  Arr3 U;
  V3 u0;
  double g0;
  bool haveCal0;
  int cal0s, cal0e;
  Arr av, v;
  int hi;
  Vec<uint8_t> impact;   // per knock: an impact
  Vec<Spans> dummy;
  bool onFloor = true;   // v3.2: the set started on the floor (analyze.starts_on_floor)
  bool haveClosed = false;
  double closed = 0;     // v3.2: analyze.solve.closed
};

// ------------------------------------------------------------------ analyze_v2.gyro_bias
inline void gyroBias(const Arr3 &gyr, double dt, const double known[3], double out[3]) {
  int n = (int)gyr.size();
  Mask q(n);
  for (int i = 0; i < n; i++) {
    double a = gyr[i].x - known[0], b = gyr[i].y - known[1], c = gyr[i].z - known[2];
    q[i] = sqrt(a * a + b * b + c * c) < 0.03;
  }
  longRuns(q, (int)(1.0 / dt));
  double s[3] = {0, 0, 0};
  int k = 0;
  for (int i = 0; i < n; i++)
    if (q[i]) s[0] += gyr[i].x, s[1] += gyr[i].y, s[2] += gyr[i].z, k++;
  if (k >= (int)(1.0 / dt)) { for (int j = 0; j < 3; j++) out[j] = s[j] / k; }
  else for (int j = 0; j < 3; j++) out[j] = known[j];
}

// ------------------------------------------------------------------ analyze_v2.find_knocks
inline void findKnocks(Ctx &c) {
  const Rules &R = *c.R;
  int n = c.n;
  c.jerk.assign(n, 0);
  for (int i = 1; i < n; i++) c.jerk[i] = fabsf(c.am[i] - c.am[i - 1]);
  Spans groups;
  for (int i = 0; i < n; i++) {
    if (!(c.jerk[i] > R.JERK)) continue;
    if (!groups.empty() && (i - groups.back().second) * c.dt <= R.KNOCK_GROUP) groups.back().second = i;
    else groups.push_back(Span(i, i));
  }
  c.knock.assign(n, 0);
  c.knocks.clear();
  for (auto &gp : groups) {
    int a = std::max(0, gp.first - 1), b = gp.second + 1;
    memset(c.knock.data() + a, 1, b - a);
    c.knocks.push_back(Span(a, b));
  }
}

// ------------------------------------------------------------------ analyze_v2.find_rests
inline double findRests(Ctx &c) {
  const Rules &R = *c.R;
  int n = c.n;
  double dt = c.dt;
  int k = std::max(3, (int)(R.WINDOW / dt));
  Mask quiet(n);
  for (int i = 0; i < n; i++) quiet[i] = fabsf(c.am[i] - 9.76f) < 0.35f && norm(c.g[i]) < 0.15f;
  longRuns(quiet, (int)(0.25 / dt));
  double g_c;
  {
    Arr sel;
    for (int i = 0; i < n; i++) if (quiet[i]) sel.push_back(c.am[i]);
    if (sel.empty()) sel = c.am;
    g_c = median(sel);
  }
  smooth3(c.acc, k, c.asm_);
  Arr gsm;
  smoothNorm(c.g, k, gsm);
  Mask cand(n);
  {
    int last = -1;
    for (int i = 0; i < n; i++) {
      if (c.jerk[i] > R.JERK) last = i;
      double since = last >= 0 ? (i - last) * dt : 1e9;
      double lim = since < R.RING ? R.GYRO_WOBBLE : R.GYRO_TOL;
      cand[i] = fabs(norm(c.asm_[i]) - g_c) < R.ACC_TOL && gsm[i] < lim;
    }
  }
  longRuns(cand, (int)(R.MIN_REST / dt));
  // run length of cand from each reading (for cand[i:i+sure].all())
  Vec<int32_t> run(n + 1, 0);
  for (int i = n - 1; i >= 0; i--) run[i] = cand[i] ? run[i + 1] + 1 : 0;
  Mask rest(n);
  int sure = (int)(R.SURE_REST / dt);
  bool haveU = false;
  V3 u = v3(0, 0, 1);
  double v = 0;
  for (int i = 0; i < n; i++) {
    if ((i & 2047) == 0) tick();
    if (cand[i] && ((i > 0 && rest[i - 1]) || fabs(v) < R.SPEED_GATE || run[i] >= std::min(sure, n - i))) rest[i] = 1;
    if (rest[i]) {
      u = unit(c.asm_[i]);
      haveU = true;
      v = 0;
      continue;
    }
    if (!haveU) { u = unit(c.asm_[i]); haveU = true; }
    u = unit(turn(u, c.g[i], (real)dt));
    v = c.knock[i] ? 0.0 : v + ((double)dot(c.acc[i], u) - g_c) * dt;
  }
  for (int i = 0; i < n; i++) if (c.knock[i]) rest[i] = 0;
  longRuns(rest, (int)(R.MIN_REST / dt));
  int hover = (int)(R.HOVER / dt);
  Spans rs = spans(rest);
  for (auto &ks : spans(c.knock)) {
    for (auto &r : rs) {
      int s1 = r.first, e1 = r.second;
      if (s1 < ks.first && e1 > ks.first - hover) {
        bool after = false;
        for (int i = ks.second; i < std::min(n, ks.second + hover); i++) if (rest[i]) { after = true; break; }
        if ((std::min(e1, ks.first) - s1) * dt < R.SURE_REST && after) {
          memset(rest.data() + s1, 0, std::min(e1, ks.second) - s1);
          rs = spans(rest);
        }
        break;
      }
    }
  }
  longRuns(rest, (int)(R.MIN_REST / dt));
  c.rest0.swap(rest);
  return g_c;
}

// ------------------------------------------------------------------ analyze_v2.calibrate (gravity's size)
inline void calibrateG(Ctx &c) {
  const Rules &R = *c.R;
  Spans sp = spans(c.rest0);
  if (sp.empty()) {
    c.g0 = median(c.am);
    c.haveCal0 = false;
    return;
  }
  int s = sp[0].first, e = sp[0].second;
  double m[3] = {0, 0, 0};
  int k = 0;
  for (int i = s; i < e; i++)
    if (norm(c.g[i]) < R.CAL_GYRO) m[0] += c.acc[i].x, m[1] += c.acc[i].y, m[2] += c.acc[i].z, k++;
  if (k < (int)(0.15 / c.dt)) {
    m[0] = m[1] = m[2] = 0;
    k = 0;
    for (int i = s; i < e; i++) m[0] += c.acc[i].x, m[1] += c.acc[i].y, m[2] += c.acc[i].z, k++;
  }
  for (int j = 0; j < 3; j++) m[j] /= k;
  c.g0 = sqrt(m[0] * m[0] + m[1] * m[1] + m[2] * m[2]);
  c.haveCal0 = true;
  c.cal0s = s;
  c.cal0e = e;
}

// ------------------------------------------------------------------ analyze_v2.up_direction
inline void upDirection(Ctx &c) {
  const Rules &R = *c.R;
  int n = c.n;
  real dt = (real)c.dt;
  real kp = (real)(c.dt / R.TAU);
  const Mask &rest = c.rest0;
  int i0 = 0;
  for (int i = 0; i < n; i++) if (rest[i]) { i0 = i; break; }
  c.U.resize(n);
  V3 u = unit(c.asm_[i0]);
  for (int i = 0; i < n; i++) {   // forward, kept in U
    if ((i & 2047) == 0) tick();
    u = turn(u, c.g[i], dt);
    if (rest[i]) {
      V3 ah = unit(c.acc[i]);
      u = add(u, scale(sub(ah, u), kp));
    }
    u = unit(u);
    c.U[i] = u;
  }
  Spans nr = spansNot(rest);
  int si = (int)nr.size() - 1;
  for (int i = n - 1; i >= 0; i--) {   // backward, blended with the forward run as it goes
    if ((i & 2047) == 0) tick();
    if (rest[i]) {
      V3 ah = unit(c.acc[i]);
      u = unit(add(u, scale(sub(ah, u), kp)));
    }
    V3 F = c.U[i], B = u, out;
    if (rest[i]) out = scale(add(F, B), (real)0.5);
    else {
      while (si >= 0 && nr[si].first > i) si--;
      int s = nr[si].first, e = nr[si].second;
      if (s > 0 && e < n) {
        real w = (real)((double)(i - s + 1) / (e - s + 1));
        out = add(scale(F, 1 - w), scale(B, w));
      } else if (s > 0) out = F;
      else out = B;
    }
    c.U[i] = unit(out);
    u = unit(turn(u, scale(c.g[i], -1), dt));
  }
}

// ------------------------------------------------------------------ analyze.find_fall
inline int findFall(Ctx &c) {
  const Rules &R = *c.R;
  int n = c.n;
  Arr am, gs;
  smoothNorm(c.acc, std::max(3, (int)(0.05 * c.rate)), am);
  smoothNorm(c.g, std::max(3, (int)(0.1 * c.rate)), gs);
  int found = -1;
  Mask m(n);
  for (int i = 0; i < n; i++) m[i] = am[i] < R.FALL_ACC;
  for (auto &sp : spans(m))
    if ((sp.second - sp.first) / c.rate >= R.FALL_T) { found = sp.first; break; }
  for (int i = 0; i < n; i++) m[i] = gs[i] > R.SPIN;
  for (auto &sp : spans(m))
    if ((sp.second - sp.first) / c.rate >= 0.1) { if (found < 0 || sp.first < found) found = sp.first; break; }
  return found;
}

// ------------------------------------------------------------------ analyze.fit_offset
inline void fitOffset(Ctx &c, const double prior[3], double o[3]) {
  const Rules &R = *c.R;
  double AtA[9] = {0}, Aty[3] = {0};
  int rows = 0;
  for (auto &sp : spans(c.rest0)) {
    int s = sp.first, e = sp.second;
    if (!((e - s) * c.dt >= 0.3)) continue;
    double sg = 0;
    for (int i = s; i < e; i++) sg += c.stillGyr[i];
    if (!(sg / (e - s) < R.STILL_GYR)) continue;
    double m[3] = {0, 0, 0};
    for (int i = s; i < e; i++) m[0] += c.acc[i].x, m[1] += c.acc[i].y, m[2] += c.acc[i].z;
    for (int j = 0; j < 3; j++) m[j] /= (e - s);
    double nm = sqrt(m[0] * m[0] + m[1] * m[1] + m[2] * m[2]);
    double row[3] = {m[0] / nm - c.u0.x, m[1] / nm - c.u0.y, m[2] / nm - c.u0.z};
    double y = nm - c.g0;
    for (int a = 0; a < 3; a++) {
      for (int b = 0; b < 3; b++) AtA[a * 3 + b] += row[a] * row[b];
      Aty[a] += row[a] * y;
    }
    rows++;
  }
  if (!rows) { for (int j = 0; j < 3; j++) o[j] = prior[j]; return; }
  double lam = R.OFFSET_PULL;
  DArr A(AtA, AtA + 9), b(3);
  for (int j = 0; j < 3; j++) A[j * 3 + j] += lam, b[j] = Aty[j] + lam * prior[j];
  if (!solveSmall(A, b, 3)) { for (int j = 0; j < 3; j++) o[j] = prior[j]; return; }
  for (int j = 0; j < 3; j++) o[j] = b[j];
}

// ------------------------------------------------------------------ analyze.rest_kinds
// analyze.leaves_down (v3.2): the speed summed from the end e of a quiet stretch first moves LEAVE_DV away, downward
inline bool leavesDown(const Ctx &c, const Arr &av, int e) {
  const Rules &R = *c.R;
  int m = std::min(c.n, e + (int)(R.LEAVE_T * c.rate)) - e;
  double w = 0;
  for (int i = 0; i < m; i++) {
    w += av[e + i];
    double x = w / c.rate;
    if (fabs(x) > R.LEAVE_DV) return x < 0;
  }
  return false;
}

// analyze.starts_on_floor (v3.2): the first fast move after the first rest (ending at s), summed up to the last rest
// (starting at e), passing PICK_GO either way, is up
inline bool startsOnFloor(const Ctx &c, const Arr &av, int s, int e) {
  double V = 0;
  for (int i = s; i < e; i++) {
    V += av[i];
    double x = V * c.dt;
    if (fabs(x) > c.R->PICK_GO) return x > 0;
  }
  return true;
}

// av: the vertical acceleration with the first "up" (analyze.av0), for how the bar leaves each quiet stretch (v3.2)
inline void restKinds(Ctx &c, Spans &pauses, const Arr &av) {
  const Rules &R = *c.R;
  int n = c.n;
  Spans sp = spans(c.rest0.data(), 0, c.hi);
  c.hard.assign(n, 0);
  pauses.clear();
  for (int k = 0; k < (int)sp.size(); k++) {
    int s = sp[k].first, e = sp[k].second;
    bool afterKnock = false;
    int kbMax = -1;
    for (auto &kn : c.knocks)
      if (s - (int)(0.5 * c.rate) <= kn.second && kn.second <= s) { afterKnock = true; kbMax = std::max(kbMax, kn.second); }
    double sg = 0;
    for (int i = s; i < e; i++) sg += c.stillGyr[i];
    bool dead = sg / (e - s) < R.STILL_GYR;
    bool middle = 0 < k && k < (int)sp.size() - 1;
    // v3.2: a set from a rack (or started in the hands) meets nothing rigid during its reps
    if (middle && !c.onFloor) afterKnock = dead = false;
    // v3.2: "dead still" in the gyroscope alone is not the bar lying on something; after a knock the bar is lying on
    // something only if it gained no speed since the knock (STOP_DV) and does not leave the stretch going down
    if (middle) {
      dead = false;
      if (afterKnock) {
        double sm = 0;
        for (int i = kbMax; i < s; i++) sm += av[i];
        if (fabs(sm) / c.rate > R.STOP_DV || leavesDown(c, av, e)) afterKnock = false;
      }
    }
    if (k == 0 || k == (int)sp.size() - 1 || afterKnock || dead) memset(c.hard.data() + s, 1, e - s);
    else pauses.push_back(sp[k]);
  }
  if (c.hi < n) memset(c.hard.data() + c.hi, 1, n - c.hi);
}

// ------------------------------------------------------------------ analyze.stick_turns
struct Turn { int i, j; double deg, rate; };
inline Vec<Turn> stickTurns(const Ctx &c, const Arr3 &U, const Mask &floorRest, const Vec<int> &segKnockEnds, bool impactsOnly) {
  const Rules &R = *c.R;
  int n = c.n;
  double dt = c.dt;
  Vec<Turn> out;
  int k = (int)(0.5 / dt);
  Arr gs;
  smoothNorm(c.g, std::max(3, (int)(0.1 / dt)), gs);
  Spans fr = spans(floorRest);
  if (fr.size() < 2) return out;
  int a0 = fr[0].second, a1 = fr.back().first;
  int nearN = (int)(R.TURN_NEAR / dt);
  int adj = (int)(R.ADJ / dt);
  Vec<int> starts(segKnockEnds);
  for (size_t q = 0; q < c.knocks.size(); q++) {
    int a = c.knocks[q].first, b = c.knocks[q].second;
    bool near = false;
    for (auto &f : fr)
      if ((-adj <= f.first - b && f.first - b <= adj) || (f.first <= a && a <= f.second)) { near = true; break; }
    if (near || (impactsOnly && c.impact[q])) starts.push_back(a);
  }
  int i = a0;
  while (i < std::min(a1, n - k)) {
    double ang = degAcos(dot(U[i], U[i + k]));
    if (ang > R.STICK_TURN) {
      bool atFloor = false;
      for (int a : starts) if (a - 2 <= i && i <= a + nearN) { atFloor = true; break; }
      if (!atFloor)
        for (int q = std::max(0, i - nearN); q <= i; q++) if (floorRest[q]) { atFloor = true; break; }
      double fast = 0;
      for (int q = i; q < i + k && q < n; q++) if (gs[q] > fast) fast = gs[q];
      if (atFloor && fast > R.ROLL_RATE) {
        int j = i;
        double bestv = -1e30;
        for (int q = i; q < std::min(n, i + 2 * k); q++) {
          double val = -(double)dot(U[i], U[q]);
          if (val > bestv) bestv = val, j = q;
        }
        Turn t;
        t.i = i; t.j = j; t.deg = degAcos(dot(U[i], U[j])); t.rate = fast;
        out.push_back(t);
        i = j + k;
        continue;
      }
    }
    i += 5;
  }
  return out;
}

// ------------------------------------------------------------------ analyze.refind_up
inline void refindUp(Ctx &c) {
  const Rules &R = *c.R;
  int n = c.n;
  double dt = c.dt;
  Mask &fr = c.hard;   // a copy is not needed: refind_up only reads it (the hard rests as rest_kinds left them)
  Vec<int> none;
  Vec<Turn> turns = stickTurns(c, c.U, fr, none, true);
  if (turns.empty()) return;
  Arr gsm;
  smoothNorm(c.g, std::max(3, (int)(R.WINDOW / dt)), gsm);
  Mask quiet(n);
  for (int i = 0; i < n; i++) quiet[i] = fabs(norm(c.asm_[i]) - c.g0) < R.ACC_TOL && gsm[i] < R.GYRO_TOL;
  int k = std::max(2, (int)(R.REFIND_T / dt));
  Spans frs = spans(fr);
  for (auto &t : turns) {
    int j = t.j;
    int pa = -1, prv = -1;
    for (auto &s : frs) if (s.second <= t.i && s.second > prv) pa = s.first, prv = s.second;
    if (prv >= 0) {
      int from = std::max(pa, prv - (int)(0.25 / dt));
      double m[3] = {0, 0, 0};
      for (int i = from; i < prv; i++) m[0] += c.acc[i].x, m[1] += c.acc[i].y, m[2] += c.acc[i].z;
      V3 uu = unit(v3((real)(m[0] / (prv - from)), (real)(m[1] / (prv - from)), (real)(m[2] / (prv - from))));
      for (int i = prv; i <= t.i; i++) {
        uu = unit(turn(uu, c.g[i], (real)dt));
        c.U[i] = uu;
      }
    }
    int nxt = n;
    for (auto &s : frs) if (s.first > j) { nxt = s.first; break; }
    int a0 = -1;
    {
      int i = j;
      while (i < nxt) {
        if (!quiet[i]) { i++; continue; }
        int s = i;
        while (i < nxt && quiet[i]) i++;
        if (i - s >= k) { a0 = s; break; }
      }
    }
    if (a0 < 0) continue;
    int a1 = a0 + k;
    double m[3] = {0, 0, 0};
    for (int i = a0; i < a1; i++) m[0] += c.acc[i].x, m[1] += c.acc[i].y, m[2] += c.acc[i].z;
    V3 u = unit(v3((real)(m[0] / k), (real)(m[1] / k), (real)(m[2] / k)));
    V3 uu = u;
    for (int i = a0; i > j - 1; i--) {
      c.U[i] = uu;
      uu = unit(turn(uu, scale(c.g[i], -1), (real)dt));
    }
    uu = u;
    for (int i = a0; i < nxt; i++) {
      real w = (real)((double)(i - a0 + 1) / (nxt - a0 + 1));
      V3 vv = add(scale(uu, 1 - w), scale(c.U[i], w));
      c.U[i] = unit(vv);
      uu = unit(turn(uu, c.g[i], (real)dt));
    }
  }
}

// ------------------------------------------------------------------ analyze.turnarounds
inline void turnarounds(const real *vh, int n, double band, Vec<int> &out) {
  out.clear();
  int state = 0, lastOut = -1;
  for (int i = 0; i < n; i++) {
    double x = vh[i];
    if (x > band || x < -band) {
      int s = x > 0 ? 1 : -1;
      if (state && s != state) out.push_back((lastOut + i) / 2);
      state = s;
      lastOut = i;
    }
  }
}

// ------------------------------------------------------------------ analyze.box2 (two box averages, mirrored ends)
inline void box2(const real *x, int n, int kIn, bool startZero, bool endZero, real *out) {
  int k = std::max(3, kIn | 1);
  int p = std::min(k, n - 1);
  int L = n + 2 * p;
  Arr y(L), m1(L);
  for (int j = 0; j < p; j++) y[j] = startZero ? -x[p - j] : x[p - j];          // x[1:p+1][::-1]
  for (int i = 0; i < n; i++) y[p + i] = x[i];
  for (int j = 0; j < p; j++) {                                                  // x[-p-1:-1][::-1]
    real t = x[n - 2 - j];
    y[p + n + j] = endZero ? 2 * x[n - 1] - t : t;
  }
  smooth1(y.data(), L, k, m1.data());
  smooth1(m1.data(), L, k, y.data());
  for (int i = 0; i < n; i++) out[i] = y[p + i];
}

// ------------------------------------------------------------------ analyze.drift_fit
// The slow drift of a summed speed over one piece: piecewise straight between knots K readings apart (knot 0 fixed
// at 0), plus a step shared over the knocks inside (the column `col`, may be empty); fitted so the speed is zero at
// the stops `obs` (and at the end when endZero), pulled toward no drift and toward a straight line.
inline void driftFit(const real *V0, int n, const Vec<int> &obs, bool endZero, const DArr &col, int K, const Rules &R,
                     double dt, real *out) {
  tick();   // (2026-12-04 phase B) every fit lets the other tasks run (the watchdog)
  Vec<int> knots;
  for (int i = 0; i < n - 1; i += std::max(1, K)) knots.push_back(i);
  if (knots.empty()) knots.push_back(0);
  if (knots.back() != n - 1) {
    if (n - 1 - knots.back() < K / 3 && knots.size() > 1) knots.back() = n - 1;
    else knots.push_back(n - 1);
  }
  int m = (int)knots.size() - 1;
  bool hasCol = !col.empty();
  int p = m + (hasCol ? 1 : 0);
  // the row of X at reading i: at most two hat functions and the column
  auto rowAt = [&](int i, double *r) {
    for (int q = 0; q < p; q++) r[q] = 0;
    // knot interval containing i
    int j = (int)(std::upper_bound(knots.begin(), knots.end(), i) - knots.begin());   // knots[j-1] <= i < knots[j]
    if (j > m) j = m;   // i == n-1 == knots[m]
    if (j < 1) j = 1;
    int a = knots[j - 1], cc = knots[j];
    // rising part of basis j-1 (column j-1) on [a, cc]
    r[j - 1] = (double)(i - a) / std::max(1, cc - a);
    // falling part of basis j-2 (column j-2) on (a, cc] when j-1 >= 1
    if (j - 2 >= 0 && i > a) r[j - 2] = (double)(cc - i) / std::max(1, cc - a);
    // i exactly at a knot a = knots[j-1] (j-1 >= 1): basis j-2 is 1 there (its rising end); the rising part above
    // gave r[j-1] = 0; numpy's B has B[a, j-2] = 1 from the rising part of column j-2
    if (i == a && j - 2 >= 0) r[j - 2] = 1.0;
    if (hasCol) r[m] = col[i];
  };
  int nObs = (int)obs.size() + (endZero ? 1 : 0);
  Vec<double> rows((size_t)nObs * p), ys(nObs);
  Vec<double> tmp(p);
  for (size_t q = 0; q < obs.size(); q++) {
    rowAt(obs[q], &rows[q * p]);
    ys[q] = V0[obs[q]];
  }
  if (endZero) {
    rowAt(n - 1, &rows[obs.size() * p]);
    for (int q = 0; q < p; q++) rows[obs.size() * p + q] *= 30;
    ys[obs.size()] = 30.0 * V0[n - 1];
  }
  // the pull terms' normal matrix (fixed)
  DArr Reg((size_t)p * p, 0.0);
  {
    DArr row(p);
    for (int j = 0; j < m; j++) {   // D1
      double w = R.TURN_SIGMA / (R.BIAS_SIGMA * std::max(dt, (knots[j + 1] - knots[j]) * dt));
      std::fill(row.begin(), row.end(), 0.0);
      row[j] = w;
      if (j) row[j - 1] = -w;
      for (int a = 0; a < p; a++) if (row[a]) for (int b = 0; b < p; b++) Reg[a * p + b] += row[a] * row[b];
    }
    double sq = sqrt(R.DRIFT_STIFF);
    for (int j = 0; j < m - 1; j++) {   // D2
      std::fill(row.begin(), row.end(), 0.0);
      row[j + 1] = sq;
      row[j] = -2 * sq;
      if (j) row[j - 1] = sq;
      for (int a = 0; a < p; a++) if (row[a]) for (int b = 0; b < p; b++) Reg[a * p + b] += row[a] * row[b];
    }
    if (hasCol) Reg[m * p + m] += 1e-6;   // Kr = 1e-3 on the column
  }
  DArr wt(nObs, 1.0), coef(p, 0.0);
  for (int it = 0; it < 4; it++) {
    DArr A(Reg), b(p, 0.0);
    for (int q = 0; q < nObs; q++) {
      const double *r = &rows[(size_t)q * p];
      double w2 = wt[q] * wt[q];
      for (int a = 0; a < p; a++) {
        if (!r[a]) continue;
        for (int bb = 0; bb < p; bb++) A[a * p + bb] += w2 * r[a] * r[bb];
        b[a] += w2 * r[a] * ys[q];
      }
    }
    if (!solveSmall(A, b, p)) break;
    coef = b;
    bool same = true;
    DArr nw(nObs);
    for (int q = 0; q < nObs; q++) {
      const double *r = &rows[(size_t)q * p];
      double pr = 0;
      for (int a = 0; a < p; a++) pr += r[a] * coef[a];
      double res = ys[q] - pr;
      double sc = 3 * R.TURN_SIGMA * (q < (int)obs.size() ? 1 : 30);
      nw[q] = 1.0 / sqrt(1.0 + (res / sc) * (res / sc));
      if (fabs(nw[q] - wt[q]) > 0.01 + 1e-5 * fabs(wt[q])) same = false;
    }
    if (same) break;
    wt = nw;
  }
  Vec<double> r(p);
  for (int i = 0; i < n; i++) {
    rowAt(i, r.data());
    double s = 0;
    for (int a = 0; a < p; a++) s += r[a] * coef[a];
    out[i] = (real)s;
  }
}

// ------------------------------------------------------------------ analyze.wobbles
inline void wobbles(Vec<Stop> &stops, const real *v, int n, double dt, const Rules &R) {
  DArr h(n + 1);
  h[0] = 0;
  double s = 0;
  for (int i = 0; i < n; i++) { s += v[i]; h[i + 1] = s * dt; }
  auto sgn = [](double x) { return x > 0 ? 1 : x < 0 ? -1 : 0; };
  while (!stops.empty()) {
    int ns = (int)stops.size();
    DArr dist(ns + 1);
    for (int q = 0; q <= ns; q++) {
      int a = q ? stops[q - 1].i : 0, b = q < ns ? stops[q].i : n;
      dist[q] = h[b] - h[a];
    }
    int k = -1;
    for (int q = 0; q <= ns; q++)
      if (fabs(dist[q]) < R.MERGE_M && (k < 0 || fabs(dist[q]) < fabs(dist[k]))) k = q;
    if (k < 0) break;
    int left = k > 0 ? k - 1 : -1, right = k < ns ? k : -1;
    int kl = left >= 0 ? stops[left].k : -1, kr = right >= 0 ? stops[right].k : -1;
    if (kl == K_PAUSE && kr == K_TURN) stops.erase(stops.begin() + right);
    else if (kl == K_TURN && kr == K_PAUSE) stops.erase(stops.begin() + left);
    else if (left >= 0 && right >= 0 && sgn(dist[k - 1]) == sgn(dist[k + 1])) {
      stops.erase(stops.begin() + right);
      stops.erase(stops.begin() + left);
    } else if (right >= 0 && (left < 0 || sgn(dist[k + 1]) == sgn(dist[k]))) stops.erase(stops.begin() + right);
    else if (left >= 0) stops.erase(stops.begin() + left);
    else break;
  }
}

// ------------------------------------------------------------------ analyze.solve_piece
// The speed over one piece (written into v[p0:p1]) and its stops (indices within the piece); `kept` gets the pauses
// found to be real stops (absolute indices).
inline void solvePiece(Ctx &c, int p0, int p1, bool endZero, const Spans &kin, const Spans &pz, double W, bool startKnown,
                       bool endFloor, Vec<Stop> &stops, Vec<KeptPause> &keptOut, bool haveH = false, double endHeight = 0,
                       bool *closedOut = nullptr, double *closedMiss = nullptr) {
  const Rules &R = *c.R;
  double dt = c.dt;
  int n = p1 - p0;
  Arr V0(n);
  {
    double s = 0;
    for (int i = 0; i < n; i++) { s += c.av[p0 + i]; V0[i] = (real)(s * dt); }
  }
  if (!startKnown && n * dt <= 3 * R.CLOSE_MAX) {
    double v0;
    if (endFloor) {
      double s = 0;
      for (int i = 0; i < n; i++) s += V0[i];
      v0 = -s / n;
    } else v0 = -(double)V0[n - 1];
    if (-R.V0_TOL <= v0 && v0 <= R.V0_MAX) {
      real add_ = (real)std::max(0.0, v0);
      for (int i = 0; i < n; i++) V0[i] += add_;
    }
  }
  DArr col;
  if (!kin.empty()) {   // analyze.knock_columns
    col.assign(n, 0.0);
    for (auto &k : kin)
      for (int i = k.first; i < k.second; i++) col[i - p0] = (double)c.jerk[i] * c.jerk[i] + 1e-9;
    double s = 0;
    for (int i = 0; i < n; i++) { s += col[i]; col[i] = s; }
    for (int i = 0; i < n; i++) col[i] /= s;
  }
  int kk = (int)(W / dt);
  real *vh = c.v.data() + p0;
  Vec<int> ta;
  if (n > kk && !(endZero && n * dt < R.TOUCH_REL * W)) {
    Arr dh(n), d(n);
    box2(V0.data(), n, kk, true, endZero, dh.data());
    d = dh;
    {   // EDGE
      Arr diff(n);
      for (int i = 0; i < n; i++) diff[i] = V0[i] - dh[i];
      turnarounds(diff.data(), n, R.TURN_V, ta);
      int a_ = std::min(n - 1, (ta.empty() ? 0 : ta[0]) + kk);
      int b_ = std::max(0, (ta.empty() ? n : ta.back()) - kk);
      if (b_ > a_) {
        for (int i = 0; i < a_; i++) d[i] = (real)((double)dh[a_] * i / a_);
        int m = n - b_;
        if (endZero) {
          for (int i = 0; i < m; i++) d[b_ + i] = (real)(dh[b_] + ((double)V0[n - 1] - dh[b_]) * (i + 1) / m);
        } else {
          int q = std::max(a_, b_ - kk);
          double sl = ((double)dh[b_] - dh[q]) / std::max(1, b_ - q);
          for (int i = 0; i < m; i++) d[b_ + i] = (real)(dh[b_] + sl * i);
        }
      }
    }
    for (int i = 0; i < n; i++) vh[i] = V0[i] - d[i];
  } else {
    Arr d(n);
    Vec<int> noObs;
    driftFit(V0.data(), n, noObs, endZero, col, std::max(kk, n), R, dt, d.data());
    for (int i = 0; i < n; i++) vh[i] = V0[i] - d[i];
  }
  if (closedOut) *closedOut = false;
  if (haveH && endZero && n > 2) {
    // v3.2: the last stretch of a set from a rack ends back on the hooks at the starting height: what the summed height
    // misses there (up to CLOSE_RACK_M) is drift, taken out as a slow change of speed zero at both ends
    double sv = 0, sh = 0;
    for (int i = 0; i < n; i++) { sv += vh[i]; sh += (double)(i + 1) * (n - 1 - i); }
    double miss = sv * dt - endHeight;
    if (fabs(miss) <= R.CLOSE_RACK_M) {
      double kf = miss / (sh * dt);
      for (int i = 0; i < n; i++) vh[i] = (real)(vh[i] - kf * (double)(i + 1) * (n - 1 - i));
      if (closedOut) *closedOut = true;
      if (closedMiss) *closedMiss = miss;
    }
  }
  stops.clear();
  turnarounds(vh, n, R.TURN_V, ta);
  for (int i : ta) stops.push_back(Stop{i, K_TURN});
  Spans pzr;
  for (auto &p : pz) pzr.push_back(Span(p.first - p0, p.second - p0));
  for (auto &p : pzr) stops.push_back(Stop{(p.first + p.second) / 2, K_PAUSE});
  std::sort(stops.begin(), stops.end(), stopLess);
  int K = (int)(R.KNOT_REL * W / dt);
  // (ITER = 0: one pass)
  // v3.2 (analyze LOO): each pause is judged on the speed with the drift fitted through every OTHER stop
  double restV = std::max(R.REST_V, R.REST_REL * percentile(vh, n, 95, true));
  Vec<KeptPause> kept;
  Arr vs(n), dd(pzr.empty() ? 0 : n);
  for (auto &p : pzr) {
    tick();   
    int a = p.first, b = p.second;
    Vec<int> obs;
    for (auto &s : stops) if (!(a <= s.i && s.i <= b)) obs.push_back(s.i);
    driftFit(V0.data(), n, obs, endZero, col, K, R, dt, dd.data());
    for (int i = 0; i < n; i++) dd[i] = V0[i] - dd[i];
    smooth1(dd.data(), n, std::max(3, (int)(0.1 / dt)), vs.data());
    for (auto &x : vs) x = fabsf(x);
    int bx = -1, by = -1;
    int i = a;
    while (i < b) {
      if (!(vs[i] < restV)) { i++; continue; }
      int s = i;
      while (i < b && vs[i] < restV) i++;
      if ((i - s) * dt >= 0.1 && (bx < 0 || i - s > by - bx)) bx = s, by = i;
    }
    if (bx >= 0) {
      if ((by - bx) >= 0.9 * (b - a)) kept.push_back(KeptPause{a, b, true});
      else kept.push_back(KeptPause{bx, by, false});
    }
  }
  Vec<Stop> nw;
  for (auto &k : kept) nw.push_back(Stop{(k.a + k.b) / 2, K_PAUSE});
  for (int i : ta) {
    bool inside = false;
    for (auto &k : kept) if (k.a - 1 <= i && i <= k.b + 1) { inside = true; break; }
    if (!inside) nw.push_back(Stop{i, K_TURN});
  }
  std::sort(nw.begin(), nw.end(), stopLess);
  wobbles(nw, vh, n, dt, R);
  for (auto &k : kept) {
    bool any = false;
    for (auto &s : nw) if (s.k == K_PAUSE && k.a <= s.i && s.i <= k.b) { any = true; break; }
    if (any) keptOut.push_back(KeptPause{p0 + k.a, p0 + k.b, k.whole});
  }
  stops.swap(nw);
}

// ------------------------------------------------------------------ analyze.build_pieces
struct Piece { int p0, p1; uint8_t k0, k1; Spans kin; };
inline void buildPieces(const Ctx &c, const Mask &hard, const Vec<uint8_t> &rattle, double W, Vec<Piece> &out) {
  const Rules &R = *c.R;
  double rate = 1.0 / c.dt;
  int adj = (int)(R.ADJ * rate);
  int n = c.n;
  out.clear();
  for (auto &sp : spansNot(hard)) {
    int s = sp.first, e = sp.second;
    if (s == 0 || e == n || s >= c.hi) continue;
    Vec<int> inside;
    for (int q = 0; q < (int)c.knocks.size(); q++)
      if (c.knocks[q].second > s && c.knocks[q].first < e) inside.push_back(q);
    bool shortP = (e - s) / rate < R.TOUCH_REL * W;
    if (shortP) {
      int cnt = 0;
      for (int q : inside) if (c.impact[q] && c.knocks[q].first - s >= adj) cnt++;
      if (cnt >= 2) shortP = false;
    }
    Spans cuts, keep;
    for (int q : inside) {
      int a = c.knocks[q].first, b = c.knocks[q].second;
      if (a - s < adj || e - b < adj || rattle[q] || shortP || !c.onFloor) keep.push_back(Span(std::max(a, s), std::min(b, e)));
      else cuts.push_back(Span(a, b));
    }
    struct Edge { int i; uint8_t k; };
    Vec<Edge> edges;
    edges.push_back(Edge{s, K_REST});
    for (auto &ct : cuts) { edges.push_back(Edge{ct.first, K_KNOCK}); edges.push_back(Edge{ct.second, K_AFTER}); }
    edges.push_back(Edge{e, K_REST});
    for (size_t q = 0; q + 1 < edges.size(); q++) {
      Piece p;
      p.p0 = edges[q].i; p.p1 = edges[q + 1].i; p.k0 = edges[q].k; p.k1 = edges[q + 1].k;
      for (auto &k : keep) if (k.first >= p.p0 && k.second <= p.p1) p.kin.push_back(k);
      out.push_back(p);
    }
  }
}

// ------------------------------------------------------------------ analyze.solve
inline void solve(Ctx &c, const Mask &hard, const Spans &pauses, double W, Vec<Seg> &segs, Vec<KeptPause> &kept) {
  const Rules &R = *c.R;
  int n = c.n;
  double dt = c.dt;
  Vec<uint8_t> rattle(c.knocks.size(), 0);
  Vec<Piece> pcs;
  Vec<Stop> stops;
  int lastHard = -1;
  {
    Spans hs = spans(hard.data(), 0, c.hi);
    if (hs.size() >= 2) lastHard = hs.back().first;
  }
  c.haveClosed = false;
  c.closed = 0;
  for (int round = 0; round < 4; round++) {
    tick();
    buildPieces(c, hard, rattle, W, pcs);
    c.v.assign(n, 0);
    segs.clear();
    kept.clear();
    for (auto &pc : pcs) {
      int p0 = pc.p0, p1 = pc.p1;
      tick();
      if (pc.k0 == K_KNOCK) {
        Seg x = {p0, p1, K_KNOCK, K_AFTER, true, 0.0, false, 0.0};
        segs.push_back(x);
        continue;
      }
      if (p1 - p0 < 3) continue;
      Spans pz;
      for (auto &p : pauses) if (p.first >= p0 && p.second <= p1) pz.push_back(p);
      bool endFloor = pc.k1 == K_KNOCK || c.floorRest[std::min(p1, n - 1)];
      Vec<KeptPause> kp;
      // v3.2: in a set from a rack no knock spoils the sum; its last stretch is closed onto the rack's height
      bool haveH = !c.onFloor && pc.k1 == K_REST && p1 == lastHard;
      double h = 0;
      if (haveH) { for (int i = 0; i < p0; i++) h += c.v[i]; h = -h * dt; }
      bool cl = false;
      double miss = 0;
      static const Spans noKnocks;
      solvePiece(c, p0, p1, pc.k1 == K_REST, c.onFloor ? pc.kin : noKnocks, pz, W, pc.k0 != K_AFTER, endFloor, stops, kp,
                 haveH, h, &cl, &miss);
      if (haveH) { c.haveClosed = cl; c.closed = miss; }
      if (!pz.empty()) kept.insert(kept.end(), kp.begin(), kp.end());
      struct Edge { int i; uint8_t k; };
      Vec<Edge> edges;
      edges.push_back(Edge{p0, pc.k0});
      for (auto &s : stops) edges.push_back(Edge{p0 + s.i, s.k});
      edges.push_back(Edge{p1, pc.k1});
      for (size_t q = 0; q + 1 < edges.size(); q++) {
        int a = edges[q].i, b = edges[q + 1].i;
        if (b <= a) continue;
        double sum = 0;
        for (int i = a; i < b; i++) sum += c.v[i];
        Seg x = {a, b, edges[q].k, edges[q + 1].k, false, sum * dt, false, 0.0};
        if (edges[q + 1].k == K_KNOCK) { x.hasArr = true; x.arrival = c.v[b - 1]; }
        segs.push_back(x);
      }
    }
    // a knock that did not turn the bar around, or one the bar arrived at going up, was a rattle
    Vec<uint8_t> nr(rattle);
    auto sgn = [](double x) { return x > 0 ? 1 : x < 0 ? -1 : 0; };
    for (int j = 0; j + 2 < (int)segs.size(); j++) {
      const Seg &a = segs[j], &kn = segs[j + 1], &b = segs[j + 2];
      if (!kn.inknock || a.k1 != K_KNOCK) continue;
      int kq = -1;
      for (int q = 0; q < (int)c.knocks.size(); q++) if (c.knocks[q].first == kn.s) { kq = q; break; }
      bool sameWay = sgn(a.d) == sgn(b.d) && std::min(fabs(a.d), fabs(b.d)) >= R.MERGE_M;
      bool up = (a.hasArr ? a.arrival : 0.0) > R.TURN_V * 5 && !(kq >= 0 && c.impact[kq]);
      if ((sameWay || up) && kq >= 0) nr[kq] = 1;
    }
    if (nr == rattle) break;
    rattle.swap(nr);
  }
}

// ------------------------------------------------------------------ analyze.first_up_from / pickup_stop
inline int pickupStop(const Ctx &c) {
  const Rules &R = *c.R;
  double dt = c.dt;
  Spans sp = spans(c.hard);
  if (sp.size() < 2) return -1;
  int s = sp[0].second, nxt = sp[1].first;
  if ((nxt - s) * dt < R.TOUCH_REL * R.WIN0) return -1;
  int len = nxt - s;
  Arr V(len);
  double acc_ = 0;
  for (int i = 0; i < len; i++) { acc_ += c.av[s + i]; V[i] = (real)(acc_ * dt); }
  int go = -1;
  for (int i = 0; i < len; i++) if (V[i] > R.PICK_GO) { go = i; break; }
  if (go < 0) return -1;
  for (int i = 0; i < go; i++) if (V[i] < -R.PICK_GO) return -1;
  double M = 0;
  int i = go;
  while (i < len) {
    if (V[i] > M) M = V[i];
    if (V[i] <= std::max(R.REST_V, R.STOP_REL * M)) break;
    i++;
  }
  if (i >= len) return -1;
  double thr = std::max(R.REST_V, R.STOP_REL * M);
  int j = i;
  while (j + 1 < len && V[j + 1] <= thr && V[j + 1] > 0) j++;
  int f1;
  if (j + 1 < len && V[j + 1] <= 0) f1 = j + 1;
  else {
    f1 = i;
    for (int q = i; q <= j; q++) if (V[q] < V[f1]) f1 = q;
  }
  int stop = s + f1;
  for (auto &k : c.knocks) if (s + go < k.first && k.first < stop) return -1;
  double sum = 0;
  for (int q = 0; q < f1; q++) sum += V[q];
  if (sum * dt < R.REP_MIN_M) return -1;
  return stop;
}

// ------------------------------------------------------------------ analyze.lift_end / floor_lift
inline bool liftEnd(const real *w, int n, const Rules &R, double dt, int &e, bool &held) {
  if (n <= 0) return false;
  int pk = 0;
  for (int i = 1; i < n; i++) if (w[i] > w[pk]) pk = i;
  if (w[pk] <= 2 * R.TURN_V) return false;
  double lim = std::max(R.REST_V, R.STOP_REL * (double)w[pk]);
  int i = -1;
  for (int q = pk; q < n; q++) if (w[q] <= lim) { i = q; break; }
  if (i < 0) return false;
  int hold = std::max(2, (int)(R.HOLD / dt));
  int lookN = std::min(n - i, (int)(R.HOLD_MAX / dt));
  const real *look = w + i;
  int j = lookN;
  bool anyZ = false;
  for (int q = 0; q < lookN; q++) if (look[q] <= 0) { j = q; anyZ = true; break; }
  for (int k = 0; k < std::max(0, j - hold); k++) {
    // seg = look[k:k+hold] (numpy clips at the end of look)
    int end = std::min(lookN, k + hold);
    double mx = look[k], mn = look[k];
    for (int q = k; q < end; q++) { if (look[q] > mx) mx = look[q]; if (look[q] < mn) mn = look[q]; }
    if (mx - mn < 0.02) { e = i + k; held = true; return true; }
  }
  if (anyZ) { e = i + j; held = false; return true; }
  e = i;
  held = true;
  return true;
}

enum Doubt : uint8_t {
  D_TOO_LONG = 1,       // the bar off the floor too long to be sure how fast it left it
  D_V0_UNKNOWN = 2,     // how fast it left the floor is not known
  D_NO_CONTACT = 4,     // no floor contact after it
  D_CLIPPED = 8,        // readings at the top of the range during the lift
  D_KNOCK = 16,         // a knock during the lift
  D_LOWERING = 32,      // lift and lowering differ
  D_TURN = 64,          // the stick turned on the bar as this lift began
};
struct FloorLift { int s, e, ms, me; double d, mean, peak, secs, v0; uint8_t doubts; bool haveC; int c; bool closureOrHeld; };

inline bool floorLift(const Ctx &c, int s, int cc, bool haveC, bool fromTouch, int ks, int held, FloorLift &out) {
  const Rules &R = *c.R;
  double dt = c.dt;
  int n = c.n;
  int gap = 0;
  if (fromTouch && ks >= 0) gap = s - ks;
  int lim = haveC ? cc - s : (int)(3.0 / dt);
  if (lim < 3) return false;
  int len = std::min(lim, n - s);
  if (len <= 0) return false;
  Arr V(len);
  double a = 0;
  for (int i = 0; i < len; i++) { a += c.av[s + i]; V[i] = (real)(a * dt); }
  out.v0 = 0;
  out.doubts = 0;
  out.closureOrHeld = false;
  if (fromTouch && held >= 0 && 2 < held - s && held - s <= lim) {
    double v0 = -(double)V[held - s - 1];
    if (-R.V0_TOL <= v0 && v0 <= R.V0_MAX) {
      out.v0 = std::max(0.0, v0);
      out.closureOrHeld = true;
      fromTouch = false;
    }
  }
  if (fromTouch) {
    if (haveC) {
      double sm = 0;
      for (int i = 0; i < len; i++) sm += V[i];
      double v0 = -sm / len;
      if (-R.V0_TOL <= v0 && v0 <= R.V0_MAX) {
        out.v0 = std::max(0.0, v0);
        out.closureOrHeld = true;
        if ((cc - s) * dt > R.CLOSE_MAX) out.doubts |= D_TOO_LONG;
      } else out.doubts |= D_V0_UNKNOWN;
    } else out.doubts |= D_NO_CONTACT;
  }
  Arr w(len);
  for (int i = 0; i < len; i++) w[i] = (real)(V[i] + out.v0);
  int e;
  bool hold;
  if (!liftEnd(w.data(), len, R, dt, e, hold)) return false;
  // the lift: w[:e], its leftover end speed taken out evenly at a hold; then the touch's own time in front
  Arr lift(gap + e);
  if (e > 0) {
    double we = w[e - 1];
    for (int i = 0; i < e; i++) lift[gap + i] = (real)(w[i] - (hold ? we * (i + 1) / e : 0.0));
  }
  if (gap) {
    int k5 = std::max(2, (int)(0.05 / dt));
    double a0 = len > k5 ? ((double)w[k5] - w[0]) / (k5 * dt) : 0.0;
    int ramp = a0 <= 0 ? gap : std::min(gap, std::max(1, (int)(out.v0 / a0 / dt)));
    for (int i = 0; i < gap - ramp; i++) lift[i] = 0;
    for (int i = 0; i < ramp; i++) lift[gap - ramp + i] = (real)(out.v0 * (i + 1) / (ramp + 1));
    s -= gap;
    e += gap;
  }
  if (e < 3) return false;
  int pk = 0;
  for (int i = 1; i < e; i++) if (lift[i] > lift[pk]) pk = i;
  double thr = std::max(0.02, R.MOVE_REL * (double)lift[pk]);
  int aa = pk, bb = pk;
  while (aa > 0 && lift[aa - 1] > thr) aa--;
  while (bb < e - 1 && lift[bb + 1] > thr) bb++;
  bb++;
  double secs = std::max(dt, (bb - aa) * dt);
  double sm = 0, sa = 0;
  for (int i = 0; i < e; i++) sm += lift[i];
  for (int i = aa; i < bb; i++) sa += lift[i];
  out.s = s;
  out.e = s + e;
  out.haveC = haveC;
  out.c = cc;
  out.d = sm * dt;
  out.ms = s + aa;
  out.me = s + bb;
  out.secs = secs;
  out.mean = sa * dt / secs;
  out.peak = lift[pk];
  for (int i = s + aa; i < s + bb; i++) if (c.clip[i]) { out.doubts |= D_CLIPPED; break; }
  return true;
}

// ------------------------------------------------------------------ analyze.group_moves
struct Move { Vec<int> parts; int main; int s, e; double d; bool up; uint8_t k0, k1; int ms, me; double secs, mean, peak; };
inline void groupMoves(const Ctx &c, const Vec<Seg> &segs, Vec<Move> &moves) {
  const Rules &R = *c.R;
  moves.clear();
  Vec<int> pending;
  for (int q = 0; q < (int)segs.size(); q++) {
    const Seg &x = segs[q];
    if (fabs(x.d) >= R.REP_MIN_M) {
      Move m;
      m.parts = pending;
      m.parts.push_back(q);
      m.main = q;
      pending.clear();
      moves.push_back(m);
    } else if (!moves.empty() && x.k0 != K_REST && segs[moves.back().parts.back()].e >= x.s - 2 &&
               segs[moves.back().parts.back()].k1 != K_REST) {
      moves.back().parts.push_back(q);
    } else pending.push_back(q);
  }
  for (auto &m : moves) {
    const Seg &x = segs[m.main];
    int sg = x.d > 0 ? 1 : -1;
    int len = x.e - x.s;
    const real *vv = c.v.data() + x.s;
    int pk = 0;
    for (int i = 1; i < len; i++) if (sg * vv[i] > sg * vv[pk]) pk = i;
    double thr = std::max(0.02, R.MOVE_REL * (double)(sg * vv[pk]));
    int a = pk, b = pk;
    while (a > 0 && sg * vv[a - 1] > thr) a--;
    while (b < len - 1 && sg * vv[b + 1] > thr) b++;
    b++;
    double secs = std::max(c.dt, (b - a) * c.dt);
    double sa = 0;
    for (int i = a; i < b; i++) sa += sg * vv[i];
    double d = 0;
    for (int q : m.parts) d += segs[q].d;
    m.s = segs[m.parts.front()].s;
    m.e = segs[m.parts.back()].e;
    m.d = d;
    m.up = x.d > 0;
    m.k0 = segs[m.parts.front()].k0;
    m.k1 = segs[m.parts.back()].k1;
    m.ms = x.s + a;
    m.me = x.s + b;
    m.secs = secs;
    m.mean = sa * c.dt / secs;
    m.peak = sg * vv[pk];
  }
}

// ------------------------------------------------------------------ analyze.runs_of (v3.2)
// Lifts (start, end) in order into runs: a run ends where the pause from one lift's end to the next one's start is more
// than RUN_GAP times the middle pause. out[i] = the run (0-based) of lift i; returns the number of runs.
inline int runsOf(const Vec<Span> &sp, const Rules &R, Vec<int> &out) {
  int m = (int)sp.size();
  out.assign(m, 0);
  if (m < 3) return m ? 1 : 0;
  DArr gaps;
  for (int i = 0; i + 1 < m; i++) gaps.push_back((double)(sp[i + 1].first - sp[i].second));
  DArr g2(gaps);
  double G = median(g2);
  int run = 0;
  for (int i = 0; i + 1 < m; i++) {
    if (G > 0 && gaps[i] > R.RUN_GAP * G) run++;
    out[i + 1] = run;
  }
  return run + 1;
}

}  // namespace detail

// ------------------------------------------------------------------ the whole of it (analyze.analyze + the_set)
inline bool analyze(const Input &in, const Rules &R, Result &res, LearnCap *cap = nullptr) {
  using namespace detail;
  res = Result();
  if (in.n < 2 || !(in.rate > 0) || in.n < in.rate) { res.error = "too short"; return false; }
  Ctx c;
  c.R = &R;
  c.n = (int)in.n;
  c.rate = in.rate;
  c.dt = 1.0 / in.rate;
  int n = c.n;
  double dt = c.dt;
  // 1. the readings (and the calibration, before anything else)
  c.acc.resize(n);
  c.g.resize(n);
  Arr3 &gyr = c.g;   // raw turning first; the bias comes off below
  for (int i = 0; i < n; i++) {
    const uint8_t *p = in.samples + (size_t)i * 12;
    int16_t r[6];
    for (int k = 0; k < 6; k++) r[k] = (int16_t)(p[2 * k] | p[2 * k + 1] << 8);
    double a[3] = {r[0] * in.accToMs2, r[1] * in.accToMs2, r[2] * in.accToMs2};
    if (in.haveCal) for (int k = 0; k < 3; k++) a[k] = (a[k] - in.calOffMs2[k]) / in.calScale[k];
    c.acc[i] = v3((real)a[0], (real)a[1], (real)a[2]);
    gyr[i] = v3((real)(r[3] * in.gyrToRads), (real)(r[4] * in.gyrToRads), (real)(r[5] * in.gyrToRads));
  }
  tick();
  // clipped readings (analyze.clipped): before the bias comes off, as analyze.py does
  {
    double fa = in.accRangeG ? in.accRangeG * 9.80665 : 32767 * in.accToMs2;
    double fg = in.gyrRangeDps ? in.gyrRangeDps * M_PI / 180.0 : 32767 * in.gyrToRads;
    c.clip.assign(n, 0);
    for (int i = 0; i < n; i++) {
      const V3 &a = c.acc[i], &g = gyr[i];
      c.clip[i] = fabs(a.x) >= R.CLIP_FRAC * fa || fabs(a.y) >= R.CLIP_FRAC * fa || fabs(a.z) >= R.CLIP_FRAC * fa ||
                  fabs(g.x) >= R.CLIP_FRAC * fg || fabs(g.y) >= R.CLIP_FRAC * fg || fabs(g.z) >= R.CLIP_FRAC * fg;
    }
  }
  double bias[3], prior[3] = {0, 0, 0};
  {
    static const double DEFAULT_BIAS[3] = {0, 0, 0};
    if (in.haveCal) gyroBias(gyr, dt, in.calGyrRads, bias);
    else {
      gyroBias(gyr, dt, DEFAULT_BIAS, bias);
    }
  }
  res.calUsed = in.haveCal;
  for (int i = 0; i < n; i++) c.g[i] = v3((real)(gyr[i].x - bias[0]), (real)(gyr[i].y - bias[1]), (real)(gyr[i].z - bias[2]));
  c.am.resize(n);
  for (int i = 0; i < n; i++) c.am[i] = norm(c.acc[i]);
  findKnocks(c);
  findRests(c);
  tick();
  calibrateG(c);
  upDirection(c);
  tick();
  {
    double m[3] = {0, 0, 0};
    if (c.haveCal0) {
      for (int i = c.cal0s; i < c.cal0e; i++) m[0] += c.U[i].x, m[1] += c.U[i].y, m[2] += c.U[i].z;
      for (int k = 0; k < 3; k++) m[k] /= (c.cal0e - c.cal0s);
    } else m[0] = c.U[0].x, m[1] = c.U[0].y, m[2] = c.U[0].z;
    double nm = sqrt(m[0] * m[0] + m[1] * m[1] + m[2] * m[2]);
    c.u0 = v3((real)(m[0] / nm), (real)(m[1] / nm), (real)(m[2] / nm));
  }
  int fall = findFall(c);
  c.hi = fall >= 0 ? fall : n;
  smoothNorm(c.g, std::max(3, (int)(0.25 * c.rate)), c.stillGyr);
  double o[3] = {0, 0, 0};
  if (R.OFFSET_PULL < 1e6) fitOffset(c, prior, o);
  Spans pauses;
  {
    // v3.2: the vertical acceleration with the first "up" (analyze.av0), whether the set started on the floor
    Arr av0(n);
    for (int i = 0; i < n; i++) av0[i] = (real)((double)dot(c.acc[i], c.U[i]) - c.g0);
    Spans sp0 = spans(c.rest0.data(), 0, c.hi);
    c.onFloor = sp0.size() >= 2 ? startsOnFloor(c, av0, sp0.front().second, sp0.back().first) : true;
    res.onFloor = c.onFloor;
    restKinds(c, pauses, av0);
  }
  // the impacts (analyze: a knock more than IMPACT from gravity)
  c.impact.assign(c.knocks.size(), 0);
  for (size_t q = 0; q < c.knocks.size(); q++) {
    double mx = 0;
    for (int i = c.knocks[q].first; i <= c.knocks[q].second && i < n; i++) mx = std::max(mx, fabs((double)c.am[i] - c.g0));
    c.impact[q] = mx > R.IMPACT;
  }
  refindUp(c);
  tick();
  c.av.resize(n);
  for (int i = 0; i < n; i++) {
    const V3 &U = c.U[i];
    double x = (double)dot(c.acc[i], U) - c.g0 -
               ((U.x - c.u0.x) * o[0] + (U.y - c.u0.y) * o[1] + (U.z - c.u0.z) * o[2]);
    c.av[i] = c.hard[i] ? 0 : (real)x;
  }
  c.floorRest = c.hard;
  if (cap) {   // learn.py physics(), the parts that need the readings themselves (only for a set with an exercise name)
    cap->rate = c.rate;
    cap->g0 = c.g0;
    cap->step = std::max(1, (int)nearbyint(c.rate / 25.0));   // learn.FS: 25 a second (Python's round: half to even)
    cap->fs = c.rate / cap->step;
    cap->upAcc.resize(n);
    if (cap->wantClosed) {   // closed.py _read: dot(acc, U) - g0 - (U - u0) . offset, at every reading
      cap->upClosed.resize(n);
      for (int i = 0; i < n; i++) {
        const V3 &U = c.U[i];
        cap->upClosed[i] = (float)((double)dot(c.acc[i], U) - c.g0 -
                                   ((U.x - c.u0.x) * o[0] + (U.y - c.u0.y) * o[1] + (U.z - c.u0.z) * o[2]));
      }
      cap->knocks.assign(c.knocks.begin(), c.knocks.end());
      cap->hi = c.hi;
    }
    Vec<float> x(n), y(n);
    int k = std::max(1, (int)(0.12 * c.rate));                // learn.LOWPASS_S
    int m = (n + cap->step - 1) / cap->step;
    cap->m = m;
    cap->lin.assign(3 * (size_t)m, 0.0);
    cap->ud.assign(3 * (size_t)m, 0.0);
    for (int i = 0; i < n; i++) {
      const V3 &U = c.U[i], &a = c.acc[i];
      double lx = (double)a.x - c.g0 * U.x, ly = (double)a.y - c.g0 * U.y, lz = (double)a.z - c.g0 * U.z;
      cap->upAcc[i] = (float)(lx * U.x + ly * U.y + lz * U.z);
    }
    auto box = [&](const float *in_, float *out, int kk) {   // learn.box: centred, the ends repeated
      int lo = kk / 2, hi = kk - 1 - kk / 2;
      double s = 0;
      for (int j = -lo; j <= hi; j++) s += in_[j < 0 ? 0 : j >= n ? n - 1 : j];
      for (int i = 0; i < n; i++) {
        out[i] = (float)(s / kk);
        int ad = i + hi + 1, dr = i - lo;
        s += in_[ad >= n ? n - 1 : ad] - in_[dr < 0 ? 0 : dr];
      }
    };
    for (int ax = 0; ax < 3; ax++) {
      for (int i = 0; i < n; i++) {
        const V3 &U = c.U[i], &a = c.acc[i];
        x[i] = (float)(ax == 0 ? (double)a.x - c.g0 * U.x : ax == 1 ? (double)a.y - c.g0 * U.y : (double)a.z - c.g0 * U.z);
      }
      box(x.data(), y.data(), k);
      box(y.data(), x.data(), k);
      for (int j = 0; j < m; j++) {
        int i = j * cap->step;
        cap->lin[3 * (size_t)j + ax] = x[i];
        cap->ud[3 * (size_t)j + ax] = ax == 0 ? c.U[i].x : ax == 1 ? c.U[i].y : c.U[i].z;
      }
      tick();
    }
    if (cap->stopAfterCap) { res.error = "stopped after the capture"; return false; }   // the timing test only (off)
  }
  // from here on only the vertical acceleration, the turning and "up" are used: the rest goes (memory)
  Arr3().swap(c.asm_);
  Arr3().swap(c.acc);
  Arr().swap(c.am);
  Arr().swap(c.stillGyr);
  int ps = pickupStop(c);
  if (ps >= 0) { c.hard[ps] = 1; if (ps + 1 < n) c.hard[ps + 1] = 1; }
  res.pickStop = ps;
  double W = R.WIN0;
  Vec<Seg> segs;
  Vec<KeptPause> kept;
  for (int it = 0; it < 4; it++) {
    solve(c, c.hard, pauses, W, segs, kept);
    // analyze.cycle
    double P = 0;
    {
      DArr durs;
      for (auto &x : segs) if (fabs(x.d) >= R.REP_MIN_M && !x.inknock) durs.push_back((x.e - x.s) * dt);
      if (durs.size() >= 4) P = 2 * median(durs);
    }
    double W1 = P ? std::min(R.WIN_MAX, std::max(R.WIN_MIN, R.WIN_REL * P)) : W;
    if (fabs(W1 / W - 1) < 0.1) break;
    W = W1;
  }
  if (!kept.empty()) {
    for (auto &k : kept) {
      if (k.whole) memset(c.hard.data() + k.a, 1, k.b - k.a);
      else { int m = (k.a + k.b) / 2; c.hard[m] = 1; if (m + 1 < n) c.hard[m + 1] = 1; }
    }
    for (int i = 0; i < n; i++) if (c.hard[i]) c.av[i] = 0;
    Spans none;
    Vec<KeptPause> k2;
    solve(c, c.hard, none, W, segs, k2);
  }
  if (ps >= 0)
    for (auto &x : segs) {
      if (x.s == ps || x.s == ps + 2) x.k0 = K_STOP;
      if (x.e == ps) x.k1 = K_STOP;
    }
  res.window = W;
  res.g0 = c.g0;
  res.haveClosed = c.haveClosed;
  res.closed = c.closed;
  tick();

  // ---------------------------------------------------------------- analyze.the_set
  if (fall >= 0) {
    res.fell = true;
    res.trust = T_FELL;
    res.ran = true;
    return true;
  }
  Vec<Seg> fs;   // the segments that are not inside a knock
  for (auto &x : segs) if (!x.inknock) fs.push_back(x);
  Vec<Move> mv;
  groupMoves(c, fs, mv);
  res.trust = T_GOOD;
  res.ran = true;
  if (mv.size() < 2) return true;   // fewer than two moves: no set found
  double L;
  {
    DArr later;
    for (size_t q = 1; q < mv.size(); q++) if (mv[q].up && fabs(mv[q].d) >= R.REP_MIN_M) later.push_back(fabs(mv[q].d));
    if (later.size() >= 2) L = median(later);
    else {
      DArr all;
      for (auto &m : mv) all.push_back(fabs(m.d));
      L = median(all);
    }
  }
  auto repSized = [&](const Move &m) { return fabs(fabs(m.d) / L - 1) <= R.SIZE_TOL; };
  auto big = [&](const Move &m) { return fabs(m.d) >= R.REP_REL * L; };
  int k = 0;
  {
    int ups = 0, fromRest = 0;
    for (auto &m : mv) if (m.up) { ups++; if (m.k0 == K_REST) fromRest++; }
    double paused = ups ? (double)fromRest / ups : 0;
    if (mv[0].up && !(repSized(mv[0]) && paused >= 0.5)) {
      k = 1;
      while (k < (int)mv.size() && !big(mv[k])) k++;
    }
  }
  // v3.2 (analyze SETUP): the series begins with the first run holding more than LEAD_REL times as many lifts as all
  // before it; the lifts before it are the set-up (the lift into position), not reps
  {
    Vec<int> lifts, runOf;
    Vec<Span> ls;
    for (int j = k; j < (int)mv.size(); j++) if (mv[j].up && big(mv[j])) { lifts.push_back(j); ls.push_back(Span(mv[j].ms, mv[j].me)); }
    int nr = runsOf(ls, R, runOf);
    Vec<int> cnt(nr, 0);
    for (int r_ : runOf) cnt[r_]++;
    int before = 0;
    for (int q = 1; q < nr; q++) {
      before += cnt[q - 1];
      if (cnt[q] > R.LEAD_REL * before) {
        int lastLead = -1;
        for (size_t i = 0; i < lifts.size(); i++) if (runOf[i] == q - 1) lastLead = lifts[i];
        int k1 = lastLead + 1;
        for (int j = k; j < k1; j++) if (mv[j].up) res.setupLifts++;
        k = k1;
        while (k < (int)mv.size() && !big(mv[k])) { if (mv[k].up) res.setupLifts++; k++; }
        break;
      }
    }
  }
  if (k >= (int)mv.size()) return true;
  int last = -1;
  for (int j = k; j < (int)mv.size(); j++) if (mv[j].up && repSized(mv[j])) last = j;
  if (last >= 0 && last + 1 < (int)mv.size() && !mv[last + 1].up && big(mv[last + 1]) && (k < (int)mv.size() && mv[k].up) &&
      repSized(mv[last + 1]))
    last++;
  if (last < 0) return true;   // no moves of a repeated size after the pick-up: no reps
  bool upFirst = mv[k].up;
  struct Rep {
    int moveIdx;
    double net, mean, peak, secs;
    int start, end;
    uint8_t doubts;
    bool rangeDoubt, partial, speedSure, haveFloor;
    int floorS;
    bool lowMeasured;
    double diff;
  };
  Vec<Rep> reps;
  for (int j = k; j <= last; j++) {
    const Move &m = mv[j];
    if (!m.up || !big(m)) continue;
    int low = -1;
    if (upFirst) { if (j + 1 <= last && !mv[j + 1].up) low = j + 1; }
    else if (j > k && !mv[j - 1].up) low = j - 1;
    Rep rep;
    rep.moveIdx = j;
    rep.net = m.d;
    if (!upFirst) {   // v3.2 (analyze TOP_END): a down-first lift ends at its top
      double d = 0;
      for (int q : m.parts) { d += fs[q].d; if (q == m.main) break; }
      rep.net = d;
    }
    rep.start = m.ms; rep.end = m.me; rep.secs = m.secs; rep.mean = m.mean; rep.peak = m.peak;
    rep.doubts = 0; rep.rangeDoubt = false; rep.partial = false; rep.speedSure = true; rep.haveFloor = false;
    rep.floorS = m.s; rep.lowMeasured = false; rep.diff = 0;
    bool fromFloor = m.k0 == K_AFTER || (m.k0 == K_REST && c.floorRest[std::max(0, m.s - 1)]);
    if (fromFloor && (m.k1 == K_TURN || m.k1 == K_PAUSE ||
                      (m.k0 == K_AFTER && m.k1 == K_REST && !c.floorRest[std::min(m.e, n - 1)]))) {
      // analyze.floor_contact: the next floor contact after the lift's top (none if the bar turned up first)
      int cc = -1;
      for (int q = m.main + 1; q < (int)fs.size(); q++) {
        if (fs[q].d > R.MERGE_M) break;
        if (fs[q].k1 == K_KNOCK || fs[q].k1 == K_REST) { cc = fs[q].e; break; }
      }
      int ks = -1;
      for (auto &kn : c.knocks) if (abs(kn.second - m.s) <= 2) { ks = kn.first; break; }
      int held = m.k1 == K_REST ? m.e : -1;
      if (cc < 0 && held >= 0) cc = held + (int)(3.0 / dt);
      bool haveC = cc >= 0;
      if (haveC && cc > n) cc = n;
      FloorLift fl;
      if (floorLift(c, m.s, cc, haveC, m.k0 == K_AFTER, ks, held, fl)) {
        rep.net = fl.d; rep.start = fl.ms; rep.end = fl.me; rep.secs = fl.secs; rep.mean = fl.mean; rep.peak = fl.peak;
        rep.haveFloor = true;
        rep.floorS = fl.s;
        rep.doubts |= fl.doubts;
      }
    }
    for (size_t q = 0; q < c.knocks.size(); q++) {
      int a = c.knocks[q].first;
      if (rep.start + (int)(0.15 / dt) < a && a < rep.end - (int)(0.05 / dt) && c.impact[q]) { rep.doubts |= D_KNOCK; break; }
    }
    if (!rep.haveFloor)
      for (int i = rep.start; i < rep.end; i++) if (c.clip[i]) { rep.doubts |= D_CLIPPED; break; }
    if (low >= 0) {
      const Move &lw = mv[low];
      bool floorLow = (lw.k1 == K_KNOCK || lw.k1 == K_REST) && (rep.haveFloor || lw.k1 == K_KNOCK);
      if (!floorLow) {
        rep.lowMeasured = true;
        double ld = fabs(lw.d);
        rep.diff = fabs(rep.net - ld) / ((rep.net + ld) / 2);
        if (rep.diff > R.LOWER_TOL) rep.doubts |= D_LOWERING;
      }
    }
    reps.push_back(rep);
  }
  // partial reps
  for (size_t q = 0; q < reps.size(); q++) {
    DArr others;
    for (size_t p = 0; p < reps.size(); p++) if (p != q) others.push_back(reps[p].net);
    bool unknown = reps[q].doubts & (D_V0_UNKNOWN | D_NO_CONTACT);
    reps[q].partial = others.size() >= 2 && !unknown && reps[q].net < (1 - R.PARTIAL) * median(others);
  }
  DArr fullNets;
  for (auto &x : reps) if (!x.partial) fullNets.push_back(x.net);
  if (!fullNets.empty()) {
    double med = median(fullNets);
    for (auto &x : reps) if (!x.partial && fabs(x.net / med - 1) > R.SPREAD_TOL) x.rangeDoubt = true;
  }
  for (auto &x : reps) x.speedSure = !x.doubts;
  {   // v3.2: the runs the reps fall into (reported; nothing counted differently)
    Vec<Span> rs;
    Vec<int> runOf;
    for (auto &x : reps) rs.push_back(Span(x.start, x.end));
    int nr = runsOf(rs, R, runOf);
    if (nr >= 2) {
      res.runs.assign(nr, 0);
      for (size_t q = 0; q < reps.size(); q++) if (!reps[q].partial) res.runs[runOf[q]]++;
    }
  }
  // the stick turning on the bar
  Vec<int> knockEnds;
  for (auto &x : segs) if (!x.inknock && x.k1 == K_KNOCK) knockEnds.push_back(x.e);
  Vec<Turn> turns = stickTurns(c, c.U, c.floorRest, knockEnds, false);
  res.turns = (int)turns.size();
  for (auto &t : turns) res.turnAt.push_back(t.i);
  int lastLift = reps.empty() ? -1 : reps.back().end;
  for (auto &t : turns)
    for (auto &x : reps) {
      int s0 = x.haveFloor ? x.floorS : mv[x.moveIdx].s;
      if (s0 - (int)(R.TURN_NEAR / dt) <= t.i && t.i <= x.end) { x.doubts |= D_TURN; x.speedSure = false; }
    }
  // the speeds a lifter uses
  int nFull = 0, nDoubt = 0, bestI = -1, lastI = -1;
  bool anySure = false;
  for (size_t q = 0; q < reps.size(); q++) {
    if (reps[q].partial) continue;
    nFull++;
    lastI = (int)q;
    if (!reps[q].speedSure) nDoubt++;
    else anySure = true;
  }
  for (size_t q = 0; q < reps.size(); q++) {
    if (reps[q].partial || (anySure && !reps[q].speedSure)) continue;
    if (bestI < 0 || reps[q].mean > reps[bestI].mean) bestI = (int)q;
  }
  for (size_t q = 0; q < reps.size(); q++) {
    Lift L_;
    L_.mean = (float)reps[q].mean; L_.peak = (float)reps[q].peak; L_.net = (float)reps[q].net; L_.secs = (float)reps[q].secs;
    L_.start = reps[q].start; L_.end = reps[q].end; L_.partial = reps[q].partial; L_.speedSure = reps[q].speedSure;
    res.lifts.push_back(L_);
  }
  res.full = nFull;
  res.partials = (int)reps.size() - nFull;
  if (nFull) {
    res.best = (float)reps[bestI].mean;
    res.last = (float)reps[lastI].mean;
    res.bestNo = bestI + 1;
    res.lastNo = lastI + 1;
    res.loss = (float)std::max(0.0, 1 - reps[lastI].mean / reps[bestI].mean);
    double sm = 0;
    int k2 = 0;
    for (auto &x : reps) if (!x.partial && (x.speedSure || !anySure)) sm += x.mean, k2++;
    res.meanSpeed = (float)(sm / k2);
  }
  bool turnedDuring = false;
  if (lastLift >= 0) for (auto &t : turns) if (t.i < lastLift) turnedDuring = true;
  if (turnedDuring) res.trust = T_TURNED;
  else if (in.entered && !reps.empty() && in.entered != nFull && in.entered != (int)reps.size()) res.trust = T_COUNT;
  else if (nFull && (nDoubt >= R.SPEED_DOUBT * nFull || !reps[bestI].speedSure || !reps[lastI].speedSure))
    res.trust = T_SPEEDS;
  return true;
}

// The readings and the header's facts from a whole recording file (any version) in memory. useHeaderCal: take the
// calibration the header carries (version 2 and later). False: the file is not one.
inline bool inputFromFile(const uint8_t *file, size_t len, Input &in, bool useHeaderCal = true) {
  if (len < sizeof(lf::LiftHeader) || memcmp(file, "LFT1", 4)) return false;
  lf::LiftHeader h;
  memcpy(&h, file, sizeof h);
  if (h.headerBytes < sizeof(lf::LiftHeader) || (size_t)h.headerBytes + (size_t)h.samples * 12 > len) return false;
  in = Input();
  in.samples = file + h.headerBytes;
  in.n = h.samples;
  in.rate = h.measuredHz > 0 ? (double)h.measuredHz : (double)h.nominalHz;
  in.accToMs2 = h.accToMs2;
  in.gyrToRads = h.gyrToRads;
  in.accRangeG = h.accRangeG;
  in.gyrRangeDps = h.gyrRangeDps;
  in.entered = h.reps;
  lc::CalRec cr;
  memcpy(&cr, h.cal, sizeof cr);
  if (useHeaderCal && lc::recValid(cr)) {
    in.haveCal = true;
    for (int k = 0; k < 3; k++) {
      in.calOffMs2[k] = cr.offCmg[k] / 100.0 / 1000.0 * lc::G;
      in.calScale[k] = lc::recScale(cr, k);
      in.calGyrRads[k] = lc::recGyrDps(cr, k) * M_PI / 180.0;
    }
  }
  return true;
}

}  // namespace lm
