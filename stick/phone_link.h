
// it, so the host test (hosttest/test_phonelink.cpp) runs the very code the stick runs.
//

// (Web Bluetooth: Chrome on a computer or Android, the Bluefy app on an iPhone; no app of ours) pull the Lift recordings
// off the stick, and send one setting back? The stick advertises a small data service of its own while its Lift app's "Phone link"
// row is open (never the keyboard, never on the keyboard's address: bt.cpp, phonelink.cpp).
//
// The service (128-bit numbers made up for it, 2026-12-03):
//   service  05250000-ebb2-4d84-9965-0874db049499
//   info     05250001-...  read: one short JSON text, "what is here" (name, build, sets, limit, calibrated, version)
//   command  05250002-...  write (with an answer from the radio): one line of text, "<id> <word> [numbers]"
//   reply    05250003-...  notify: the answer to the last command, in pieces (below)
//
// Commands (`id` is 1..255, chosen by the page; every piece of the answer carries it):
//   "7 list"            the sets as JSON (the same text as the stick's page GET /lift)
//   "8 get 12"          recording 12, byte for byte the file GET /lift/get?n=12 gives
//   "9 get 12 from 4096"  the same from byte 4096 on (to fetch again what went missing; the check still covers
//                       the whole file)
//   "10 limit 25"       the slowdown limit (Off/0, 10, 15, 20, 25, 30, 40: the Limit row's steps); the answer is JSON
//   "11 info"           the info text again, as an answer
//   "12 stop"           stops an answer being sent
//   "13 record 20"      (2026-12-04) a silent TEST recording of 5..30 s made now, the stick lying still (marked as a test:
//                       it never reaches the sheet); the answer comes at once ({"recording":20}), the page then asks
//                       "info" until "phase" is "idle" again and "last" is the new number
//   "14 piece 100"      (2026-12-04) the largest piece the stick sends from now on (20..238; 0 = as large as the link
//                       allows), to find out whether a phone's browser copes with large notifications
//   "15 bye"            (2026-12-04) the answer, then Phone link ends: Bluetooth off, Wi-Fi back (the page's "Done")
//
// An answer, as notifications on "reply" (little-endian numbers):
//   start  [1][id][kind][total u32]            kind 'J' JSON text, 'F' a recording file
//   piece  [2][id][offset u32][bytes...]       every byte of the answer once, in order; offset = where it goes
//   end    [3][id][crc32 u32][pieces u32]       crc32 (the zip / PNG one) of ALL `total` bytes
//   error  [4][id][text...]                    the command was refused: why, in words
// The page knows the answer is complete and right when the pieces cover 0..total with no gap and the crc32 of what
// it holds matches the end's. Bluetooth itself does not lose a notification that went out on a link (each packet
// is acknowledged and sent again by the radio); the stick sends a piece again when the stack had no room for it.
#pragma once
#include <stdint.h>
#include <string.h>
#include <stdlib.h>

namespace pl {

static const char *const SERVICE = "05250000-ebb2-4d84-9965-0874db049499";
static const char *const INFO = "05250001-ebb2-4d84-9965-0874db049499";
static const char *const COMMAND = "05250002-ebb2-4d84-9965-0874db049499";
static const char *const REPLY = "05250003-ebb2-4d84-9965-0874db049499";
static const int PROTOCOL = 2;   // 2 (2026-12-04): record, piece, bye; "info" carries phase and last

enum Frame : uint8_t { F_START = 1, F_PIECE = 2, F_END = 3, F_ERROR = 4 };
static const int START_LEN = 7, PIECE_HEAD = 6, END_LEN = 10;
// The largest piece of data a notification can carry: the packet size the link settled on (ATT MTU) less 3 bytes
// for the notification's own head and 6 for the piece's; and no more than fits one radio packet of the longest
// kind (251 bytes, less 4 + 3 + 6 = 238), so a piece never has to be split in two by the radio.
static inline int pieceData(int mtu, int cap = 0) {
  int n = mtu - 3 - PIECE_HEAD;
  if (n > 238) n = 238;
  if (cap > 0 && n > cap) n = cap;
  return n < 1 ? 1 : n;
}
static const int RECORD_MIN_S = 5, RECORD_MAX_S = 30, PIECE_MIN = 20, PIECE_MAX = 238;

// ------------------------------------------------------------------ the check: crc32 (zip, PNG, Ethernet)
static inline uint32_t crc32Update(uint32_t crc, const uint8_t *p, size_t n) {
  crc = ~crc;
  while (n--) {
    crc ^= *p++;
    for (int k = 0; k < 8; k++) crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
  }
  return ~crc;
}

static inline void put32(uint8_t *b, uint32_t v) { b[0] = v; b[1] = v >> 8; b[2] = v >> 16; b[3] = v >> 24; }
static inline uint32_t get32(const uint8_t *b) { return b[0] | (uint32_t)b[1] << 8 | (uint32_t)b[2] << 16 | (uint32_t)b[3] << 24; }

static inline int makeStart(uint8_t *b, uint8_t id, char kind, uint32_t total) {
  b[0] = F_START; b[1] = id; b[2] = (uint8_t)kind; put32(b + 3, total);
  return START_LEN;
}
// a piece: its head written in front of `n` bytes already at b + PIECE_HEAD
static inline int makePieceHead(uint8_t *b, uint8_t id, uint32_t offset, int n) {
  b[0] = F_PIECE; b[1] = id; put32(b + 2, offset);
  return PIECE_HEAD + n;
}
static inline int makeEnd(uint8_t *b, uint8_t id, uint32_t crc, uint32_t pieces) {
  b[0] = F_END; b[1] = id; put32(b + 2, crc); put32(b + 6, pieces);
  return END_LEN;
}
static inline int makeError(uint8_t *b, int cap, uint8_t id, const char *why) {
  b[0] = F_ERROR; b[1] = id;
  int n = (int)strlen(why);
  if (n > cap - 2) n = cap - 2;
  memcpy(b + 2, why, n);
  return 2 + n;
}

// ------------------------------------------------------------------ commands
enum Verb : uint8_t { V_BAD, V_LIST, V_GET, V_LIMIT, V_INFO, V_STOP, V_RECORD, V_PIECE, V_BYE };
struct Command {
  Verb verb = V_BAD;
  uint8_t id = 0;
  int n = 0;            // get: the file number; limit: the percent (0 = Off); record: seconds; piece: bytes (0 = auto)
  uint32_t from = 0;    // get ... from: the first byte wanted
  const char *why = ""; // V_BAD: in words
};

// The Limit row's steps (app_lift.cpp LIMITS): anything else is refused, as the row could never show it.
static inline bool limitOk(int pct) {
  static const int L[] = {0, 10, 15, 20, 25, 30, 40};
  for (int v : L) if (v == pct) return true;
  return false;
}

// a whole number 0..max with nothing else in the word; false otherwise
static inline bool number(const char *s, size_t len, long max, long &out) {
  if (!len || len > 9) return false;
  long v = 0;
  for (size_t i = 0; i < len; i++) {
    if (s[i] < '0' || s[i] > '9') return false;
    v = v * 10 + (s[i] - '0');
  }
  if (v > max) return false;
  out = v;
  return true;
}

// Reads one command line (`len` bytes, not 0-terminated; at most 63 are looked at).
static inline Command parse(const uint8_t *p, size_t len) {
  Command c;
  char b[64];
  if (len > sizeof b - 1) len = sizeof b - 1;
  memcpy(b, p, len);
  b[len] = 0;
  // split into words on spaces
  const char *w[5];
  size_t wl[5];
  int nw = 0;
  for (size_t i = 0; i < len && nw < 5;) {
    while (i < len && b[i] == ' ') i++;
    if (i >= len) break;
    size_t s = i;
    while (i < len && b[i] != ' ') i++;
    w[nw] = b + s;
    wl[nw] = i - s;
    nw++;
  }
  long v;
  if (nw < 2 || !number(w[0], wl[0], 255, v) || v < 1) { c.why = "no id"; return c; }
  c.id = (uint8_t)v;
  auto is = [&](int k, const char *word) { return wl[k] == strlen(word) && !memcmp(w[k], word, wl[k]); };
  if (is(1, "list") && nw == 2) c.verb = V_LIST;
  else if (is(1, "info") && nw == 2) c.verb = V_INFO;
  else if (is(1, "stop") && nw == 2) c.verb = V_STOP;
  else if (is(1, "bye") && nw == 2) c.verb = V_BYE;
  else if (is(1, "record") && nw == 3) {
    if (!number(w[2], wl[2], 999, v) || v < RECORD_MIN_S || v > RECORD_MAX_S) { c.why = "record: 5 to 30 seconds"; return c; }
    c.n = (int)v;
    c.verb = V_RECORD;
  } else if (is(1, "piece") && nw == 3) {
    if (!number(w[2], wl[2], 999, v) || (v != 0 && (v < PIECE_MIN || v > PIECE_MAX))) { c.why = "piece: 0 (auto) or 20 to 238"; return c; }
    c.n = (int)v;
    c.verb = V_PIECE;
  }
  else if (is(1, "get") && (nw == 3 || nw == 5)) {
    if (!number(w[2], wl[2], 999999, v) || v < 1) { c.why = "no such number"; return c; }
    c.n = (int)v;
    if (nw == 5) {
      if (!is(3, "from") || !number(w[4], wl[4], 999999999L, v)) { c.why = "get N from BYTE"; return c; }
      c.from = (uint32_t)v;
    }
    c.verb = V_GET;
  } else if (is(1, "limit") && nw == 3) {
    if (is(2, "off") || is(2, "Off")) v = 0;
    else if (!number(w[2], wl[2], 100, v)) { c.why = "limit: Off, 10, 15, 20, 25, 30 or 40"; return c; }
    if (!limitOk((int)v)) { c.why = "limit: Off, 10, 15, 20, 25, 30 or 40"; return c; }
    c.n = (int)v;
    c.verb = V_LIMIT;
  } else c.why = "unknown command";
  return c;
}

// ------------------------------------------------------------------ one answer being sent, piece by piece
// The stick side: what is left to send of the current answer. The bytes themselves come from the caller (a file
// read or a text held in memory); this only keeps the order, the offsets and the check.
struct Sender {
  bool active = false;
  uint8_t id = 0;
  char kind = 'J';
  uint32_t total = 0, next = 0;   // bytes in all; the next byte to send
  uint32_t crc = 0;               // over bytes 0..next
  uint32_t pieces = 0;
  uint8_t stage = 0;              // 0 start to send, 1 pieces, 2 end to send, 3 done

  void begin(uint8_t id_, char kind_, uint32_t total_) {
    active = true; id = id_; kind = kind_; total = total_; next = 0; crc = 0; pieces = 0; stage = 0;
  }
  // from a later byte (get ... from): the bytes before it are taken into the check by the caller (`skipCrc`)
  void startAt(uint32_t from, uint32_t crcOfSkipped) { next = from > total ? total : from; crc = crcOfSkipped; }
  // a piece of `n` bytes at offset `next` went out
  void sent(const uint8_t *data, int n) {
    crc = crc32Update(crc, data, n);
    next += n;
    pieces++;
    if (next >= total) stage = 2;
  }
};

// ------------------------------------------------------------------ the receiving side (the page does the same in
// JavaScript; this one is for the host test, and documents it)
struct Receiver {
  uint8_t id = 0;
  char kind = 0;
  bool started = false, ended = false, error = false, resuming = false;
  uint32_t total = 0, endCrc = 0, endPieces = 0, pieces = 0;
  uint32_t have = 0;        // bytes 0..have are in hand with no gap
  bool gap = false;         // a piece came that did not follow on
  uint8_t *buf = nullptr;
  ~Receiver() { free(buf); }
  // after a gap: the next answer (to "get N from have", sent with a new id) carries on from `have`
  void resume(uint8_t newId) { id = newId; gap = false; ended = false; resuming = true; }
  // one notification; false = not for this answer (another id) or nonsense
  bool take(const uint8_t *p, int n) {
    if (n < 2 || p[1] != id) return false;
    switch (p[0]) {
      case F_START: {
        if (n != START_LEN) return false;
        uint32_t t = get32(p + 3);
        if (resuming && buf && t == total) { resuming = false; return true; }   // the bytes in hand stay
        resuming = false;
        kind = (char)p[2]; total = t;
        free(buf);
        buf = (uint8_t *)malloc(total ? total : 1);
        started = true; have = 0; pieces = 0; gap = false; ended = false;
        return true;
      }
      case F_PIECE: {
        if (!started || n < PIECE_HEAD) return false;
        uint32_t off = get32(p + 2), len = n - PIECE_HEAD;
        if (off != have || off + len > total) { gap = true; return true; }   // the page then asks "get N from have"
        memcpy(buf + off, p + PIECE_HEAD, len);
        have += len;
        pieces++;
        return true;
      }
      case F_END:
        if (n != END_LEN) return false;
        endCrc = get32(p + 2); endPieces = get32(p + 6); ended = true;
        return true;
      case F_ERROR: error = true; return true;
    }
    return false;
  }
  bool complete() const { return started && ended && !gap && have == total; }
  bool right() const { return complete() && crc32Update(0, buf, total) == endCrc; }
};

}  // namespace pl
