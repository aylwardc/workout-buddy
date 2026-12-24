// lift_learn.h: the Lift app counts a set with its exercise's LEARNED profile (2026-12-04, phase B,

// (physics, ncc_scan / scan, peaks, detections, fit_q, count, cycle_bounds, measure_cycle, apply_profile, confidence,
// general_words with judge / block_score / contrast), rule for rule and with the same names. What is left out: the
// learner's search (choose_reading, best_fits, readings, make_profile): profiles are learned on service from the
// labelled sets and sent to the stick.
//
// Nothing here is about one exercise or one person. Everything that is, is in the profile (data learned from that
// person's own labelled sets); a set of an exercise with no profile is counted by the general maths (lift_maths.h,
// v3.2) and said to be "not learned yet". The constants below are facts about people moving weights, said beside each.
//
// THE PROFILE ON THE WIRE AND ON THE STICK (struct ProfileWire, little-endian, 184 bytes): self-describing (a magic,
// a version byte, its length, a check), so a later stick program, a phone, or a stick with no home server can carry
// the same bytes. Exact: every number is either a double (8 bytes) or an integer in the steps learn.py rounds to
// (the shape's 32 points in steps of 0.0001, as learn.py writes them), so the stick counts with exactly the numbers
// service counts with. Units: metres and seconds only.
#pragma once
#include "lift_maths.h"

namespace lm {

static const int PROFILE_N = 32;   // learn.TEMPLATE_N: points in a cycle's shape

#pragma pack(push, 1)
struct ProfileWire {
  char magic[4];          // "LPF1"
  uint8_t version;        // 1
  uint8_t flags;          // bit 0: in use (service sends only those; a stick ignores one without it)
  uint16_t bytes;         // 184 (sizeof this)
  uint32_t learnedAt;     // when service learned it (seconds since 1970): a newer one replaces an older one
  uint32_t check;         // CRC-32 (zlib's) of all 184 bytes with this field set to 0
  char name[40];          // the exercise's name as the person writes it, zero-padded (UTF-8)
  int8_t sign;            // 1: the cycle is anchored on the lift; -1: on the lowering
  uint8_t nSets;          // the labelled sets it rests on
  uint8_t leadN, putN;    // a learned lead-in / put-down: up to this many moves (0: none)
  double T;               // s: the cycle's length (learn.py rounds it to 0.001)
  double swingMid;        // m/s: the middle swing of speed over a cycle
  double rangeMid;        // m: the middle distance of a cycle's centre move
  double spacingMid;      // s: the middle time from one rep to the next
  double fitMin;          // the fit a cycle needs to be counted (0 to 1; learn.py rounds it down to 0.0001)
  double leadGap, putGap; // how far apart a lead-in / put-down stands, in spacings
  int16_t shape[PROFILE_N];   // the average cycle, zero mean and unit length, in steps of 0.0001
  uint8_t spare[4];
};
#pragma pack(pop)
static_assert(sizeof(ProfileWire) == 184, "a Lift profile is 184 bytes on the wire (service writes them)");

inline uint32_t crc32(const uint8_t *p, size_t n) {   // zlib's CRC-32 (Python: zlib.crc32)
  uint32_t c = 0xFFFFFFFFu;
  for (size_t i = 0; i < n; i++) {
    c ^= p[i];
    for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1)));
  }
  return ~c;
}
// A profile's bytes are whole and sound: magic, version, length, check, and numbers a count can use.
inline bool profileValid(const ProfileWire &p) {
  if (memcmp(p.magic, "LPF1", 4) || p.version != 1 || p.bytes != sizeof(ProfileWire)) return false;
  ProfileWire q = p;
  q.check = 0;
  if (crc32((const uint8_t *)&q, sizeof q) != p.check) return false;
  if (!(p.sign == 1 || p.sign == -1) || !p.nSets) return false;
  if (!(p.T >= 0.3 && p.T <= 12) || !(p.swingMid > 0 && p.swingMid < 50) || !(p.rangeMid > 0 && p.rangeMid < 5) ||
      !(p.spacingMid > 0 && p.spacingMid < 60) || !(p.fitMin > -1 && p.fitMin < 1.5) || !(p.leadGap >= 0 && p.leadGap < 100) ||
      !(p.putGap >= 0 && p.putGap < 100))
    return false;
  return memchr(p.name, 0, sizeof p.name) != nullptr;
}

// learn.key: an exercise name as a key: lower case, letters and digits, words joined by '-', at most 60. Two spellings
// that differ only in case, spaces or signs are one exercise. (Only ASCII letters and digits count, as in learn.py.)
inline void exerciseKey(const char *name, char *out, size_t outLen) {
  size_t k = 0;
  bool inWord = false, any = false;
  for (const char *p = name; *p && k + 1 < outLen && k < 60; p++) {
    char ch = *p;
    if (ch >= 'A' && ch <= 'Z') ch = ch - 'A' + 'a';
    bool w = (ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9');
    if (w) {
      if (!inWord && any) { out[k++] = '-'; if (k + 1 >= outLen || k >= 60) break; }
      out[k++] = ch;
      inWord = any = true;
    } else inWord = false;
  }
  if (k && out[k - 1] == '-') k--;
  out[k] = 0;
}

// ------------------------------------------------------------------ the pattern layer's constants (learn.py)
// FS 25 a second: a rep's shape has nothing faster than about 3 cycles a second in it (in lift_maths.h, LearnCap).
// LOWPASS_S 0.12 s, averaged twice before going to 25 a second: removes the rattle of a magnet or a loose clip, which is
//   faster than any human move (in lift_maths.h).
static const double TAU_V = 2.0;        // s: the speed is summed with this slow leak, so a sensor's offset cannot build up
                                        // without end; a 6 s rep cycle (a slow grind) keeps 90 % of its size through it
static const double DIR_MAX_DEG = 45;   // the motion's own main direction is used in place of "up" when it lies more than
                                        // this from up (a swing on an arc, a stick in a pocket or on a wrist): halfway
                                        // between vertical and horizontal, where neither reading is the better one
static const double EVENT_GAP = 0.35;   // s: two lifts' top speeds are never closer than this (a brisk rep cycle is 1.5 s)
static const double RUN_GAP2 = 2.0;     // learn.RUN_GAP: a spacing over twice the middle one ends a run (a pause the length
                                        // of a whole missed cycle: changing legs or hands, a breath)
static const double T_MIN = 0.8, T_MAX = 8.0;   // s: a rep cycle is between these (a fast swing; a slow, paused grind)
static const double STRETCH[7] = {0.6, 0.75, 0.9, 1.0, 1.15, 1.35, 1.6};
                                        // how much faster or slower than the learned cycle a rep may be: a grinding last
                                        // rep takes up to 1.6 times as long, a fresh one 0.6 times
static const double FIT_FLOOR = 0.3;    // a place is looked at as a cycle only where its shape correlates at least this much
                                        // (about a tenth of the shape's variance in common: chance, for any shape)
static const double MOVE_REL = 0.10;    // a lift's mean speed is over the part faster than a tenth of its top speed (as
                                        // analyze.py: the creep in and out of a lift is not its speed)
static const double PART_SHAPE = 0.85, PART_LO = 0.30, PART_HI = 0.75;
                                        // a partial rep: the cycle's shape (correlation 0.85 or more) but 30 to 75 % of
                                        // its range (as analyze.py's PARTIAL 0.30: less than 70 % of a full rep)
static const double FLOOR0 = 0.06;      // learn.FLOORS[0]: the smallest event looked at stands out by 6 % of the set's
                                        // large speeds (its 98th percentile): every real move, not the sensor's noise

namespace learn_detail {
using detail::Span;
typedef Vec<double> D;

inline double pyRound(double x) { return nearbyint(x); }   // Python's round(): half to even (the default rounding mode)
inline int floorDiv(int a, int b) { int q = a / b; if ((a % b) && ((a < 0) != (b < 0))) q--; return q; }

// the profile as numbers (from its wire bytes)
struct Prof {
  int sign;
  double T, swingMid, rangeMid, spacingMid, fitMin, leadGap, putGap;
  int leadN, putN, nSets;
  double shape[PROFILE_N];
};
inline void fromWire(const ProfileWire &w, Prof &p) {
  p.sign = w.sign;
  p.T = w.T; p.swingMid = w.swingMid; p.rangeMid = w.rangeMid; p.spacingMid = w.spacingMid; p.fitMin = w.fitMin;
  p.leadGap = w.leadGap; p.putGap = w.putGap; p.leadN = w.leadN; p.putN = w.putN; p.nSets = w.nSets;
  for (int i = 0; i < PROFILE_N; i++) p.shape[i] = w.shape[i] / 1e4;
}

// learn.window: x[i-n0 .. i+n1) with the recording's ends repeated
inline void window(const double *s, int n, int i, int n0, int n1, double *out) {
  for (int q = 0; q < n0 + n1; q++) {
    int j = i - n0 + q;
    out[q] = s[j < 0 ? 0 : j >= n ? n - 1 : j];
  }
}
// learn.zn: zero mean, unit length
inline void zn(double *x, int n) {
  double m = 0;
  for (int i = 0; i < n; i++) m += x[i];
  m /= n;
  double s = 0;
  for (int i = 0; i < n; i++) { x[i] -= m; s += x[i] * x[i]; }
  s = sqrt(s);
  if (s > 1e-12) for (int i = 0; i < n; i++) x[i] /= s;
  else for (int i = 0; i < n; i++) x[i] = 0;
}
// learn.resample: stretched or squeezed to L points by straight lines (np.interp on np.linspace)
inline void resample(const double *x, int N, int L, double *out) {
  if (N == L) { for (int i = 0; i < L; i++) out[i] = x[i]; return; }
  if (N < 2) { for (int i = 0; i < L; i++) out[i] = N ? x[0] : 0; return; }
  double step = (double)(N - 1) / (L - 1);
  for (int q = 0; q < L; q++) {
    double pos = q == L - 1 ? (double)(N - 1) : q * step;
    int i = (int)floor(pos);
    if (i >= N - 1) { out[q] = x[N - 1]; continue; }
    double f = pos - i;
    out[q] = x[i] + (x[i + 1] - x[i]) * f;
  }
}
// learn.hump: the distance (m) of the one-way hump of speed at the window's centre, measured from the window's mean
inline double hump(const double *w, int n, double fs) {
  double m = 0;
  for (int i = 0; i < n; i++) m += w[i];
  m /= n;
  int c = n / 2;
  if (w[c] - m <= 0) return 0;
  int a = c, b = c;
  while (a > 0 && w[a - 1] - m > 0) a--;
  while (b < n - 1 && w[b + 1] - m > 0) b++;
  double s = 0;
  for (int i = a; i <= b; i++) s += w[i] - m;
  return s / fs;
}
inline double median(D v) { return lm::detail::median(v); }
inline double meanOf(const D &v) { double s = 0; for (double x : v) s += x; return s / v.size(); }
inline double stdOf(const D &v) {   // np.std (population)
  double m = meanOf(v), s = 0;
  for (double x : v) s += (x - m) * (x - m);
  return sqrt(s / v.size());
}
inline double percentileAbs(const D &x, double q) {   // np.percentile(np.abs(x), q), linear
  D v(x);
  for (auto &a : v) a = fabs(a);
  std::sort(v.begin(), v.end());
  int n = (int)v.size();
  double idx = q / 100.0 * (n - 1);
  int lo = (int)floor(idx);
  double t = idx - lo;
  if (lo + 1 >= n) return v[n - 1];
  return t >= 0.5 ? v[lo + 1] - (v[lo + 1] - v[lo]) * (1 - t) : v[lo] + (v[lo + 1] - v[lo]) * t;
}

// learn.peaks: local tops at least `floor` prominent, at least `mind` readings apart (the more prominent wins); time order
inline Vec<int> peaks(const double *x, int n, int mind, double floor_) {
  struct P { int i; double p; };
  Vec<P> out;
  for (int i = 1; i < n - 1; i++) {
    if (!(x[i] >= x[i - 1] && x[i] > x[i + 1])) continue;
    int l = i, r = i;
    double lmin = x[i], rmin = x[i];
    while (l > 0 && x[l - 1] <= x[i]) { l--; if (x[l] < lmin) lmin = x[l]; }
    while (r < n - 1 && x[r + 1] <= x[i]) { r++; if (x[r] < rmin) rmin = x[r]; }
    double p;
    if (l > 0 && r < n - 1) p = x[i] - std::max(lmin, rmin);
    else if (l > 0) p = x[i] - lmin;
    else if (r < n - 1) p = x[i] - rmin;
    else p = x[i] - std::min(lmin, rmin);
    if (p >= floor_) out.push_back({i, p});
  }
  std::stable_sort(out.begin(), out.end(), [](const P &a, const P &b) { return a.p > b.p; });
  Vec<int> kept;
  for (auto &q : out) {
    bool ok = true;
    for (int j : kept) if (abs(q.i - j) < mind) { ok = false; break; }
    if (ok) kept.push_back(q.i);
  }
  std::sort(kept.begin(), kept.end());
  return kept;
}

// ------------------------------------------------------------------ learn.physics (from LearnCap)
struct Phys {
  double fs = 0, rate = 0, angle = 0;
  int step = 1, m = 0, end = 0;
  bool mainDir = false;
  D s;             // the pattern signal at fs: speed along up (or the main direction), summed with a slow leak (m/s)
  Vec<float> sf;   // the same as float (the scan's multiply-and-add runs in single precision on the stick)
};
// the largest eigenvector of a symmetric 3x3 matrix (Jacobi turns; np.linalg.eigh's V[:, -1], its sign aside)
inline void topEigen(double A[3][3], double v[3]) {
  double V[3][3] = {{1, 0, 0}, {0, 1, 0}, {0, 0, 1}};
  for (int sweep = 0; sweep < 50; sweep++) {
    double off = fabs(A[0][1]) + fabs(A[0][2]) + fabs(A[1][2]);
    if (off < 1e-300) break;
    for (int p = 0; p < 2; p++)
      for (int q = p + 1; q < 3; q++) {
        if (fabs(A[p][q]) < 1e-300) continue;
        double th = (A[q][q] - A[p][p]) / (2 * A[p][q]);
        double t = (th >= 0 ? 1 : -1) / (fabs(th) + sqrt(th * th + 1));
        double c = 1 / sqrt(t * t + 1), s = t * c;
        for (int k = 0; k < 3; k++) {   // A = J^T A J
          double akp = A[k][p], akq = A[k][q];
          A[k][p] = c * akp - s * akq;
          A[k][q] = s * akp + c * akq;
        }
        for (int k = 0; k < 3; k++) {
          double apk = A[p][k], aqk = A[q][k];
          A[p][k] = c * apk - s * aqk;
          A[q][k] = s * apk + c * aqk;
        }
        for (int k = 0; k < 3; k++) {
          double vkp = V[k][p], vkq = V[k][q];
          V[k][p] = c * vkp - s * vkq;
          V[k][q] = s * vkp + c * vkq;
        }
      }
  }
  int b = 0;
  for (int i = 1; i < 3; i++) if (A[i][i] > A[b][b]) b = i;
  for (int k = 0; k < 3; k++) v[k] = V[k][b];
}
inline void leaky(const double *x, int m, int stride, double dt, double tau, double *y) {   // learn.leaky_sum
  double a = exp(-dt / tau), s = 0;
  for (int i = 0; i < m; i++) { s = a * s + x[(size_t)i * stride] * dt; y[i] = s; }
}
inline void boxD(const double *x, int n, int k, double *out) {   // learn.box on doubles
  k = std::max(1, k);
  int lo = k / 2, hi = k - 1 - k / 2;
  double s = 0;
  for (int j = -lo; j <= hi; j++) s += x[j < 0 ? 0 : j >= n ? n - 1 : j];
  for (int i = 0; i < n; i++) {
    out[i] = s / k;
    int ad = i + hi + 1, dr = i - lo;
    s += x[ad >= n ? n - 1 : ad] - x[dr < 0 ? 0 : dr];
  }
}
inline void physics(const LearnCap &cap, Phys &P) {
  int m = cap.m;
  P.fs = cap.fs; P.rate = cap.rate; P.step = cap.step; P.m = m; P.end = (int)cap.upAcc.size();
  double dt = 1.0 / P.fs;
  D a(m), vel(3 * (size_t)m), hp(m), col(m), bx(m);
  for (int j = 0; j < m; j++) {
    const double *l = &cap.lin[3 * (size_t)j], *u = &cap.ud[3 * (size_t)j];
    a[j] = l[0] * u[0] + l[1] * u[1] + l[2] * u[2];
  }
  double M[3][3] = {{0, 0, 0}, {0, 0, 0}, {0, 0, 0}};
  D hps(3 * (size_t)m);
  for (int ax = 0; ax < 3; ax++) {
    leaky(cap.lin.data() + ax, m, 3, dt, TAU_V, col.data());
    boxD(col.data(), m, (int)(4 * P.fs), bx.data());
    for (int j = 0; j < m; j++) hps[3 * (size_t)j + ax] = col[j] - bx[j];
  }
  for (int j = 0; j < m; j++)
    for (int p = 0; p < 3; p++)
      for (int q = 0; q < 3; q++) M[p][q] += hps[3 * (size_t)j + p] * hps[3 * (size_t)j + q];
  double d[3];
  topEigen(M, d);
  double um[3] = {0, 0, 0};
  for (int j = 0; j < m; j++) for (int k = 0; k < 3; k++) um[k] += cap.ud[3 * (size_t)j + k];
  for (int k = 0; k < 3; k++) um[k] /= m;
  double nm = sqrt(um[0] * um[0] + um[1] * um[1] + um[2] * um[2]);
  if (!(nm > 0)) nm = 1;
  for (int k = 0; k < 3; k++) um[k] /= nm;
  double c = d[0] * um[0] + d[1] * um[1] + d[2] * um[2];
  if (c < 0) { for (int k = 0; k < 3; k++) d[k] = -d[k]; c = -c; }
  P.angle = acos(std::min(1.0, c)) * 180.0 / M_PI;
  P.s.assign(m, 0);
  if (P.angle < DIR_MAX_DEG) leaky(a.data(), m, 1, dt, TAU_V, P.s.data());
  else {
    P.mainDir = true;
    for (int j = 0; j < m; j++) {
      const double *l = &cap.lin[3 * (size_t)j];
      col[j] = l[0] * d[0] + l[1] * d[1] + l[2] * d[2];
    }
    leaky(col.data(), m, 1, dt, TAU_V, P.s.data());
  }
}

// ------------------------------------------------------------------ learn.scan / detections / count
struct Det { int i; double c, k, sw, q; };
inline void scan(const Phys &P, const Prof &pr, const D &s, D &best, D &kAt) {
  int n = (int)s.size();
  best.assign(n, -1.0);
  kAt.assign(n, 0.0);
  Vec<float> sf(n);
  for (int i = 0; i < n; i++) sf[i] = (float)s[i];
  D c1(n + 1), c2(n + 1), r(n), t, tf;
  c1[0] = c2[0] = 0;
  for (int i = 0; i < n; i++) { c1[i + 1] = c1[i] + s[i]; c2[i + 1] = c2[i] + s[i] * s[i]; }
  Vec<float> tt;
  for (double k : STRETCH) {
    int L = (int)pyRound(k * pr.T * P.fs);
    std::fill(r.begin(), r.end(), 0.0);
    if (!(L < 4 || L >= n)) {
      t.assign(L, 0);
      resample(pr.shape, PROFILE_N, L, t.data());
      zn(t.data(), L);
      tt.assign(L, 0);
      for (int q = 0; q < L; q++) tt[q] = (float)t[q];
      int m = n - L + 1, h = L / 2;
      for (int j = 0; j < m; j++) {   // plain multiply-and-add (single precision; the sums of the window in double)
        float dot = 0;
        const float *sp = sf.data() + j;
        for (int q = 0; q < L; q++) dot += sp[q] * tt[q];
        double sm = c1[j + L] - c1[j], sq = c2[j + L] - c2[j];
        double var = std::max(sq - sm * sm / L, 1e-12);
        r[h + j] = dot / sqrt(var);
      }
      tick();
    }
    for (int i = 0; i < n; i++) if (r[i] > best[i]) { best[i] = r[i]; kAt[i] = k; }
  }
}
inline double swingAt(const D &s, int i, int L) {
  D w(L);
  window(s.data(), (int)s.size(), i, L / 2, L - L / 2, w.data());
  double lo = w[0], hi = w[0];
  for (double x : w) { lo = std::min(lo, x); hi = std::max(hi, x); }
  return hi - lo;
}
inline double fitQ(const Phys &P, const Prof &pr, const D &s, const Det &d) {   // learn.fit_q (s: already signed)
  int L = (int)pyRound(d.k * pr.T * P.fs);
  D w(L);
  window(s.data(), (int)s.size(), d.i, L / 2, L - L / 2, w.data());
  double ar = hump(w.data(), L, P.fs);
  double m = pr.rangeMid;
  double rr = ar > 0 ? std::min(ar / std::max(m, 1e-9), m / std::max(ar, 1e-9)) : 0.0;
  double ms = pr.swingMid;
  double sr = std::min(d.sw / std::max(ms, 1e-9), ms / std::max(d.sw, 1e-9));
  return d.c * rr * sqrt(sr);
}
inline Vec<Det> detections(const Phys &P, const Prof &pr, const D &s) {
  D sc, kAt;
  scan(P, pr, s, sc, kAt);
  int n = (int)sc.size();
  Vec<Det> out;
  for (int i = 1; i < n - 1; i++) {   // learn.peaks(sc, 1, 0.0): every local top
    if (!(sc[i] >= sc[i - 1] && sc[i] > sc[i + 1])) continue;
    if (sc[i] < FIT_FLOOR) continue;
    int L = (int)pyRound(kAt[i] * pr.T * P.fs);
    Det d{i, sc[i], kAt[i], swingAt(s, i, L), 0};
    d.q = fitQ(P, pr, s, d);
    out.push_back(d);
  }
  std::stable_sort(out.begin(), out.end(), [](const Det &a, const Det &b) { return a.q > b.q; });
  Vec<Det> kept;
  for (auto &d : out) {
    bool ok = true;
    for (auto &e : kept) if (abs(d.i - e.i) < 0.5 * pr.T * P.fs * std::max(d.k, e.k)) { ok = false; break; }
    if (ok) kept.push_back(d);
  }
  std::sort(kept.begin(), kept.end(), [](const Det &a, const Det &b) { return a.i < b.i; });
  return kept;
}
struct Count { Vec<Det> got, dets; Vec<int> partial; int droppedLead = 0, droppedPut = 0; };
inline void count(const Phys &P, const Prof &pr, const D &s, Count &c) {
  c.dets = detections(P, pr, s);
  c.got.clear();
  for (auto &d : c.dets) if (d.q >= pr.fitMin) c.got.push_back(d);
  double sp = pr.spacingMid * P.fs;
  if (pr.leadN && (int)c.got.size() > pr.leadN)
    for (int k = 0; k < pr.leadN; k++) {
      if (c.got.size() >= 2 && (c.got[1].i - c.got[0].i) >= 0.6 * pr.leadGap * sp) { c.got.erase(c.got.begin()); c.droppedLead++; }
      else break;
    }
  if (pr.putN && (int)c.got.size() > pr.putN)
    for (int k = 0; k < pr.putN; k++) {
      size_t g = c.got.size();
      if (g >= 2 && (c.got[g - 1].i - c.got[g - 2].i) >= 0.6 * pr.putGap * sp) { c.got.pop_back(); c.droppedPut++; }
      else break;
    }
  c.partial.clear();
  for (auto &d : c.dets) {
    if (d.q >= pr.fitMin || d.c < PART_SHAPE) continue;
    int L = (int)pyRound(d.k * pr.T * P.fs);
    D w(L);
    window(s.data(), (int)s.size(), d.i, L / 2, L - L / 2, w.data());
    double rr = hump(w.data(), L, P.fs) / std::max(pr.rangeMid, 1e-9);
    if (!(rr >= PART_LO && rr < PART_HI)) continue;
    bool apart = true;
    for (auto &g : c.got) if (!(abs(d.i - g.i) >= 0.5 * pr.T * P.fs * d.k)) { apart = false; break; }
    if (apart && !c.got.empty() && c.got.front().i < d.i && d.i < c.got.back().i) c.partial.push_back(d.i);
  }
}

// ------------------------------------------------------------------ learn.measure_cycle
struct Meas { bool ok = false; int start = 0, end = 0; double mean = 0, peak = 0, secs = 0, net = 0; };
inline Meas measureCycle(const Vec<float> &upAcc, int a, int b, double rate) {
  Meas M;
  if (b - a < (int)(0.4 * rate)) return M;
  double dt = 1.0 / rate;
  int n = b - a;
  double mx = 0;
  for (int i = a; i < b; i++) mx += upAcc[i];
  mx /= n;
  D v(n);
  double s = 0, vm = 0;
  for (int i = 0; i < n; i++) { s += upAcc[a + i] - mx; v[i] = s * dt; vm += v[i]; }
  vm /= n;
  for (auto &x : v) x -= vm;
  int pk = 0;
  for (int i = 1; i < n; i++) if (v[i] > v[pk]) pk = i;
  if (v[pk] <= 0) return M;
  double thr = std::max(0.02, MOVE_REL * v[pk]);
  int la = pk, lb = pk;
  while (la > 0 && v[la - 1] > thr) la--;
  while (lb < n - 1 && v[lb + 1] > thr) lb++;
  lb++;
  int za = pk, zb = pk;
  while (za > 0 && v[za - 1] > 0) za--;
  while (zb < n - 1 && v[zb + 1] > 0) zb++;
  double secs = std::max(dt, (lb - la) * dt);
  double sm = 0;
  for (int i = la; i < lb; i++) sm += v[i];
  double net = 0;
  for (int i = za; i <= zb; i++) net += v[i];
  M.ok = true; M.start = a + la; M.end = a + lb; M.mean = sm * dt / secs; M.peak = v[pk]; M.secs = secs; M.net = net * dt;
  return M;
}

// ------------------------------------------------------------------ learn.block_score / contrast / judge (general_words)
struct Feats { Vec<D> Z; D amp, area; };
inline void feats(const D &s, double fs, const Vec<int> &idx, double T, Feats &F) {
  int h = (int)(T * fs / 2), L = 2 * h;
  F.Z.clear(); F.amp.clear(); F.area.clear();
  for (int i : idx) {
    D w(L);
    window(s.data(), (int)s.size(), i, h, h, w.data());
    double lo = w[0], hi = w[0];
    for (double x : w) { lo = std::min(lo, x); hi = std::max(hi, x); }
    F.amp.push_back(hi - lo);
    F.area.push_back(hump(w.data(), L, fs));
    zn(w.data(), L);
    F.Z.push_back(w);
  }
}
inline double sizeLike(double a1, double d1, double a0, double d0) {
  double r1 = std::min(a1 / std::max(a0, 1e-9), a0 / std::max(a1, 1e-9));
  double r2 = (d0 > 0 && d1 > 0) ? std::min(d1 / std::max(d0, 1e-9), d0 / std::max(d1, 1e-9)) : 0.5;
  return r1 * r2;
}
inline void spacing(const Vec<int> &idx, double fs, double &G, D &inner) {
  inner.clear();
  G = 0;
  if (idx.size() < 2) return;
  D d;
  for (size_t j = 1; j < idx.size(); j++) d.push_back((idx[j] - idx[j - 1]) / fs);
  G = median(d);
  for (size_t j = 0; j < d.size(); j++)
    if (!(idx.size() >= 3 && d[j] > RUN_GAP2 * G)) inner.push_back(d[j]);
}
inline double cycleT(const Vec<int> &idx, double fs) {
  double G;
  D inner;
  spacing(idx, fs, G, inner);
  double T = !inner.empty() ? median(inner) : (G ? G : 2.0);
  return std::min(std::max(T, T_MIN), T_MAX);
}
inline double dotv(const D &a, const D &b) { double s = 0; for (size_t i = 0; i < a.size(); i++) s += a[i] * b[i]; return s; }
struct Judge { double shape = 1, worst = 1, contrast = 0, T = 2; };
inline Judge judge(const D &s, double fs, const Vec<int> &idx) {
  Judge J;
  if (idx.size() < 2) return J;   // (never: general_words asks only with two or more)
  J.T = cycleT(idx, fs);
  Feats F;
  feats(s, fs, idx, J.T, F);
  int L = (int)F.Z[0].size();
  D tot(L, 0.0);
  for (auto &z : F.Z) for (int q = 0; q < L; q++) tot[q] += z[q];
  D loo;
  for (auto &z : F.Z) {
    D u(L);
    for (int q = 0; q < L; q++) u[q] = tot[q] - z[q];
    zn(u.data(), L);
    loo.push_back(dotv(u, z));
  }
  J.shape = meanOf(loo);
  J.worst = *std::min_element(loo.begin(), loo.end());
  // contrast: how much better than the worst member the best-fitting left-out event fits
  double ref = percentileAbs(s, 98);
  if (!(ref != 0)) ref = 1.0;
  Vec<int> base = peaks(s.data(), (int)s.size(), (int)(EVENT_GAP * fs), FLOOR0 * ref);
  int near = (int)(0.3 * J.T * fs);
  Vec<int> others;
  for (int e : base) {
    bool close = false;
    for (int x : idx) if (abs(e - x) <= near) { close = true; break; }
    if (!close) others.push_back(e);
  }
  if (others.empty()) return J;
  double ma = median(F.amp), md = median(F.area);
  double own = 1e300;
  for (size_t k = 0; k < F.Z.size(); k++) {
    D u(L);
    for (int q = 0; q < L; q++) u[q] = tot[q] - F.Z[k][q];
    zn(u.data(), L);
    own = std::min(own, dotv(u, F.Z[k]) * sizeLike(F.amp[k], F.area[k], ma, md));
  }
  D t(tot);
  zn(t.data(), L);
  Feats F2;
  feats(s, fs, others, J.T, F2);
  double fit = -1e300;
  for (size_t k = 0; k < F2.Z.size(); k++) fit = std::max(fit, dotv(t, F2.Z[k]) * sizeLike(F2.amp[k], F2.area[k], ma, md));
  J.contrast = std::max(0.0, fit - own);
  return J;
}
}  // namespace learn_detail

// learn.general_words: a set of an exercise with no usable profile: how regular the general maths' reps look (the
// confidence: medium for regular reps, low otherwise). r: the general maths' result; cap: the readings it kept.
inline uint8_t generalConfidence(const Result &r, const LearnCap &cap) {
  using namespace learn_detail;
  if (!r.full) return CONF_LOW;
  Phys P;
  physics(cap, P);
  Vec<int> idx;
  for (auto &x : r.lifts) {
    if (x.partial) continue;
    double a = (double)x.start / P.step, b = (double)x.end / P.step;   // learn.v32_spans (as floats)
    int ia = (int)std::max(0.0, a), ib = (int)std::min((double)(P.m - 1), std::max(b, a + 1));
    int best = ia;
    for (int j = ia; j <= ib && j < P.m; j++) if (P.s[j] > P.s[best]) best = j;
    idx.push_back(best);
  }
  if (idx.size() < 2) return CONF_LOW;
  std::sort(idx.begin(), idx.end());
  Judge J = judge(P.s, P.fs, idx);
  return (J.shape >= 0.9 && J.worst >= 0.75 && J.contrast < 0.1) ? CONF_MEDIUM : CONF_LOW;
}

// learn.apply_profile: the general maths' result r counted again by the profile. The reps are the cycles the profile
// finds; each keeps the general maths' own measurement of its lift where that has a lift inside the cycle (it knows
// floors, racks and bounces); a cycle it did not find is measured inside the cycle alone (measure_cycle). The set's
// figures (partials, runs, best, last, slowdown, trust) are worked out again as analyze.py does. Changes r.
inline void applyProfile(Result &r, const LearnCap &cap, const ProfileWire &w, const Input &in, const Rules &R) {
  using namespace learn_detail;
  using detail::Span;
  Prof pr;
  fromWire(w, pr);
  Phys P;
  physics(cap, P);
  D s(P.s);
  if (pr.sign < 0) for (auto &x : s) x = -x;
  Count c;
  count(P, pr, s, c);
  // anchors: the counted cycles and the partial reps, in time order
  Vec<int> anchors;
  for (auto &d : c.got) anchors.push_back(d.i);
  for (int i : c.partial) anchors.push_back(i);
  std::sort(anchors.begin(), anchors.end());
  auto isPartial = [&](int i) { return std::find(c.partial.begin(), c.partial.end(), i) != c.partial.end(); };
  // learn.cycle_bounds
  int st = P.step, nEnd = P.end;
  int na = (int)anchors.size();
  Vec<Span> bounds;
  for (int j = 0; j < na; j++) {
    int i = anchors[j];
    int spPrev = j > 0 ? i - anchors[j - 1] : (na > 1 ? anchors[1] - i : (int)(pr.spacingMid * P.fs));
    int spNext = j + 1 < na ? anchors[j + 1] - i : spPrev;
    bounds.push_back(Span(std::max(0, (i - floorDiv(spPrev, 2)) * st), std::min(nEnd, (i + floorDiv(spNext, 2)) * st)));
  }
  Vec<Lift> old(r.lifts), reps;
  Vec<uint8_t> used(old.size(), 0);
  for (int j = 0; j < na; j++) {
    int a = bounds[j].first, b = bounds[j].second;
    int best = -1, ov = 0;
    for (size_t k = 0; k < old.size(); k++) {
      int o = std::min(b, (int)old[k].end) - std::max(a, (int)old[k].start);
      if (!used[k] && o > ov && o >= 0.5 * (old[k].end - old[k].start)) { best = (int)k; ov = o; }
    }
    if (best >= 0) {
      used[best] = 1;
      Lift x = old[best];
      x.partial = isPartial(anchors[j]);
      reps.push_back(x);
      continue;
    }
    Meas M = measureCycle(cap.upAcc, a, b, P.rate);
    if (!M.ok) continue;
    Lift x;
    x.mean = (float)M.mean; x.peak = (float)M.peak; x.net = (float)M.net; x.secs = (float)M.secs;
    x.start = M.start; x.end = M.end;
    x.speedSure = !(j == 0 || j == na - 1);   // first or last cycle: it may hold part of the pick-up or put-down
    x.partial = isPartial(anchors[j]);
    reps.push_back(x);
  }
  int generalFull = r.full;
  r.lifts = reps;
  r.full = 0;
  r.partials = 0;
  int nDoubt = 0, bestI = -1, lastI = -1;
  bool anySure = false;
  for (size_t q = 0; q < reps.size(); q++) {
    if (reps[q].partial) { r.partials++; continue; }
    r.full++;
    lastI = (int)q;
    if (reps[q].speedSure) anySure = true;
    else nDoubt++;
  }
  for (size_t q = 0; q < reps.size(); q++) {
    if (reps[q].partial || (anySure && !reps[q].speedSure)) continue;
    if (bestI < 0 || reps[q].mean > reps[bestI].mean) bestI = (int)q;
  }
  r.runs.clear();
  {
    Vec<Span> rs;
    Vec<int> runOf;
    for (auto &x : reps) rs.push_back(Span(x.start, x.end));
    int nr = detail::runsOf(rs, R, runOf);
    if (nr >= 2) {
      r.runs.assign(nr, 0);
      for (size_t q = 0; q < reps.size(); q++) if (!reps[q].partial) r.runs[runOf[q]]++;
    }
  }
  r.setupLifts = 0;
  r.best = r.last = r.loss = r.meanSpeed = 0;
  r.bestNo = r.lastNo = 0;
  if (r.full) {
    r.best = reps[bestI].mean;
    r.last = reps[lastI].mean;
    r.bestNo = bestI + 1;
    r.lastNo = lastI + 1;
    r.loss = (float)std::max(0.0, 1 - (double)reps[lastI].mean / reps[bestI].mean);
    double sm = 0;
    int k2 = 0;
    for (auto &x : reps) if (!x.partial && (x.speedSure || !anySure)) sm += x.mean, k2++;
    r.meanSpeed = (float)(sm / k2);
  }
  r.trust = T_GOOD;
  bool turned = false;
  if (!reps.empty()) for (int t : r.turnAt) if (t < reps.back().end) turned = true;
  if (turned) r.trust = T_TURNED;
  else if (in.entered && !reps.empty() && in.entered != r.full && in.entered != (int)reps.size()) r.trust = T_COUNT;
  else if (r.full && (nDoubt >= R.SPEED_DOUBT * r.full || !reps[bestI].speedSure || !reps[lastI].speedSure)) r.trust = T_SPEEDS;
  // learn.confidence: from the closest call (a counted cycle that only just fits, or a left-out move that nearly does)
  double gap = 1.0;
  for (auto &d : c.got) gap = std::min(gap, d.q - pr.fitMin);
  for (auto &d : c.dets) if (d.q < pr.fitMin) gap = std::min(gap, pr.fitMin - d.q);
  uint8_t level = gap >= 0.15 ? CONF_HIGH : gap >= 0.05 ? CONF_MEDIUM : CONF_LOW;
  bool agree = generalFull == r.full;
  if (pr.nSets < 2 && level == CONF_HIGH && !agree) level = CONF_MEDIUM;
  r.confidence = level;
  r.generalReps = generalFull;
  r.profileSets = (uint8_t)pr.nSets;
  r.countedBy = C_PROFILE;
}

// The whole count of a set with an exercise name (analyze.analyze with exercise=NAME): the general maths, then the
// learned layer with this exercise's profile when there is one (prof: null for none). Anything going wrong in the
// learned layer leaves the general maths' result as it is, said so (C_FAILED). A set with no name: analyze() alone.
inline bool analyzeNamed(const Input &in, const Rules &R, Result &res, const ProfileWire *prof) {
  LearnCap cap;
  if (!analyze(in, R, res, &cap)) return false;
  res.generalReps = res.full;
  if (!res.ran) return true;
  if (res.fell) { res.countedBy = C_FELL; res.confidence = CONF_LOW; return true; }
  Result keep = res;
  try {
    // The one place that knows what a profile's numbers mean: "find the cycles with this profile" is applyProfile for
    // version 1 (a speed-against-time shape). A later kind (version 2, say a bar-path profile) gets its own function
    // here; everything else (transport, the question, answers, the result block) only carries the bytes. A version
    // this program does not know is not valid: the general maths counts, said "not learned yet".
    if (prof && profileValid(*prof) && prof->version == 1) applyProfile(res, cap, *prof, in, R);
    else {
      res.countedBy = C_NOT_LEARNED;
      res.confidence = generalConfidence(res, cap);
    }
  } catch (...) {
    res = keep;
    res.countedBy = C_FAILED;
    res.confidence = CONF_LOW;
  }
  return true;
}

// ------------------------------------------------------------------ the profiles a stick keeps (one small file)
// "LPS1", uint16 count, then that many ProfileWire. A profile that is not sound is left out when read (a broken file
// costs only the broken profiles: those exercises are counted by the general maths).
static const int PROFILES_MAX = 24;
inline int profilesRead(const uint8_t *b, size_t len, ProfileWire *out, int max) {
  if (len < 6 || memcmp(b, "LPS1", 4)) return 0;
  int n = b[4] | b[5] << 8, k = 0;
  for (int i = 0; i < n && k < max; i++) {
    size_t o = 6 + (size_t)i * sizeof(ProfileWire);
    if (o + sizeof(ProfileWire) > len) break;
    memcpy(&out[k], b + o, sizeof(ProfileWire));
    if (profileValid(out[k])) k++;
  }
  return k;
}
inline size_t profilesWrite(const ProfileWire *p, int n, uint8_t *b) {   // b: 6 + n * 184 bytes
  memcpy(b, "LPS1", 4);
  b[4] = n & 255;
  b[5] = n >> 8;
  for (int i = 0; i < n; i++) memcpy(b + 6 + (size_t)i * sizeof(ProfileWire), &p[i], sizeof(ProfileWire));
  return 6 + (size_t)n * sizeof(ProfileWire);
}
// service's list (every profile in use there) against the stick's: a held profile is replaced when service's is
// newer or the same age (its "learned at"), kept when it is newer than service's, dropped when service does not list
// its exercise any more; a profile not sound, or not marked in use, is never kept. Returns the count; out holds them.
inline int profilesMerge(const ProfileWire *held, int nh, const ProfileWire *got, int ng, ProfileWire *out, int max) {
  int k = 0;
  for (int i = 0; i < ng && k < max; i++) {
    if (!profileValid(got[i]) || !(got[i].flags & 1)) continue;
    char a[64], b[64];
    exerciseKey(got[i].name, a, sizeof a);
    bool dup = false;
    for (int q = 0; q < k; q++) { exerciseKey(out[q].name, b, sizeof b); if (!strcmp(a, b)) dup = true; }
    if (dup || !a[0]) continue;
    const ProfileWire *use = &got[i];
    for (int j = 0; j < nh; j++) {
      exerciseKey(held[j].name, b, sizeof b);
      if (!strcmp(a, b) && held[j].learnedAt > got[i].learnedAt) use = &held[j];
    }
    out[k++] = *use;
  }
  return k;
}
inline const ProfileWire *profileFor(const ProfileWire *p, int n, const char *exercise) {
  char a[64], b[64];
  exerciseKey(exercise, a, sizeof a);
  if (!a[0]) return nullptr;
  for (int i = 0; i < n; i++) { exerciseKey(p[i].name, b, sizeof b); if (!strcmp(a, b)) return &p[i]; }
  return nullptr;
}

}  // namespace lm
