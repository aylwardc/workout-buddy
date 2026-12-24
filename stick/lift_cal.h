// lift_cal.h: the Lift app's "Calibrate" step, the parts that need no hardware (host-tested by
// hosttest/test_liftcal.cpp, as lift_fifo.h and door_sign.h are).
//
// WHY: the accelerometer reads gravity a little too big or too small depending on which way up the stick is

// reading when there is nothing to read) and a scale (how big one g reads). Laid dead still six different ways
// up, the corrected acceleration must be exactly one standard gravity every time: that gives six equations for
// the six unknowns (three offsets, three scales), solved here on the stick (no network needed at a gym).
//
// THE MODEL (the same as lift/synth.py's made-up chip): reading = true * scale + offset, per axis, in m/s^2 of
// the chip's own axes; so true = (reading - offset) / scale. The analysis on service applies it to every
// reading; the recordings themselves stay raw.
//
// Three parts:
//   Still   decides when the stick has lain dead still for 3 s and gives the mean of those seconds (a "pose");
//   fit()   finds the offsets and scales from six poses and refuses a bad set;
//   CalRec  the 32 bytes kept in the settings store and carried in each recording's header (version 2).
#pragma once
#include <stdint.h>
#include <string.h>
#include <math.h>

namespace lc {

const double G = 9.80665;          // standard gravity, m/s^2
const int POSES = 6;

// ------------------------------------------------------------------ dead still for 3 s
// Readings are taken in blocks of 0.25 s (50 at 200 a second); a block is QUIET when, on every axis, the
// readings scatter little and the stick is hardly turning; the stick is STILL when the last 12 blocks (3 s) are
// all quiet and their means agree (nothing drifting slowly: a stick rolling or sliding on the table).
// The numbers, from this chip's own noise (measured 2026-12-02, the stick lying on the desk):
//   accelerometer noise 1.1 to 1.4 mg per axis per reading -> a block's spread must be under 4 mg (about three
//     times the noise; a stick held in the hand trembles by 10 to 50 mg);
//   the block means over the 3 s may differ by at most 4 mg per axis (a block's mean is good to about 0.2 mg, so
//     this is far above noise; 4 mg is the stick tilting by a quarter of a degree);
//   gyroscope noise 0.08 to 0.09 deg/s per reading, its bias up to 0.33 deg/s -> a block's spread under 0.5 deg/s,
//     its mean under 1.5 deg/s on every axis, and the block means within 0.3 deg/s of each other.
// The lift maths' "rest" is far looser (30 mg and 11 deg/s): that is a bar in the hands; this is a table.
const int BLOCK = 50;
const int BLOCKS = 12;
const double ACC_SD_MG = 4.0;
const double ACC_DRIFT_MG = 4.0;
const double GYR_SD_DPS = 0.5;
const double GYR_MEAN_DPS = 1.5;
const double GYR_DRIFT_DPS = 0.3;
const double MIN_APART_DEG = 40.0;   // a new pose must point at least this far from every pose already taken

struct Pose {
  double a[3];   // acceleration, m/s^2, the chip's axes, as read (not corrected)
  double g[3];   // turning, deg/s, as read (its mean is the gyroscope's bias: the stick is still)
  int n;         // readings averaged
};

enum StillState : uint8_t { MOVING = 0, SETTLING = 1, STILL = 2 };

class Still {
 public:
  void reset() {
    memset(this, 0, sizeof *this);
  }
  // One reading: acceleration in m/s^2, turning in deg/s.
  void feed(const double a[3], const double g[3]) {
    for (int k = 0; k < 3; k++) {
      cur.sa[k] += a[k]; cur.qa[k] += a[k] * a[k];
      cur.sg[k] += g[k]; cur.qg[k] += g[k] * g[k];
    }
    if (++cur.n < BLOCK) return;
    ring[head] = cur;
    head = (head + 1) % BLOCKS;
    memset(&cur, 0, sizeof cur);
    if (quietBlock(ring[(head + BLOCKS - 1) % BLOCKS])) {
      if (run < BLOCKS) run++;
      if (!steady(run)) run = 1;   // drifting: start the 3 s again from this block
    } else run = 0;
    blocks++;
  }
  StillState state() const { return run >= BLOCKS ? STILL : run > 0 ? SETTLING : MOVING; }
  double seconds() const { return run * (BLOCK / 200.0); }   // how long it has been still (at 200 a second)
  unsigned long blocksSeen() const { return blocks; }
  // The mean of the last 3 s (call when state() == STILL).
  Pose take() const {
    Pose p;
    memset(&p, 0, sizeof p);
    for (int b = 0; b < BLOCKS; b++)
      for (int k = 0; k < 3; k++) { p.a[k] += ring[b].sa[k]; p.g[k] += ring[b].sg[k]; }
    p.n = BLOCKS * BLOCK;
    for (int k = 0; k < 3; k++) { p.a[k] /= p.n; p.g[k] /= p.n; }
    return p;
  }

 private:
  struct Block { double sa[3], qa[3], sg[3], qg[3]; int n; };
  Block ring[BLOCKS];
  Block cur;
  int head;
  int run;                // quiet blocks in a row that agree with each other (up to BLOCKS)
  unsigned long blocks;

  static double sd(double s, double q, int n) {
    double m = s / n, v = q / n - m * m;
    return v > 0 ? sqrt(v) : 0;
  }
  static bool quietBlock(const Block &b) {
    for (int k = 0; k < 3; k++) {
      if (sd(b.sa[k], b.qa[k], b.n) * 1000.0 / G > ACC_SD_MG) return false;
      if (sd(b.sg[k], b.qg[k], b.n) > GYR_SD_DPS) return false;
      if (fabs(b.sg[k] / b.n) > GYR_MEAN_DPS) return false;
    }
    return true;
  }
  // The last `k` blocks' means agree (nothing drifting).
  bool steady(int k) const {
    for (int ax = 0; ax < 3; ax++) {
      double lo = 1e9, hi = -1e9, glo = 1e9, ghi = -1e9;
      for (int j = 0; j < k; j++) {
        const Block &b = ring[(head + BLOCKS - 1 - j) % BLOCKS];
        double m = b.sa[ax] / b.n, gm = b.sg[ax] / b.n;
        if (m < lo) lo = m;
        if (m > hi) hi = m;
        if (gm < glo) glo = gm;
        if (gm > ghi) ghi = gm;
      }
      if ((hi - lo) * 1000.0 / G > ACC_DRIFT_MG || ghi - glo > GYR_DRIFT_DPS) return false;
    }
    return true;
  }
};

inline double angleDeg(const double a[3], const double b[3]) {
  double d = 0, na = 0, nb = 0;
  for (int k = 0; k < 3; k++) { d += a[k] * b[k]; na += a[k] * a[k]; nb += b[k] * b[k]; }
  if (na <= 0 || nb <= 0) return 0;
  double c = d / sqrt(na * nb);
  if (c > 1) c = 1;
  if (c < -1) c = -1;
  return acos(c) * 180.0 / M_PI;
}
// True when `p` points at least MIN_APART_DEG away from each of the n poses already taken.
inline bool farEnough(const Pose *taken, int n, const Pose &p) {
  for (int i = 0; i < n; i++)
    if (angleDeg(taken[i].a, p.a) < MIN_APART_DEG) return false;
  return true;
}

// ------------------------------------------------------------------ the fit
// Refusals, and why each limit has its value:
//   SPAN: for each of the six directions (+x -x +y -y +z -z of the chip) some pose must point within 60 degrees
//     of it (gravity's share on that axis at least a half). An offset and a scale on one axis can only be told
//     apart when that axis has been seen both ways round.
//   PREDICTED ERROR: from the poses' geometry alone, how much a 1 mg error in each pose's reading would move the
//     answer (the fit's own sensitivity); refused when an offset would move by more than 3 mg or a scale by more
//     than 0.3 %. 1 mg is generous: a 3 s mean of this chip's readings is good to about 0.2 mg. This catches poses
//     that pass the SPAN test but lean too much the same way.
//   LEFTOVER: after the fit, the corrected size of gravity in each pose may differ from 9.80665 m/s^2 by at most
//     3 mg (the poses' means are good to about 0.2 to 0.5 mg). NOTE: with exactly six poses and six unknowns
//     the fit normally passes through every pose exactly (leftover about 0), so this only catches six poses that
//     no offsets and scales can explain at all (the search does not settle). The guard against movement is the
//     3 s stillness test above, before a pose is taken.
//   RANGE: an offset over 50 mg (the BMI270 data sheet gives +-20 mg for a soldered part over its life; 2.5 times
//     that allows for the stick's own mounting) or a scale more than 2 % from 1 (data sheet: +-0.4 %; this stick
//     reads gravity 0.46 % small) is not this chip: something went wrong.
const double SPAN_SHARE = 0.5;
const double POSE_ERR_MG = 1.0;
const double SD_OFF_MG = 3.0;
const double SD_SCALE = 0.003;
const double LEFTOVER_MG = 3.0;
const double MAX_OFF_MG = 50.0;
const double MAX_SCALE_DEV = 0.02;

enum Verdict : uint8_t { FIT_OK = 0, FIT_TOO_ALIKE = 1, FIT_MOVED = 2, FIT_ODD = 3, FIT_TOO_FEW = 4 };
inline const char *verdictWords(Verdict v) {
  switch (v) {
    case FIT_OK: return "good";
    case FIT_TOO_ALIKE: return "poses too alike";
    case FIT_MOVED: return "it moved";
    case FIT_ODD: return "odd result";
    default: return "too few poses";
  }
}

struct Cal {
  double off[3];      // m/s^2
  double scale[3];    // reading per true value (1 = right)
  double gyr[3];      // deg/s: the gyroscope's bias (mean over the poses)
  double leftoverMg;  // the largest |corrected gravity - 1 g| over the poses
  double sdOffMg[3];  // the predicted error of each offset (1 mg per pose)
  double sdScale[3];  // and of each scale
  int iterations;
  double maxOffMg() const {
    double m = 0;
    for (int k = 0; k < 3; k++) m = fmax(m, fabs(off[k]) * 1000.0 / G);
    return m;
  }
};

// Solves the n x n system A x = b in place (partial pivoting). False when singular.
inline bool solve(double A[6][6], double b[6], int n) {
  for (int c = 0; c < n; c++) {
    int p = c;
    for (int r = c + 1; r < n; r++)
      if (fabs(A[r][c]) > fabs(A[p][c])) p = r;
    if (fabs(A[p][c]) < 1e-15) return false;
    if (p != c) {
      for (int k = 0; k < n; k++) { double t = A[c][k]; A[c][k] = A[p][k]; A[p][k] = t; }
      double t = b[c]; b[c] = b[p]; b[p] = t;
    }
    for (int r = c + 1; r < n; r++) {
      double f = A[r][c] / A[c][c];
      for (int k = c; k < n; k++) A[r][k] -= f * A[c][k];
      b[r] -= f * b[c];
    }
  }
  for (int c = n - 1; c >= 0; c--) {
    double s = b[c];
    for (int k = c + 1; k < n; k++) s -= A[c][k] * b[k];
    b[c] = s / A[c][c];
  }
  return true;
}

// Residuals r_i = |(a_i - o) / s| - 1 (in g) and their derivatives J_i = d r_i / d (o1 o2 o3 s1 s2 s3), with a in g.
inline void resid(const double (*a)[3], int n, const double o[3], const double s[3], double *r, double (*J)[6]) {
  for (int i = 0; i < n; i++) {
    double c[3], m = 0;
    for (int k = 0; k < 3; k++) { c[k] = (a[i][k] - o[k]) / s[k]; m += c[k] * c[k]; }
    m = sqrt(m);
    r[i] = m - 1;
    for (int k = 0; k < 3; k++) {
      J[i][k] = -(c[k] / s[k]) / m;
      J[i][3 + k] = -(c[k] * c[k] / s[k]) / m;
    }
  }
}

// The predicted error of each unknown (1 mg on each pose), from the derivatives: sd = POSE_ERR * sqrt(diag((J'J)^-1)).
inline bool predicted(const double (*J)[6], int n, double sd[6]) {
  double JTJ[6][6];
  for (int p = 0; p < 6; p++)
    for (int q = 0; q < 6; q++) {
      double s = 0;
      for (int i = 0; i < n; i++) s += J[i][p] * J[i][q];
      JTJ[p][q] = s;
    }
  for (int p = 0; p < 6; p++) {
    double A[6][6], e[6] = {0, 0, 0, 0, 0, 0};
    memcpy(A, JTJ, sizeof A);
    e[p] = 1;
    if (!solve(A, e, 6)) return false;
    if (!(e[p] >= 0)) return false;
    sd[p] = POSE_ERR_MG / 1000.0 * sqrt(e[p]);   // in g (offsets) and as a fraction (scales)
  }
  return true;
}

const int MAX_FIT_POSES = 24;

// Finds the offsets and scales from n poses (6 normally; more are allowed). FIT_OK fills `c`; a refusal leaves
// what it could work out in `c` (for the report).
inline Verdict fit(const Pose *p, int n, Cal &c) {
  memset(&c, 0, sizeof c);
  for (int k = 0; k < 3; k++) c.scale[k] = 1;
  if (n < POSES || n > MAX_FIT_POSES) return FIT_TOO_FEW;
  double a[MAX_FIT_POSES][3];
  for (int i = 0; i < n; i++)
    for (int k = 0; k < 3; k++) {
      a[i][k] = p[i].a[k] / G;
      c.gyr[k] += p[i].g[k] / n;
    }
  // SPAN: every direction seen
  for (int k = 0; k < 3; k++)
    for (int sgn = -1; sgn <= 1; sgn += 2) {
      bool seen = false;
      for (int i = 0; i < n && !seen; i++) {
        double m = sqrt(a[i][0] * a[i][0] + a[i][1] * a[i][1] + a[i][2] * a[i][2]);
        if (m > 0 && sgn * a[i][k] / m >= SPAN_SHARE) seen = true;
      }
      if (!seen) return FIT_TOO_ALIKE;
    }
  // Gauss-Newton with a little damping (Levenberg-Marquardt), from offsets 0 and scales 1.
  double o[3] = {0, 0, 0}, s[3] = {1, 1, 1};
  double r[MAX_FIT_POSES], J[MAX_FIT_POSES][6];
  double lam = 1e-6;
  bool settled = false;
  auto cost = [&](const double *oo, const double *ss) {
    double rr[MAX_FIT_POSES], JJ[MAX_FIT_POSES][6], q = 0;
    resid(a, n, oo, ss, rr, JJ);
    for (int i = 0; i < n; i++) q += rr[i] * rr[i];
    return q;
  };
  for (int it = 0; it < 100; it++) {
    c.iterations = it + 1;
    resid(a, n, o, s, r, J);
    double q0 = 0;
    for (int i = 0; i < n; i++) q0 += r[i] * r[i];
    double A[6][6], b[6];
    for (int pp = 0; pp < 6; pp++) {
      b[pp] = 0;
      for (int i = 0; i < n; i++) b[pp] -= J[i][pp] * r[i];
      for (int qq = 0; qq < 6; qq++) {
        double v = 0;
        for (int i = 0; i < n; i++) v += J[i][pp] * J[i][qq];
        A[pp][qq] = v;
      }
    }
    bool stepped = false;
    for (int tries = 0; tries < 12 && !stepped; tries++) {
      double M[6][6], d[6];
      memcpy(M, A, sizeof M);
      memcpy(d, b, sizeof d);
      for (int pp = 0; pp < 6; pp++) M[pp][pp] += lam * (A[pp][pp] > 0 ? A[pp][pp] : 1);
      if (!solve(M, d, 6)) { lam *= 10; continue; }
      double o2[3], s2[3], big = 0;
      for (int k = 0; k < 3; k++) {
        o2[k] = o[k] + d[k];
        s2[k] = s[k] + d[3 + k];
        if (s2[k] < 0.5) s2[k] = 0.5;   // a scale cannot be anywhere near this; keeps the search sane
        big = fmax(big, fmax(fabs(d[k]), fabs(d[3 + k])));
      }
      double q1 = cost(o2, s2);
      if (q1 <= q0) {
        memcpy(o, o2, sizeof o);
        memcpy(s, s2, sizeof s);
        lam = fmax(lam / 10, 1e-12);
        stepped = true;
        if (big < 1e-10) settled = true;
      } else lam *= 10;
    }
    if (!stepped || settled) { settled = settled || !stepped; break; }
  }
  resid(a, n, o, s, r, J);
  double sd[6];
  bool sdOk = predicted(J, n, sd);
  for (int k = 0; k < 3; k++) {
    c.off[k] = o[k] * G;
    c.scale[k] = s[k];
    if (sdOk) { c.sdOffMg[k] = sd[k] * 1000.0; c.sdScale[k] = sd[3 + k]; }
  }
  for (int i = 0; i < n; i++) c.leftoverMg = fmax(c.leftoverMg, fabs(r[i]) * 1000.0);
  if (!sdOk) return FIT_TOO_ALIKE;
  for (int k = 0; k < 3; k++)
    if (c.sdOffMg[k] > SD_OFF_MG || c.sdScale[k] > SD_SCALE) return FIT_TOO_ALIKE;
  if (!settled || c.leftoverMg > LEFTOVER_MG) return FIT_MOVED;
  for (int k = 0; k < 3; k++)
    if (fabs(c.off[k]) * 1000.0 / G > MAX_OFF_MG || fabs(c.scale[k] - 1) > MAX_SCALE_DEV) return FIT_ODD;
  return FIT_OK;
}

// ------------------------------------------------------------------ kept and carried: 32 bytes
// In the settings store ("lift" / "cal") and at offset 96 of a version-2 recording's header (lift_fifo.h).
// All little-endian. present = 0: no calibration (and a version-1 file's 32 zero bytes read the same way).
#pragma pack(push, 1)
struct CalRec {
  uint8_t present;      // 1 = a calibration
  uint8_t poses;        // how many poses it came from
  int16_t offCmg[3];    // offsets, hundredths of a milli-g (0.01 mg = 0.0000980665 m/s^2)
  int16_t scale1e5[3];  // (scale - 1) in units of 0.00001
  int16_t gyrMdps[3];   // gyroscope bias, thousandths of a degree a second
  uint32_t when;        // when it was made, seconds since 1970 UTC (0 = the stick's clock was not set)
  int16_t tempC100;     // the motion chip's temperature then, hundredths of a degree C (-32768 = unknown)
  uint16_t leftoverCmg; // the fit's leftover, hundredths of a milli-g
  uint8_t accRangeG;    // the accelerometer range it was made at (16)
  uint8_t spare[3];
};
#pragma pack(pop)
static_assert(sizeof(CalRec) == 32, "the calibration record must be 32 bytes (the header's reserved room)");

inline int16_t clip16(double v) { return (int16_t)(v > 32767 ? 32767 : v < -32768 ? -32768 : lround(v)); }

inline CalRec toRec(const Cal &c, int poses, uint32_t when, int16_t tempC100, uint8_t rangeG) {
  CalRec r;
  memset(&r, 0, sizeof r);
  r.present = 1;
  r.poses = (uint8_t)poses;
  for (int k = 0; k < 3; k++) {
    r.offCmg[k] = clip16(c.off[k] / G * 1000.0 * 100.0);
    r.scale1e5[k] = clip16((c.scale[k] - 1) * 1e5);
    r.gyrMdps[k] = clip16(c.gyr[k] * 1000.0);
  }
  r.when = when;
  r.tempC100 = tempC100;
  double lo = c.leftoverMg * 100.0;
  r.leftoverCmg = (uint16_t)(lo > 65535 ? 65535 : lo < 0 ? 0 : lround(lo));
  r.accRangeG = rangeG;
  return r;
}
inline double recOffMs2(const CalRec &r, int k) { return r.offCmg[k] / 100.0 / 1000.0 * G; }
inline double recScale(const CalRec &r, int k) { return 1 + r.scale1e5[k] * 1e-5; }
inline double recGyrDps(const CalRec &r, int k) { return r.gyrMdps[k] / 1000.0; }
inline bool recValid(const CalRec &r) { return r.present == 1 && r.poses >= POSES; }

}  // namespace lc
