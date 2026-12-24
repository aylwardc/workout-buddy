// ir_codec.h: infrared signals as plain numbers, with no Arduino parts (built and tested on service
// by hosttest/, and used unchanged on the stick).
//
// A signal is kept as its raw timings in microseconds: on, off, on, off, ..., on (the infrared light
// flashing at 38 kHz counts as "on"). It always starts and ends with an "on". Any remote can be stored
// and replayed this way, known kind or not. On top of that the common kinds are recognised (NEC, Samsung,
// Sony, RC5, RC6) so the page can show "NEC 0x04 0x08", and two catches of the same button can be compared.
#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <string>
#include <vector>

namespace ir {

typedef std::vector<uint16_t> Raw;   // microseconds; at most 65,535 each (the receiver stops at 60 ms of quiet)

enum Proto : uint8_t { UNKNOWN = 0, NEC, SAMSUNG, SONY, RC5, RC6 };
static const char *const PROTO_NAMES[] = {"", "NEC", "Samsung", "Sony", "RC5", "RC6"};

inline Proto protoFromName(const std::string &s) {
  for (int i = 1; i <= 5; i++)
    if (s == PROTO_NAMES[i]) return (Proto)i;
  return UNKNOWN;
}

struct Decoded {
  Proto proto = UNKNOWN;
  uint32_t addr = 0;
  uint32_t cmd = 0;
  uint8_t bits = 0;
  bool repeat = false;   // an NEC "still held" frame, which carries no code of its own
};

// Is `d` within the allowed spread of `want`? Real receivers stretch and squeeze timings, so allow 30%
// (and never less than 120 µs).
inline bool near(uint32_t d, uint32_t want, float frac = 0.30f) {
  uint32_t tol = (uint32_t)(want * frac);
  if (tol < 120) tol = 120;
  return d + tol >= want && d <= want + tol;
}

// Pauses this long or longer split a signal into frames (a held NEC button sends a frame, then short
// "repeat" frames; Sony sends its frame three times; air conditioners send several frames in one press).
const uint32_t FRAME_GAP = 10000;

// ------------------------------------------------------------------ from the receiver's pieces
// The receiver reports pieces as (level, duration). The infrared receiver chip pulls its line LOW while it
// sees the 38 kHz light, so "on" is level 0 unless told otherwise. Joins pieces of the same level, drops
// quiet before the first "on" and the quiet at the end, and drops zero-length end markers.
struct Piece { uint8_t level; uint32_t us; };

inline Raw fromPieces(const Piece *p, size_t n, uint8_t onLevel = 0) {
  Raw out;
  bool have = false;
  uint8_t cur = 0;
  uint32_t acc = 0;
  auto flush = [&]() {
    if (!have) return;
    if (out.empty() && cur != onLevel) { have = false; acc = 0; return; }   // quiet before the first "on"
    out.push_back(acc > 65535 ? 65535 : (uint16_t)acc);
  };
  for (size_t i = 0; i < n; i++) {
    if (p[i].us == 0) continue;
    if (have && p[i].level == cur) { acc += p[i].us; continue; }
    flush();
    have = true; cur = p[i].level; acc = p[i].us;
  }
  flush();
  if (!out.empty() && out.size() % 2 == 0) out.pop_back();   // ends with quiet: drop it
  return out;
}

// ------------------------------------------------------------------ to the sender's pieces
// The sender (ESP32 RMT at 1 tick = 1 µs) holds at most 32,767 ticks in one piece, so longer parts are
// split into several pieces of the same level. Output: (level, ticks) pieces, "on" = level 1 (the sender
// then adds the 38 kHz flashing to the "on" parts).
inline std::vector<Piece> toPieces(const Raw &raw, uint32_t maxTicks = 32767) {
  std::vector<Piece> out;
  for (size_t i = 0; i < raw.size(); i++) {
    uint8_t level = (i % 2 == 0) ? 1 : 0;
    uint32_t d = raw[i];
    while (d > maxTicks) { out.push_back({level, maxTicks}); d -= maxTicks; }
    if (d) out.push_back({level, d});
  }
  return out;
}

// ------------------------------------------------------------------ frames
inline std::vector<Raw> frames(const Raw &raw) {
  std::vector<Raw> f(1);
  for (size_t i = 0; i < raw.size(); i++) {
    if (i % 2 == 1 && raw[i] >= FRAME_GAP) { f.push_back(Raw()); continue; }
    f.back().push_back(raw[i]);
  }
  if (f.back().empty()) f.pop_back();
  return f;
}

inline bool isNecRepeat(const Raw &fr) {
  return fr.size() == 3 && near(fr[0], 9000, 0.25f) && near(fr[1], 2250, 0.30f) && near(fr[2], 560, 0.4f);
}

// The frames joined back together with the pauses that separated them (gaps[i] follows frame i).
inline Raw joinFrames(const std::vector<Raw> &fr, const std::vector<uint16_t> &gaps) {
  Raw out;
  for (size_t i = 0; i < fr.size(); i++) {
    if (i) out.push_back(i - 1 < gaps.size() ? gaps[i - 1] : 40000);
    out.insert(out.end(), fr[i].begin(), fr[i].end());
  }
  return out;
}

// Drops NEC "still held" frames from a catch, so what is stored is one clean press.
inline Raw stripRepeats(const Raw &raw) {
  std::vector<Raw> kept;
  std::vector<uint16_t> gaps;
  std::vector<Raw> all;
  std::vector<uint16_t> allGaps;
  // walk the signal, remembering each frame and the pause after it
  Raw cur;
  for (size_t i = 0; i < raw.size(); i++) {
    if (i % 2 == 1 && raw[i] >= FRAME_GAP) { all.push_back(cur); allGaps.push_back(raw[i]); cur.clear(); continue; }
    cur.push_back(raw[i]);
  }
  if (!cur.empty()) all.push_back(cur);
  for (size_t i = 0; i < all.size(); i++) {
    if (isNecRepeat(all[i]) && !kept.empty()) continue;
    if (!kept.empty()) gaps.push_back(i - 1 < allGaps.size() ? allGaps[i - 1] : 40000);
    kept.push_back(all[i]);
  }
  return joinFrames(kept, gaps);
}

// ------------------------------------------------------------------ decoders (look at the first frame)
// Reads `count` pulse-distance bits: each bit is an "on" of about `mark`, then a short "off" for 0 or a
// long one for 1, lowest bit first. `pos` points at the first bit's "on". Returns false on a bad timing.
inline bool readDistanceBits(const Raw &f, size_t pos, int count, uint32_t mark, uint32_t zero, uint32_t one,
                             uint64_t &value) {
  value = 0;
  uint32_t split = (zero + one) / 2;
  for (int b = 0; b < count; b++) {
    size_t i = pos + 2 * b;
    if (i + 1 >= f.size()) return false;
    if (!near(f[i], mark, 0.45f)) return false;
    if (f[i + 1] > one * 1.6f) return false;
    if (f[i + 1] >= split) value |= (uint64_t)1 << b;
  }
  return true;
}

inline bool decodeNEC(const Raw &f, Decoded &d) {
  if (f.size() >= 3 && isNecRepeat(f)) { d = Decoded(); d.proto = NEC; d.repeat = true; return true; }
  if (f.size() < 67 || !near(f[0], 9000, 0.25f) || !near(f[1], 4500, 0.25f)) return false;
  uint64_t v;
  if (!readDistanceBits(f, 2, 32, 560, 560, 1690, v)) return false;
  uint8_t a = v & 0xFF, ai = (v >> 8) & 0xFF, c = (v >> 16) & 0xFF, ci = (v >> 24) & 0xFF;
  if ((uint8_t)(c ^ ci) != 0xFF) return false;
  d = Decoded();
  d.proto = NEC;
  d.bits = 32;
  d.addr = ((uint8_t)(a ^ ai) == 0xFF) ? a : (a | (ai << 8));   // plain 8-bit, or "extended" 16-bit address
  d.cmd = c;
  return true;
}

// Samsung32: like NEC with a 4.5 ms start "on"; bytes address, address, command, flipped command.
inline bool decodeSamsung(const Raw &f, Decoded &d) {
  if (f.size() < 67 || !near(f[0], 4500, 0.25f) || !near(f[1], 4500, 0.25f)) return false;
  uint64_t v;
  if (!readDistanceBits(f, 2, 32, 550, 550, 1650, v)) return false;
  uint8_t a = v & 0xFF, a2 = (v >> 8) & 0xFF, c = (v >> 16) & 0xFF, ci = (v >> 24) & 0xFF;
  if ((uint8_t)(c ^ ci) != 0xFF) return false;
  d = Decoded();
  d.proto = SAMSUNG;
  d.bits = 32;
  d.addr = (a == a2) ? a : (a | (a2 << 8));
  d.cmd = c;
  return true;
}

// Sony SIRC: 2.4 ms start "on"; then bits as the LENGTH of the "on" (1.2 ms = 1, 0.6 ms = 0), lowest
// first: 7 command bits, then 5, 8 or 13 address bits (12-, 15- or 20-bit codes).
inline bool decodeSony(const Raw &f, Decoded &d) {
  if (f.size() < 25 || !near(f[0], 2400, 0.25f) || !near(f[1], 600, 0.30f)) return false;
  int bits = (int)(f.size() - 1) / 2;   // "on"s after the start
  if (bits != 12 && bits != 15 && bits != 20) return false;
  uint32_t v = 0;
  for (int b = 0; b < bits; b++) {
    uint32_t m = f[2 + 2 * b];
    if (m < 300 || m > 1800) return false;
    if (m >= 900) v |= 1u << b;
    if (b < bits - 1 && !near(f[3 + 2 * b], 600, 0.45f)) return false;
  }
  d = Decoded();
  d.proto = SONY;
  d.bits = bits;
  d.cmd = v & 0x7F;
  d.addr = v >> 7;
  return true;
}

// Turns timings into a row of equal time units (1 = "on", 0 = "off"), each `unit` µs long.
inline bool toUnits(const Raw &f, float unit, std::vector<uint8_t> &u, size_t from = 0) {
  for (size_t i = from; i < f.size(); i++) {
    int k = (int)(f[i] / unit + 0.5f);
    if (k < 1 || k > 6) return false;
    for (int j = 0; j < k; j++) u.push_back((i % 2 == 0) ? 1 : 0);
  }
  return true;
}

// RC5 (Philips): 14 bits, each split in two halves of 889 µs: "off then on" = 1, "on then off" = 0.
// Start bits 1 and 1 (or 1 and 0 for the extended commands), toggle, 5 address bits, 6 command bits.
inline bool decodeRC5(const Raw &f, Decoded &d) {
  if (f.size() < 7 || f.size() > 29 || f[0] > 2200) return false;
  std::vector<uint8_t> u;
  u.push_back(0);   // the first half of the first start bit is "off", which the receiver can't see
  if (!toUnits(f, 889.0f, u)) return false;
  if (u.size() % 2) u.push_back(0);
  if (u.size() != 28) return false;
  uint32_t v = 0;
  for (int b = 0; b < 14; b++) {
    uint8_t h1 = u[2 * b], h2 = u[2 * b + 1];
    if (h1 == h2) return false;
    v = (v << 1) | (h2 ? 1 : 0);
  }
  if (!(v & 0x2000)) return false;   // first start bit must be 1
  d = Decoded();
  d.proto = RC5;
  d.bits = 14;
  d.addr = (v >> 6) & 0x1F;
  d.cmd = (v & 0x3F) | (((v >> 12) & 1) ? 0 : 0x40);   // second start bit 0 = commands 64..127
  return true;
}

// RC6 mode 0 (Philips): start "on" 2.67 ms and "off" 0.89 ms, then a start bit, 3 mode bits, a toggle bit
// twice as long, 8 address and 8 command bits; units of 444 µs; "on then off" = 1.
inline bool decodeRC6(const Raw &f, Decoded &d) {
  if (f.size() < 5 || !near(f[0], 2666, 0.25f) || !near(f[1], 889, 0.35f)) return false;
  std::vector<uint8_t> u;
  if (!toUnits(f, 444.44f, u, 2)) return false;
  while (u.size() < 2 * (1 + 3 + 2 + 16)) u.push_back(0);   // a final "off" half merges into the quiet after
  size_t p = 0;
  uint32_t v = 0;
  int got = 0;
  for (int b = 0; b < 21; b++) {
    int h = (b == 4) ? 2 : 1;   // bit 4 (the toggle) has halves twice as long
    if (p + 2 * h > u.size()) return false;
    uint8_t a = u[p], c = u[p + h];
    for (int j = 1; j < h; j++) if (u[p + j] != a || u[p + h + j] != c) return false;
    if (a == c) return false;
    p += 2 * h;
    int bit = a ? 1 : 0;
    if (b == 0) { if (!bit) return false; continue; }   // start bit is always 1
    if (b >= 1 && b <= 3) { if (bit) return false; continue; }   // mode 0 only
    if (b == 4) continue;   // toggle
    v = (v << 1) | bit;
    got++;
  }
  if (got != 16) return false;
  d = Decoded();
  d.proto = RC6;
  d.bits = 16;
  d.addr = (v >> 8) & 0xFF;
  d.cmd = v & 0xFF;
  return true;
}

inline Decoded decode(const Raw &raw) {
  Decoded d;
  std::vector<Raw> fr = frames(raw);
  if (fr.empty()) return d;
  const Raw &f = fr[0];
  // RC6 before Sony: their start pulses are close (2.67 vs 2.4 ms) and RC6 checks its layout more strictly
  if (decodeNEC(f, d) || decodeSamsung(f, d) || decodeRC6(f, d) || decodeSony(f, d) || decodeRC5(f, d)) return d;
  return Decoded();
}

// The 32 data bits of an NEC or Samsung frame read in the order they are sent, first bit as the highest.
// For Samsung Power (address 0x07, command 0x02) this is the widely quoted 0xE0E040BF.
inline uint32_t bitsInSendOrder(const Raw &f, uint32_t zero = 550, uint32_t one = 1650) {
  uint32_t v = 0, split = (zero + one) / 2;
  for (size_t b = 0; b < 32 && 3 + 2 * b < f.size(); b++) v = (v << 1) | (f[3 + 2 * b] >= split ? 1 : 0);
  return v;
}

// ------------------------------------------------------------------ encoders (to raw timings)
inline void pushDistanceBits(Raw &r, uint64_t v, int count, uint16_t mark, uint16_t zero, uint16_t one) {
  for (int b = 0; b < count; b++) { r.push_back(mark); r.push_back(((v >> b) & 1) ? one : zero); }
}

inline Raw encodeNEC(uint32_t addr, uint8_t cmd) {
  Raw r = {9000, 4500};
  uint32_t a = addr <= 0xFF ? (addr | ((uint8_t)~addr << 8)) : (addr & 0xFFFF);
  uint64_t v = a | ((uint32_t)cmd << 16) | ((uint32_t)(uint8_t)~cmd << 24);
  pushDistanceBits(r, v, 32, 560, 560, 1690);
  r.push_back(560);
  return r;
}

inline Raw encodeNECRepeat() { return Raw{9000, 2250, 560}; }

inline Raw encodeSamsung(uint8_t addr, uint8_t cmd) {
  Raw r = {4500, 4500};
  uint64_t v = addr | ((uint32_t)addr << 8) | ((uint32_t)cmd << 16) | ((uint32_t)(uint8_t)~cmd << 24);
  pushDistanceBits(r, v, 32, 550, 550, 1650);
  r.push_back(550);
  return r;
}

inline Raw encodeSony(uint32_t cmd, uint32_t addr, int bits) {
  Raw r = {2400, 600};
  uint32_t v = (cmd & 0x7F) | (addr << 7);
  for (int b = 0; b < bits; b++) {
    r.push_back(((v >> b) & 1) ? 1200 : 600);
    if (b < bits - 1) r.push_back(600);
  }
  return r;
}

// From a row of half-units (1 = "on") to timings, dropping the "off" at the start and at the end.
inline Raw fromUnits(const std::vector<uint8_t> &u, uint16_t unit) {
  Raw r;
  size_t i = 0;
  while (i < u.size() && u[i] == 0) i++;
  while (i < u.size()) {
    uint8_t lv = u[i];
    size_t j = i;
    while (j < u.size() && u[j] == lv) j++;
    r.push_back((uint16_t)((j - i) * unit));
    i = j;
  }
  if (!r.empty() && r.size() % 2 == 0) r.pop_back();
  return r;
}

inline Raw encodeRC5(uint8_t addr, uint8_t cmd, bool toggle = false) {
  uint32_t v = (1u << 13) | ((cmd & 0x40) ? 0 : (1u << 12)) | ((toggle ? 1u : 0u) << 11) | ((addr & 0x1F) << 6) | (cmd & 0x3F);
  std::vector<uint8_t> u;
  for (int b = 13; b >= 0; b--) {
    bool one = (v >> b) & 1;
    u.push_back(one ? 0 : 1);
    u.push_back(one ? 1 : 0);
  }
  return fromUnits(u, 889);
}

inline Raw encodeRC6(uint8_t addr, uint8_t cmd, bool toggle = false) {
  std::vector<uint8_t> u(6, 1);
  u.push_back(0); u.push_back(0);
  auto halfBits = [&](int b, int h) { for (int j = 0; j < h; j++) u.push_back(b ? 1 : 0); for (int j = 0; j < h; j++) u.push_back(b ? 0 : 1); };
  halfBits(1, 1);
  halfBits(0, 1); halfBits(0, 1); halfBits(0, 1);
  halfBits(toggle ? 1 : 0, 2);
  uint32_t v = ((uint32_t)addr << 8) | cmd;
  for (int b = 15; b >= 0; b--) halfBits((v >> b) & 1, 1);
  return fromUnits(u, 444);
}

// ------------------------------------------------------------------ "second press matches the first"
inline bool sameTiming(uint32_t a, uint32_t b) {
  uint32_t big = a > b ? a : b;
  uint32_t diff = a > b ? a - b : b - a;
  uint32_t tol = big / 4;          // 25%
  if (tol < 200) tol = 200;
  if (big >= FRAME_GAP) tol = big * 2 / 5;   // pauses between frames vary more
  return diff <= tol;
}

inline bool sameFrame(const Raw &a, const Raw &b) {
  if (a.size() != b.size()) return false;
  for (size_t i = 0; i < a.size(); i++)
    if (!sameTiming(a[i], b[i])) return false;
  return true;
}

// True when two catches are the same button. Held-button repeat frames are ignored; a catch with more
// copies of the same frame (Sony sends 3 or more) still matches; long signals are compared piece by piece.
inline bool sameSignal(const Raw &ra, const Raw &rb) {
  Raw a = stripRepeats(ra), b = stripRepeats(rb);
  if (a.empty() || b.empty()) return false;
  if (a.size() == b.size()) {
    bool ok = true;
    for (size_t i = 0; i < a.size() && ok; i++) ok = sameTiming(a[i], b[i]);
    if (ok) return true;
  }
  Decoded da = decode(a), db = decode(b);
  if (da.proto != UNKNOWN && da.proto == db.proto && !da.repeat)
    return da.addr == db.addr && da.cmd == db.cmd && da.bits == db.bits;
  std::vector<Raw> fa = frames(a), fb = frames(b);
  const std::vector<Raw> &lo = fa.size() <= fb.size() ? fa : fb;
  const std::vector<Raw> &hi = fa.size() <= fb.size() ? fb : fa;
  for (size_t i = 0; i < lo.size(); i++)
    if (!sameFrame(lo[i], hi[i])) return false;
  for (size_t i = lo.size(); i < hi.size(); i++)   // extra frames must be copies of the first
    if (!sameFrame(hi[i], hi[0])) return false;
  return true;
}

// How long one send takes (µs), and the wait before sending again while a button is held: a whole
// signal about every 108 ms (as NEC and Samsung remotes do), or the signal plus 40 ms if it is longer.
inline uint32_t durationUs(const Raw &r) {
  uint32_t t = 0;
  for (uint16_t d : r) t += d;
  return t;
}
inline uint32_t repeatPeriodMs(const Raw &r) {
  uint32_t ms = durationUs(r) / 1000 + 40;
  return ms < 108 ? 108 : ms;
}

// ------------------------------------------------------------------ the ready-made Samsung TV remote
// From Flipper-IRDB (TVs/Samsung/Samsung_TV_Full.ir and Samsung.ir, read 2026-11-30): Samsung32,
// address 0x07, one command byte per button, in the order shown on the stick.
struct NamedCode { const char *name; uint8_t cmd; };
static const NamedCode SAMSUNG_TV[] = {
  {"Power", 0x02}, {"Volume up", 0x07}, {"Volume down", 0x0B}, {"Mute", 0x0F}, {"Source", 0x01},
  {"Home", 0x79}, {"Up", 0x60}, {"Down", 0x61}, {"Left", 0x65}, {"Right", 0x62}, {"OK", 0x68},
  {"Back", 0x58}, {"Play", 0x47}, {"Pause", 0x4A}, {"HDMI 1", 0xE9}, {"HDMI 2", 0xBE}, {"HDMI 3", 0xC2},
  {"HDMI 4", 0xC5}, {"Exit", 0x2D}, {"Menu", 0x1A}, {"Channel up", 0x12}, {"Channel down", 0x10},
  {"Power off", 0x98},
};
const uint8_t SAMSUNG_TV_ADDR = 0x07;
const int SAMSUNG_TV_COUNT = sizeof(SAMSUNG_TV) / sizeof(SAMSUNG_TV[0]);

}  // namespace ir
