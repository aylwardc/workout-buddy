
// Arduino in it, so the same code is tested on service (hosttest/test_door.cpp) and runs on the stick:
//   - SHA-256 and HMAC-SHA256 (written out here: the same on both; about 10 MB a second on the stick);
//   - the texts that are signed (they must match stick-server/door.py letter for letter);
//   - checking service's proof, a reply's signature and an update offer;
//   - whether to take service's time;
//   - whether an update may be pulled now, and the trial period's decision after one.
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <string>

namespace ds {

// ------------------------------------------------------------------ SHA-256 (FIPS 180-4)
struct Sha256 {
  uint32_t h[8];
  uint8_t buf[64];
  uint64_t total = 0;
  size_t used = 0;
  Sha256() { reset(); }
  void reset() {
    static const uint32_t H0[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                                   0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
    memcpy(h, H0, sizeof h);
    total = 0;
    used = 0;
  }
  static uint32_t ror(uint32_t x, int n) { return (x >> n) | (x << (32 - n)); }
  void block(const uint8_t *p) {
    static const uint32_t K[64] = {
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};
    uint32_t w[64];
    for (int i = 0; i < 16; i++) w[i] = (uint32_t)p[i * 4] << 24 | (uint32_t)p[i * 4 + 1] << 16 | (uint32_t)p[i * 4 + 2] << 8 | p[i * 4 + 3];
    for (int i = 16; i < 64; i++) {
      uint32_t s0 = ror(w[i - 15], 7) ^ ror(w[i - 15], 18) ^ (w[i - 15] >> 3);
      uint32_t s1 = ror(w[i - 2], 17) ^ ror(w[i - 2], 19) ^ (w[i - 2] >> 10);
      w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], k = h[7];
    for (int i = 0; i < 64; i++) {
      uint32_t t1 = k + (ror(e, 6) ^ ror(e, 11) ^ ror(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i];
      uint32_t t2 = (ror(a, 2) ^ ror(a, 13) ^ ror(a, 22)) + ((a & b) ^ (a & c) ^ (b & c));
      k = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + t2;
    }
    h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e; h[5] += f; h[6] += g; h[7] += k;
  }
  void add(const void *data, size_t n) {
    const uint8_t *p = (const uint8_t *)data;
    total += n;
    while (n) {
      if (used == 0 && n >= 64) { block(p); p += 64; n -= 64; continue; }
      size_t k = 64 - used < n ? 64 - used : n;
      memcpy(buf + used, p, k);
      used += k; p += k; n -= k;
      if (used == 64) { block(buf); used = 0; }
    }
  }
  void add(const std::string &s) { add(s.data(), s.size()); }
  void finish(uint8_t out[32]) {
    uint64_t bits = total * 8;
    uint8_t pad = 0x80;
    add(&pad, 1);
    uint8_t z = 0;
    while (used != 56) add(&z, 1);
    uint8_t len[8];
    for (int i = 0; i < 8; i++) len[i] = (uint8_t)(bits >> (56 - 8 * i));
    add(len, 8);
    for (int i = 0; i < 8; i++) { out[i * 4] = h[i] >> 24; out[i * 4 + 1] = h[i] >> 16; out[i * 4 + 2] = h[i] >> 8; out[i * 4 + 3] = h[i]; }
  }
};

inline std::string hex(const uint8_t *p, size_t n) {
  static const char *D = "0123456789abcdef";
  std::string s;
  s.reserve(n * 2);
  for (size_t i = 0; i < n; i++) { s += D[p[i] >> 4]; s += D[p[i] & 15]; }
  return s;
}
// Hex letters to bytes; false unless exactly `n` bytes of lowercase or uppercase hex.
inline bool unhex(const std::string &s, uint8_t *out, size_t n) {
  if (s.size() != n * 2) return false;
  for (size_t i = 0; i < n; i++) {
    int v = 0;
    for (int j = 0; j < 2; j++) {
      char c = s[i * 2 + j];
      int d = c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
      if (d < 0) return false;
      v = v * 16 + d;
    }
    out[i] = (uint8_t)v;
  }
  return true;
}

inline std::string sha256hex(const void *data, size_t n) {
  Sha256 s;
  s.add(data, n);
  uint8_t d[32];
  s.finish(d);
  return hex(d, 32);
}

inline std::string hmacHex(const uint8_t *key, size_t keyLen, const std::string &msg) {
  uint8_t k[64] = {0};
  if (keyLen > 64) { Sha256 s; s.add(key, keyLen); s.finish(k); }
  else memcpy(k, key, keyLen);
  uint8_t ipad[64], opad[64];
  for (int i = 0; i < 64; i++) { ipad[i] = k[i] ^ 0x36; opad[i] = k[i] ^ 0x5c; }
  Sha256 in;
  in.add(ipad, 64);
  in.add(msg);
  uint8_t d[32];
  in.finish(d);
  Sha256 out;
  out.add(opad, 64);
  out.add(d, 32);
  out.finish(d);
  return hex(d, 32);
}

// Compares two strings in a time that does not depend on where they first differ.
inline bool same(const std::string &a, const std::string &b) {
  if (a.size() != b.size()) return false;
  uint8_t x = 0;
  for (size_t i = 0; i < a.size(); i++) x |= (uint8_t)(a[i] ^ b[i]);
  return x == 0;
}

// ------------------------------------------------------------------ what is signed (door.py has the same)
// HMAC-SHA256 fed in pieces (a 1 MB recording or a 32 KB piece of a program is never copied to sign it).
struct Hmac {
  Sha256 in, out;
  void begin(const uint8_t *key, size_t keyLen) {
    uint8_t k[64] = {0};
    if (keyLen > 64) { Sha256 s; s.add(key, keyLen); s.finish(k); }
    else memcpy(k, key, keyLen);
    uint8_t pad[64];
    in.reset();
    out.reset();
    for (int i = 0; i < 64; i++) pad[i] = k[i] ^ 0x36;
    in.add(pad, 64);
    for (int i = 0; i < 64; i++) pad[i] = k[i] ^ 0x5c;
    out.add(pad, 64);
  }
  void add(const void *p, size_t n) { in.add(p, n); }
  void add(const std::string &s) { in.add(s); }
  void finish(uint8_t d[32]) {
    in.finish(d);
    out.add(d, 32);
    out.finish(d);
  }
};

// The door key is never used directly: two keys are made from it, one for every signature (HMAC) and one for
// sealing bodies (AES-256), each HMAC(door key, its own label). door.py makes the same two.
struct Key { uint8_t mac[32], enc[32]; bool ok = false; };
inline Key keyFrom(const char *hex64) {
  Key k;
  uint8_t raw[32];
  k.ok = hex64 && unhex(hex64, raw, 32);
  if (!k.ok) return k;
  Hmac h;
  h.begin(raw, 32); h.add(std::string("door-key:mac")); h.finish(k.mac);
  h.begin(raw, 32); h.add(std::string("door-key:enc")); h.finish(k.enc);
  memset(raw, 0, sizeof raw);
  return k;
}
inline std::string mac(const Key &k, const std::string &msg) { return hmacHex(k.mac, 32, msg); }

// ------------------------------------------------------------------ AES-256 (FIPS 197), encryption only (CTR needs no more)
struct Aes256 {
  uint8_t rk[240];
  static uint8_t sbox(uint8_t x) {
    static const uint8_t S[256] = {
        0x63, 0x7c, 0x77, 0x7b, 0xf2, 0x6b, 0x6f, 0xc5, 0x30, 0x01, 0x67, 0x2b, 0xfe, 0xd7, 0xab, 0x76, 0xca, 0x82, 0xc9, 0x7d, 0xfa, 0x59, 0x47, 0xf0,
        0xad, 0xd4, 0xa2, 0xaf, 0x9c, 0xa4, 0x72, 0xc0, 0xb7, 0xfd, 0x93, 0x26, 0x36, 0x3f, 0xf7, 0xcc, 0x34, 0xa5, 0xe5, 0xf1, 0x71, 0xd8, 0x31, 0x15,
        0x04, 0xc7, 0x23, 0xc3, 0x18, 0x96, 0x05, 0x9a, 0x07, 0x12, 0x80, 0xe2, 0xeb, 0x27, 0xb2, 0x75, 0x09, 0x83, 0x2c, 0x1a, 0x1b, 0x6e, 0x5a, 0xa0,
        0x52, 0x3b, 0xd6, 0xb3, 0x29, 0xe3, 0x2f, 0x84, 0x53, 0xd1, 0x00, 0xed, 0x20, 0xfc, 0xb1, 0x5b, 0x6a, 0xcb, 0xbe, 0x39, 0x4a, 0x4c, 0x58, 0xcf,
        0xd0, 0xef, 0xaa, 0xfb, 0x43, 0x4d, 0x33, 0x85, 0x45, 0xf9, 0x02, 0x7f, 0x50, 0x3c, 0x9f, 0xa8, 0x51, 0xa3, 0x40, 0x8f, 0x92, 0x9d, 0x38, 0xf5,
        0xbc, 0xb6, 0xda, 0x21, 0x10, 0xff, 0xf3, 0xd2, 0xcd, 0x0c, 0x13, 0xec, 0x5f, 0x97, 0x44, 0x17, 0xc4, 0xa7, 0x7e, 0x3d, 0x64, 0x5d, 0x19, 0x73,
        0x60, 0x81, 0x4f, 0xdc, 0x22, 0x2a, 0x90, 0x88, 0x46, 0xee, 0xb8, 0x14, 0xde, 0x5e, 0x0b, 0xdb, 0xe0, 0x32, 0x3a, 0x0a, 0x49, 0x06, 0x24, 0x5c,
        0xc2, 0xd3, 0xac, 0x62, 0x91, 0x95, 0xe4, 0x79, 0xe7, 0xc8, 0x37, 0x6d, 0x8d, 0xd5, 0x4e, 0xa9, 0x6c, 0x56, 0xf4, 0xea, 0x65, 0x7a, 0xae, 0x08,
        0xba, 0x78, 0x25, 0x2e, 0x1c, 0xa6, 0xb4, 0xc6, 0xe8, 0xdd, 0x74, 0x1f, 0x4b, 0xbd, 0x8b, 0x8a, 0x70, 0x3e, 0xb5, 0x66, 0x48, 0x03, 0xf6, 0x0e,
        0x61, 0x35, 0x57, 0xb9, 0x86, 0xc1, 0x1d, 0x9e, 0xe1, 0xf8, 0x98, 0x11, 0x69, 0xd9, 0x8e, 0x94, 0x9b, 0x1e, 0x87, 0xe9, 0xce, 0x55, 0x28, 0xdf,
        0x8c, 0xa1, 0x89, 0x0d, 0xbf, 0xe6, 0x42, 0x68, 0x41, 0x99, 0x2d, 0x0f, 0xb0, 0x54, 0xbb, 0x16};
    return S[x];
  }
  static uint8_t xt(uint8_t x) { return (uint8_t)((x << 1) ^ ((x & 0x80) ? 0x1b : 0)); }
  void setKey(const uint8_t key[32]) {
    memcpy(rk, key, 32);
    uint8_t rcon = 1;
    for (int i = 8; i < 60; i++) {
      uint8_t t[4] = {rk[(i - 1) * 4], rk[(i - 1) * 4 + 1], rk[(i - 1) * 4 + 2], rk[(i - 1) * 4 + 3]};
      if (i % 8 == 0) {
        uint8_t a = t[0];
        t[0] = sbox(t[1]) ^ rcon; t[1] = sbox(t[2]); t[2] = sbox(t[3]); t[3] = sbox(a);
        rcon = xt(rcon);
      } else if (i % 8 == 4) {
        for (int j = 0; j < 4; j++) t[j] = sbox(t[j]);
      }
      for (int j = 0; j < 4; j++) rk[i * 4 + j] = rk[(i - 8) * 4 + j] ^ t[j];
    }
  }
  void encrypt(const uint8_t in[16], uint8_t out[16]) const {
    uint8_t s[16];
    for (int i = 0; i < 16; i++) s[i] = in[i] ^ rk[i];
    for (int r = 1; r <= 14; r++) {
      uint8_t t[16];
      for (int i = 0; i < 16; i++) t[i] = sbox(s[(i + 4 * (i % 4)) % 16]);   // SubBytes and ShiftRows
      if (r < 14) {
        for (int c = 0; c < 4; c++) {   // MixColumns
          uint8_t *p = t + 4 * c, a0 = p[0], a1 = p[1], a2 = p[2], a3 = p[3], all = a0 ^ a1 ^ a2 ^ a3;
          p[0] ^= all ^ xt(a0 ^ a1); p[1] ^= all ^ xt(a1 ^ a2); p[2] ^= all ^ xt(a2 ^ a3); p[3] ^= all ^ xt(a3 ^ a0);
        }
      }
      for (int i = 0; i < 16; i++) s[i] = t[i] ^ rk[r * 16 + i];
    }
    memcpy(out, s, 16);
  }
};

// AES-256 in counter mode: the 16-byte nonce is the first counter block, counted up as one 128-bit big-endian
// number (the same as Python's cryptography and openssl's aes-256-ctr).
struct Ctr {
  Aes256 aes;
  uint8_t ctr[16], ks[16];
  int used = 16;
  void start(const uint8_t key[32], const uint8_t nonce[16]) { aes.setKey(key); memcpy(ctr, nonce, 16); used = 16; }
  void apply(uint8_t *p, size_t n) {
    for (size_t i = 0; i < n; i++) {
      if (used == 16) {
        aes.encrypt(ctr, ks);
        for (int j = 15; j >= 0 && ++ctr[j] == 0; j--) {}
        used = 0;
      }
      p[i] ^= ks[used++];
    }
  }
};

// ------------------------------------------------------------------ sealed bodies (SPEC section 12)
// Every body through the door, both ways, is sealed: 16 bytes of fresh random nonce, the body encrypted with
// AES-256-CTR under the enc key, then 32 bytes of HMAC-SHA256 (mac key) over the label, a newline, the nonce and
// the encrypted body (encrypt-then-MAC). The label binds a sealed body to its own call, so it can't be moved to
// another one: "door-seal:up|" session "|" count "|" METHOD "|" address for what the stick sends, and
// "door-seal:down|" session "|" count "|" status "|" address for what service answers (the address carries an
// update piece's offer and position). An empty body is sent empty (nothing to hide).
const size_t SEAL_EXTRA = 48;
inline std::string sealUp(const std::string &session, uint32_t count, const char *method, const std::string &target) {
  return "door-seal:up|" + session + "|" + std::to_string(count) + "|" + method + "|" + target;
}
inline std::string sealDown(const std::string &session, uint32_t count, int status, const std::string &target) {
  return "door-seal:down|" + session + "|" + std::to_string(count) + "|" + std::to_string(status) + "|" + target;
}
inline void sealTag(const Key &k, const std::string &label, const uint8_t *nonceAndCt, size_t n, uint8_t tag[32]) {
  Hmac h;
  h.begin(k.mac, 32);
  h.add(label);
  h.add("\n", 1);
  h.add(nonceAndCt, n);
  h.finish(tag);
}
// `out` holds n + SEAL_EXTRA bytes (it may not overlap `plain`).
inline void seal(const Key &k, const std::string &label, const uint8_t nonce[16], const uint8_t *plain, size_t n, uint8_t *out) {
  memcpy(out, nonce, 16);
  if (n) memcpy(out + 16, plain, n);
  Ctr c;
  c.start(k.enc, nonce);
  c.apply(out + 16, n);
  sealTag(k, label, out, 16 + n, out + 16 + n);
}
// Checks the tag first; only then decrypts, in place: the plain body is at in + 16 afterwards. Returns its length,
// or -1 (too short, or the tag does not fit: altered, moved to another call, or not sealed at all).
inline long unseal(const Key &k, const std::string &label, uint8_t *in, size_t m) {
  if (!k.ok || m < SEAL_EXTRA) return -1;
  uint8_t tag[32];
  sealTag(k, label, in, m - 32, tag);
  uint8_t x = 0;
  for (int i = 0; i < 32; i++) x |= (uint8_t)(tag[i] ^ in[m - 32 + i]);
  if (x) return -1;
  Ctr c;
  c.start(k.enc, in);
  c.apply(in + 16, m - SEAL_EXTRA);
  return (long)(m - SEAL_EXTRA);
}

// The stick's hello: the door answers only a hello signed by the stick.
inline std::string whoMessage(const std::string &nonce, const std::string &stick) { return "door-who:" + nonce + "|" + stick; }
// service's proof: it knows the key, and the session and time it gives belong to this nonce.
inline std::string helloMessage(const std::string &nonce, const std::string &session, const std::string &timeMs) {
  return "door-hello:" + nonce + "|" + session + "|" + timeMs;
}
// The purpose word of a call, from its path.
inline const char *purposeOf(const std::string &path) {
  if (path.compare(0, 10, "/door/ask/") == 0) return "ask";
  if (path == "/door/lift") return "lift";
  if (path == "/door/update") return "check";
  if (path == "/door/update/file") return "file";
  return "none";
}
// `target` is the path with its query, as sent. `bodySha` = sha256hex of the body ("" body included).
inline std::string callMessage(const std::string &session, uint32_t count, const char *method, const std::string &target,
                               const std::string &ctype, const std::string &stick, const std::string &age,
                               const std::string &bodySha) {
  std::string path = target.substr(0, target.find('?'));
  return std::string("door-call:") + purposeOf(path) + "|" + session + "|" + std::to_string(count) + "|" + method + "|" +
         target + "|" + ctype + "|" + stick + "|" + age + "|" + bodySha;
}
inline std::string replyMessage(const std::string &session, uint32_t count, int status, const std::string &bodySha) {
  return "door-reply:" + session + "|" + std::to_string(count) + "|" + std::to_string(status) + "|" + bodySha;
}
inline std::string offerMessage(const std::string &sha, uint32_t size, const std::string &build) {
  return "door-update:" + sha + "|" + std::to_string(size) + "|" + build;
}

inline bool isHex(const std::string &s, size_t n) {
  if (s.size() != n) return false;
  for (char c : s) if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
  return true;
}

// ------------------------------------------------------------------ checks
// service's answer to the hello: proof, session (32 hex), time (ms since 1970, as written). True = believe it.
inline bool helloGood(const Key &k, const std::string &nonce, const std::string &proof, const std::string &session,
                      const std::string &timeMs) {
  if (!k.ok || !isHex(session, 32) || !isHex(proof, 64) || timeMs.empty() || timeMs.size() > 15) return false;
  for (char c : timeMs) if (c < '0' || c > '9') return false;
  return same(proof, mac(k, helloMessage(nonce, session, timeMs)));
}
inline bool replyGood(const Key &k, const std::string &session, uint32_t count, int status, const std::string &bodySha,
                      const std::string &given) {
  return k.ok && isHex(given, 64) && same(given, mac(k, replyMessage(session, count, status, bodySha)));
}

struct Offer {
  std::string build, sha, sig;
  uint32_t size = 0;
};
// An offer is believed only with its signature right, a sane size (a program slot is 3.0 MB) and a build that is
// not the one running.
enum OfferVerdict { OFFER_NONE, OFFER_SAME, OFFER_BAD, OFFER_TAKE };
inline OfferVerdict judgeOffer(const Key &k, const Offer &o, const std::string &running, uint32_t slotBytes) {
  if (o.sha.empty() && o.build.empty()) return OFFER_NONE;
  if (!isHex(o.sha, 64) || !isHex(o.sig, 64) || o.size < 1024 || o.size > slotBytes || o.build.empty() || o.build.size() > 40)
    return OFFER_BAD;
  if (!same(o.sig, mac(k, offerMessage(o.sha, o.size, o.build)))) return OFFER_BAD;
  if (o.build == running) return OFFER_SAME;
  return OFFER_TAKE;
}

// Take service's time (only after its proof was believed) when the stick has none or its own is more than 2 s off.
// `ownMs`, `doorMs`: ms since 1970. `rttMs`: how long the hello took (half of it is added to service's time).
inline bool takeTime(bool known, int64_t ownMs, int64_t doorMs, uint32_t rttMs, int64_t *setTo) {
  int64_t t = doorMs + rttMs / 2;
  *setTo = t;
  if (!known) return true;
  int64_t d = ownMs - t;
  if (d < 0) d = -d;
  return d > 2000;
}

// ------------------------------------------------------------------ when an update may be pulled
struct Idle {
  bool away;          // not on the home Wi-Fi (or the test switch says to behave as if away)
  bool online;        // on some Wi-Fi
  bool onClock;       // the clock is the app on screen
  bool dark;          // the screen is dark
  bool quiet;         // nothing playing, ringing, recording (an ask or Lift), no message up
  bool guardOff;      // the door alarm is off
  bool btOff;         // Bluetooth is off
  int battery;        // percent (-1 unknown)
  bool asked;         // Settings > Check for update was pressed (then the screen and the app do not matter)
};
// "" = may pull now; otherwise why not (for GET /state and the Settings row).
inline const char *mayPull(const Idle &i) {
  if (!i.away) return "at home (ota.sh sends updates there)";
  if (!i.online) return "no Wi-Fi";
  if (!i.guardOff) return "door alarm on";
  if (!i.btOff) return "Bluetooth on";
  if (i.battery >= 0 && i.battery <= 30) return "battery 30 % or less";
  if (i.battery < 0) return "battery unknown";
  if (!i.quiet) return "busy (sound, recording or message)";
  if (i.asked) return "";
  if (!i.onClock) return "not on the clock";
  if (!i.dark) return "screen lit";
  return "";
}

// ------------------------------------------------------------------ the trial period after an update
// A program pulled through the door runs on trial: it must get a proved hello from the door, or join the home
// Wi-Fi, within `trialMs` (5 minutes) of starting, else it goes back to the program before it by itself. A program

// net.cpp's gate) only while the program is still unconfirmed.
enum Trial { T_WAIT, T_KEEP, T_GO_BACK };
inline Trial trialDecide(bool pulled, uint32_t msRunning, bool online, bool onHome, bool doorProved,
                         bool radioOffOnPurpose, uint32_t trialMs, uint32_t homeMs) {
  if (online && (onHome || doorProved || !pulled)) return T_KEEP;
  if (radioOffOnPurpose) return T_WAIT;   // Wi-Fi off on purpose (Bluetooth): the clock restarts when it comes back
  return msRunning > (pulled ? trialMs : homeMs) ? T_GO_BACK : T_WAIT;
}

}  // namespace ds
