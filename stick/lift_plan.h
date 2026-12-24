// lift_plan.h: the Lift app's plan, with no hardware in it (host-tested: hosttest/test_liftplan.cpp). 2026-12-03,

//

// order to do them (exercise, weight, sets, reps, limit). service reads and checks it (stick-server/sheet.py) and
// hands the stick a small JSON of it. Here:
//   - reading that JSON (parse);
//   - which set is next, and moving on after a set (afterSet): set 1, 2, 3 of the exercise, then the next exercise
//     not done yet, then "plan done". A set counts as done only when the stick counted reps in it (a set where the
//     stick fell off, or nothing was found, is done again under the same label);
//   - another exercise of the plan chosen by hand (other): he does them out of order, or skips one;
//   - a plan replaced half-way through a workout (replace): sets done so far stay with the exercises of the same name;
//   - a new day starts the plan from the top (newDay);
//   - the label each recording carries (labelFor: lift_fifo.h LiftLabel; no label, no recording since 2026-12-13b);
//   - when the stick asks for the plan (askDue, 2026-12-13b);
//   - which recordings the stick may free once service holds them (toFree: the newest three are always kept).
#pragma once
#include <stdint.h>
#include <string.h>
#include <ctype.h>
#include <memory>
#include <new>
#include <string>
#include <vector>
#include "json_mini.h"
#include "lift_fifo.h"

namespace pln {

static const int MAX_ITEMS = 64;
static const int LEGACY_ITEMS = 16;
inline const char *requestPath(bool fresh, bool resume = false) {
  if (resume) return fresh ? "/lift/plan?rows=64&resume=16&fresh=1" : "/lift/plan?rows=64&resume=16";
  return fresh ? "/lift/plan?rows=64&fresh=1" : "/lift/plan?rows=64";
}
static const int NAME_BYTES = 33;              // with its ending zero (service allows 32 letters)
static const uint16_t NO_WEIGHT = 0xFFFF;

struct Item {
  uint16_t weightTenths = NO_WEIGHT;           // tenths of a pound
  char name[NAME_BYTES] = {0};
  uint8_t sets = 1;
  uint8_t reps = 0;                            // 0 = not given
  int8_t limit = -1;                           // -1 = not given (the Limit row), 0 = Off, else 10..40
};

struct Plan {
  int n = 0;
  Item items[MAX_ITEMS];
  uint32_t read = 0;                           // when service read it (seconds since 1970)
  uint32_t id = 0;                             // service's id of its contents (8 hex letters)
  bool stale = false;                          // service could not read the sheet and gave its last copy
  // Reply metadata for a one-time recovery. Neither field is needed in NVS.
  uint32_t prefixId = 0;
  uint32_t day = 0;                            // yyyy-mm-dd from the reply, as yyyymmdd
};

// Where he is in the plan. Kept across restarts (NVS, as these bytes).
#pragma pack(push, 1)
template <int Rows> struct ProgressFor {
  uint32_t planId = 0;
  uint32_t day = 0;                            // yyyymmdd of the last set done (0 = none yet)
  uint8_t done[Rows] = {0};                    // sets done of each item
  int8_t cur = 0;                              // the current item; -1 = the plan is done
  uint8_t chosen = 0;                          // the current item was picked by hand (stays even when its sets are done)
};
#pragma pack(pop)
using Progress = ProgressFor<MAX_ITEMS>;
using OldProgress = ProgressFor<LEGACY_ITEMS>;
static_assert(sizeof(OldProgress) == 26, "legacy Lift progress");

inline bool sameName(const char *a, const char *b) {
  while (*a && *b) {
    if (tolower((unsigned char)*a) != tolower((unsigned char)*b)) return false;
    a++, b++;
  }
  return !*a && !*b;
}

// Read the two flat objects (reply and item) in place, in any field order. A JSON
// tree for 64 rows would take many times the size of the network buffer.
// Only a complete candidate can reach the caller. The old NVS string predates count.
struct PlanReader : js::Parser {
  PlanReader(const char *data, size_t len) : js::Parser{data, data + len} {}
  bool take(char c) {
    ws();
    if (p == end || *p != c) return false;
    ++p;
    return true;
  }
  bool string(std::string &s, size_t maxLen) {
    ws();
    if (p == end || *p != '"') return false;
    // Bound allocations even for a broken reply, and reject invalid JSON escapes.
    const char *q = p + 1;
    while (q < end && *q != '"') {
      if (size_t(q - p) > maxLen * 6 || (unsigned char)*q < 32) return false;
      if (*q++ != '\\') continue;
      if (q == end || !*q || !strchr("\"\\/bfnrtu", *q)) return false;
      if (*q++ == 'u')
        for (int i = 0; i < 4; ++i) if (q == end || !isxdigit((unsigned char)*q++)) return false;
    }
    s.clear();
    return str(s) && s.size() <= maxLen && s.find('\0') == std::string::npos;
  }
  // Field index, or -1 for an unknown or repeated key.
  template <size_t N> int field(const char *const (&keys)[N], unsigned &seen) {
    std::string key;
    if (!string(key, 16) || !take(':')) return -1;
    ws();
    for (size_t i = 0; i < N; ++i) {
      if (key != keys[i] || (seen & (1u << i))) continue;
      seen |= 1u << i;
      return (int)i;
    }
    return -1;
  }
  bool digit() const { return p < end && *p >= '0' && *p <= '9'; }
  bool hexId(uint32_t &id) {
    std::string s;
    if (!string(s, 8) || s.size() != 8) return false;
    for (unsigned char c : s) if (!isxdigit(c)) return false;
    id = (uint32_t)strtoul(s.c_str(), nullptr, 16);
    return true;
  }
  static uint32_t replyDay(const std::string &s) {
    if (s.size() != 10 || s[4] != '-' || s[7] != '-') return 0;
    uint32_t day = 0;
    for (size_t i = 0; i < s.size(); ++i) {
      if (i == 4 || i == 7) continue;
      if (s[i] < '0' || s[i] > '9') return 0;
      day = day * 10 + (s[i] - '0');
    }
    return day;
  }
  bool integer(uint32_t &v) {
    if (!digit()) return false;
    v = *p++ - '0';
    if (!v) return true;   // another digit here would fail the following delimiter
    while (digit()) {
      unsigned d = *p++ - '0';
      if (v > (UINT32_MAX - d) / 10) return false;
      v = v * 10 + d;
    }
    return true;
  }
  bool weight(uint16_t &tenths) {
    const char *start = p;
    uint32_t whole;
    if (!integer(whole)) return false;
    if (lit(".")) {
      if (!digit()) return false;
      while (digit()) ++p;
    }
    if (lit("e") || lit("E")) {
      if (!lit("-")) lit("+");
      if (!digit()) return false;
      while (digit()) ++p;
    }
    if (p - start > 32) return false;
    double w = strtod(std::string(start, p).c_str(), nullptr);
    if (!(w >= 0 && w <= 1000)) return false;
    tenths = (uint16_t)(w * 10 + 0.5);
    return true;
  }
  bool row(Item &x) {
    static const char *const keys[] = {"exercise", "sets", "weight", "reps", "limit"};
    if (!take('{')) return false;
    unsigned seen = 0;
    do {
      uint32_t v;
      std::string name;
      switch (field(keys, seen)) {
        case 0:
          if (!string(name, NAME_BYTES - 1) || name.find_first_not_of(' ') == std::string::npos) return false;
          for (unsigned char c : name) if (c < 32 || c >= 127) return false;
          memcpy(x.name, name.c_str(), name.size() + 1);
          break;
        case 1: if (!integer(v) || v < 1 || v > 20) return false; x.sets = v; break;
        case 2: if (!weight(x.weightTenths)) return false; break;
        case 3: if (!integer(v) || v < 1 || v > 50) return false; x.reps = v; break;
        case 4: if (!integer(v) || (v && (v < 10 || v > 40))) return false; x.limit = v; break;
        default: return false;
      }
    } while (take(','));
    return take('}') && (seen & 3) == 3;
  }
  bool read(Plan &out, bool *legacyOmissions, std::string *why) {
    static const char *const keys[] = {"ok", "id", "read", "items", "count", "left_out", "stale", "from", "day", "why", "prefix_id"};
    if (!take('{')) return false;
    unsigned seen = 0;
    bool ok = false;
    uint32_t count = 0, left = 0;
    std::string msg;
    do {
      std::string s;
      switch (field(keys, seen)) {
        case 0: ok = lit("true"); if (!ok && !lit("false")) return false; break;
        case 1: if (!hexId(out.id)) return false; break;
        case 2: if (!integer(out.read) || !out.read) return false; break;
        case 3:
          if (!take('[')) return false;
          if (take(']')) break;
          do {
            if (out.n >= (legacyOmissions ? LEGACY_ITEMS : MAX_ITEMS) || !row(out.items[out.n])) return false;
            ++out.n;
          } while (take(','));
          if (!take(']')) return false;
          break;
        case 4: if (!integer(count)) return false; break;
        case 5: if (!integer(left)) return false; break;
        case 6: out.stale = lit("true"); if (!out.stale && !lit("false")) return false; break;
        case 7: if (!string(s, 128)) return false; break;
        case 8: if (!string(s, 128)) return false; out.day = replyDay(s); break;
        case 9: if (!string(msg, 160)) return false; break;
        case 10: if (legacyOmissions || !hexId(out.prefixId)) return false; break;
        default: return false;
      }
    } while (take(','));
    if (!take('}')) return false;
    ws();
    if (p != end) return false;
    if (!ok) {
      if (why && !msg.empty()) *why = msg;
      return false;
    }
    if ((seen & 15) != 15) return false;   // ok, id, read and items
    if ((seen & (1u << 10)) && out.n < LEGACY_ITEMS) return false;
    const unsigned countField = 1u << 4, leftField = 1u << 5;
    if (legacyOmissions) {
      *legacyOmissions = left != 0;
      return !(seen & countField) || count == (uint32_t)out.n;
    }
    if (!(seen & countField) || !(seen & leftField) || count != (uint32_t)out.n || left) {
      if (why) *why = "incomplete plan";
      return false;
    }
    return true;
  }
};

inline std::unique_ptr<Plan> readPlan(const char *json, size_t len, std::string *why = nullptr,
                                      bool *legacyOmissions = nullptr) {
  std::unique_ptr<Plan> candidate(new (std::nothrow) Plan);
  if (why) *why = candidate ? "invalid plan" : "no memory";
  if (!json || !candidate || !PlanReader(json, len).read(*candidate, legacyOmissions, why)) return nullptr;
  if (why) why->clear();
  return candidate;
}

inline bool parse(const char *json, size_t len, Plan &out, std::string *why = nullptr) {
  auto candidate = readPlan(json, len, why);
  if (!candidate) return false;
  out = *candidate;
  return true;
}

inline bool finished(const Plan &p, const Progress &g, int i) { return g.done[i] >= p.items[i].sets; }

// The first item from `from` on (round the end) with sets still to do; -1 when every one is done.
inline int firstOpen(const Plan &p, const Progress &g, int from) {
  for (int k = 0; k < p.n; k++) {
    int i = (from + k) % p.n;
    if (!finished(p, g, i)) return i;
  }
  return -1;
}


inline void settle(const Plan &p, Progress &g) {
  if (p.n == 0) { g.cur = -1; g.chosen = 0; return; }
  if (g.cur >= p.n) g.cur = 0, g.chosen = 0;
  if (g.cur >= 0 && !g.chosen && finished(p, g, g.cur)) g.cur = (int8_t)firstOpen(p, g, g.cur);
  if (g.cur < 0 && !g.chosen) g.cur = (int8_t)firstOpen(p, g, 0);
}

// A fresh start of the same plan: nothing done, the first exercise.
inline void restart(const Plan &p, Progress &g) {
  memset(g.done, 0, sizeof g.done);
  g.day = 0;
  g.cur = p.n ? 0 : -1;
  g.chosen = 0;
  g.planId = p.id;
}

// A new day (today = yyyymmdd, 0 = the clock is not known): yesterday's sets do not count against today's plan.
inline bool newDay(const Plan &p, Progress &g, uint32_t today) {
  if (!today || !g.day || today == g.day) return false;
  restart(p, g);
  return true;
}

// A plan from service replaces the one held. The same contents (the same id): nothing changes. Otherwise sets done
// stay with the exercises of the same name (first match, letters' case ignored), and the current exercise stays
// current if it is still there; else the first one with sets to do.
inline void replace(const Plan &old, Progress &g, const Plan &neu) {
  if (neu.id == g.planId && neu.id != 0 && old.n == neu.n) return;
  Progress n;
  n.day = g.day;
  n.planId = neu.id;
  bool used[MAX_ITEMS] = {false};
  n.cur = -1;
  for (int i = 0; i < neu.n; i++)
    for (int j = 0; j < old.n; j++)
      if (!used[j] && sameName(neu.items[i].name, old.items[j].name)) {
        used[j] = true;
        n.done[i] = g.done[j];
        if (j == g.cur) { n.cur = (int8_t)i; n.chosen = g.chosen; }
        break;
      }
  g = n;
  if (g.cur < 0) g.chosen = 0;
  settle(neu, g);
}

// The "Other exercise" row: the next exercise of the plan in order (round the end), done ones included (an extra set).
inline void other(const Plan &p, Progress &g) {
  if (!p.n) return;
  g.cur = (int8_t)(g.cur < 0 ? 0 : (g.cur + 1) % p.n);
  g.chosen = 1;
}

// What the Ready screen shows and the next recording carries.
struct Next {
  bool held = false;           // a plan with something in it is held
  bool done = false;           // every set of it is done (and nothing picked by hand)
  int item = -1;
  int setNo = 0;               // the set this would be (sets done + 1; more than `sets` for an extra set)
  bool extra = false;
};
inline Next next(const Plan &p, const Progress &g) {
  Next x;
  x.held = p.n > 0;
  if (!x.held) return x;
  if (g.cur < 0 || g.cur >= p.n) { x.done = true; return x; }
  x.item = g.cur;
  x.setNo = g.done[g.cur] + 1;
  x.extra = x.setNo > p.items[g.cur].sets;
  return x;
}

// The label for a set started now (false: no plan held, or the plan is done: since 2026-12-13b no set is recorded then,
// lift.cpp liftMayStart). The limit is the item's when it gives one, else the kept setting's (`rowLimit`: the Limit
// row's until 2026-12-13b, when the row went; the setting stays).
inline bool labelFor(const Plan &p, const Progress &g, int rowLimit, lf::LiftLabel &l) {
  Next x = next(p, g);
  if (!x.held || x.done) return false;
  const Item &it = p.items[x.item];
  memset(&l, 0, sizeof l);
  memcpy(l.magic, "LLB1", 4);
  l.bytes = sizeof l;
  l.flags = 1 | (it.limit >= 0 ? 2 : 0);
  l.item = (uint8_t)(x.item + 1);
  l.setNo = (uint8_t)(x.setNo > 255 ? 255 : x.setNo);
  l.sets = it.sets;
  l.reps = it.reps;
  l.limitPct = (uint8_t)(it.limit >= 0 ? it.limit : (rowLimit < 0 ? 0 : rowLimit));
  l.weightTenths = it.weightTenths;
  l.planRead = p.read;
  l.planId = p.id;
  memcpy(l.exercise, it.name, sizeof it.name);
  return true;
}

// Did the stick count this set (reps found, not fallen, worked out)? Only then does the plan move on.
inline bool counted(const lf::LiftResult &r) { return (r.flags & 1) && r.trust != 4 && r.reps > 0; }

// After a set with this label and result: a counted set is done, and the plan moves on (the next set of the same
// exercise, or when its sets are done the next exercise with sets to do, or "plan done"). A set not counted changes
// nothing (he does it again). The label finds its exercise by its row and name in the plan held now (a plan replaced
// meanwhile: by name). False when nothing changed.
inline bool afterSet(const Plan &p, Progress &g, const lf::LiftLabel &l, const lf::LiftResult &r, uint32_t today) {
  if (!(l.flags & 1) || !p.n || !counted(r)) return false;
  char nm[NAME_BYTES];
  memcpy(nm, l.exercise, sizeof nm - 1);
  nm[sizeof nm - 1] = 0;
  int i = -1;
  if (l.item >= 1 && l.item <= p.n && sameName(p.items[l.item - 1].name, nm)) i = l.item - 1;
  for (int k = 0; i < 0 && k < p.n; k++) if (sameName(p.items[k].name, nm)) i = k;
  if (i < 0) return false;
  if (g.done[i] < 255) g.done[i]++;
  if (today) g.day = today;
  if (finished(p, g, i)) {
    g.chosen = 0;
    g.cur = (int8_t)firstOpen(p, g, (i + 1) % p.n);
  } else {
    g.cur = (int8_t)i;
    g.chosen = 0;
  }
  return true;
}

// Which kept recordings the stick may delete: those service has confirmed holding byte for byte (`sent`), except the
// newest `keep` (by number, sent or not: the stick's own screen shows the last ones). Never one not yet sent.
inline std::vector<int> toFree(const std::vector<int> &files, const std::vector<bool> &sent, int keep = 3) {
  std::vector<int> nums(files);
  std::vector<int> sorted(files);
  for (size_t a = 0; a < sorted.size(); a++)
    for (size_t b = a + 1; b < sorted.size(); b++)
      if (sorted[b] > sorted[a]) { int t = sorted[a]; sorted[a] = sorted[b]; sorted[b] = t; }
  int cutoff = (int)sorted.size() > keep ? sorted[keep - 1] : -1;   // numbers below this are not among the newest
  std::vector<int> out;
  if (cutoff < 0) return out;
  for (size_t i = 0; i < nums.size(); i++)
    if (i < sent.size() && sent[i] && nums[i] < cutoff) out.push_back(nums[i]);
  return out;
}

// ---------------------------------------------------------------- when the stick asks for the plan (2026-12-13b)


//   - while Lift shows a Ready screen, every minute for the first 20 minutes after the last button press or set, then
//     every 5 minutes as before (a stick left in Lift on a shelf does not ask every minute for ever);
//   - on any other Lift screen (count-in, recording, a result) every 5 minutes as before;
//   - at once ("urgent") when the person holds Front on a Ready screen (or presses Front where there is nothing to
//     start), and right after a set has been sent: these two ask the server to read the sheet now (fresh=1);
//   - a failed ask is tried again after a minute at the soonest (a press always asks).
const uint32_t ASK_FAST_MS = 60000UL;              // on Ready, soon after a press or a set
const uint32_t ASK_SLOW_MS = 300000UL;             // otherwise in Lift
const uint32_t ASK_FAST_FOR_MS = 20UL * 60000UL;   // how long after the last press or set the fast asks go on
const uint32_t ASK_RETRY_MS = 60000UL;             // a failed ask: not again sooner (unless urgent)
struct AskIn {
  uint32_t now = 0;              // milliseconds (millis(): differences only, so a wrap does not matter)
  bool asked = false;            // asked at least once since the start
  uint32_t lastAsk = 0;          // when it last asked
  bool lastFailed = false;       // that ask got no plan from the server (no answer, or an error)
  bool lastWasFirst = false;     // only the startup ask gets a retry outside Lift
  bool signedTime = false;       // clock known and a signed service answer has arrived
  bool urgent = false;           // a press, or a set just sent
  bool flagged = false;          // the Lift app was opened (or the stick started)
  bool newConn = false;          // a new Wi-Fi connection since the last ask
  bool inLift = false;           // the Lift app is on the screen
  bool onReady = false;          // ... on a Ready screen (not counting in, recording or on a result)
  bool active = false;           // a press or a set since the start
  uint32_t lastActive = 0;       // ... when
};
// How often the stick asks by itself now (0: not by itself: Lift is not on the screen).
inline uint32_t askEvery(const AskIn &a) {
  if (!a.inLift) return 0;
  if (a.onReady && a.active && a.now - a.lastActive < ASK_FAST_FOR_MS) return ASK_FAST_MS;
  return ASK_SLOW_MS;
}
inline bool askDue(const AskIn &a) {
  if (a.urgent) return true;
  if (!a.asked) return a.flagged || a.newConn || a.inLift;
  uint32_t since = a.now - a.lastAsk;
  if (a.lastFailed && since < ASK_RETRY_MS) return false;
  if (a.lastFailed && a.lastWasFirst && a.signedTime) return true;
  if (a.flagged || a.newConn) return true;
  uint32_t every = askEvery(a);
  return every && since >= every;
}

// (2026-12-13b, item 2) a set is recorded only with an exercise: when the plan held gives the next set (a plan with
// something in it, not done; an exercise picked by hand after "Plan done" is an extra set of that exercise)
inline bool hasExercise(const Plan &p, const Progress &g) {
  Next x = next(p, g);
  return x.held && !x.done;
}

// yyyymmdd from a calendar date (the caller has the local time)
inline uint32_t dayOf(int year, int month, int mday) { return (uint32_t)(year * 10000 + month * 100 + mday); }

}  // namespace pln
