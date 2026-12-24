// Lift's NVS records. A replacement goes into the unused rows key first. One small

// before that commit leaves the previous plan intact. The same key is used for
// set/selection updates and changes to read/stale, without rewriting the rows.
#pragma once
#include "lift_plan.h"
#include "phone_link.h"   // pl::crc32Update

namespace pln {

#pragma pack(push, 1)
struct SavedPlan {
  uint8_t version = 1, slot = 0, n = 0, stale = 0;
  uint32_t read = 0;
  Progress progress;  // includes planId
  uint32_t check = 0;
};
#pragma pack(pop)
static_assert(sizeof(Item) == 38 && sizeof(SavedPlan) == 86, "Lift plan NVS format v1");

class Store {
  SavedPlan saved;
  OldProgress pending;  // unmatched legacy prog, kept in its original key until commit
  static bool validPosition(const OldProgress &g, int n) {
    return g.cur >= -1 && g.cur < n && g.chosen <= 1 && (!g.chosen || g.cur >= 0);
  }
  static void importProgress(const OldProgress &g, const Plan &p, Progress &next) {
    restart(p, next);
    next.day = g.day;
    memcpy(next.done, g.done, p.n < LEGACY_ITEMS ? p.n : LEGACY_ITEMS);
    next.cur = g.cur;
    next.chosen = g.chosen;
    settle(p, next);
  }
  static const char *rowsKey(int slot) { return slot == 1 ? "rowsA" : "rowsB"; }
  static uint32_t checksum(const SavedPlan &s, const Plan &p) {
    uint32_t crc = pl::crc32Update(0, (const uint8_t *)&s, offsetof(SavedPlan, check));
    return pl::crc32Update(crc, (const uint8_t *)p.items, s.n * sizeof(Item));
  }

  template <class NVS> bool commit(NVS &db, SavedPlan &s, const Plan &p) {
    s.check = checksum(s, p);
    if (!memcmp(&s, &saved, sizeof s)) return true;
    if (db.putBytes("state", &s, sizeof s) != sizeof s) return false;
    saved = s;
    return true;
  }

  template <class NVS> bool save(NVS &db, Plan &candidate, const Progress &next) {
    SavedPlan s;
    s.n = candidate.n;
    s.read = candidate.read;
    s.stale = candidate.stale;
    s.progress = next;
    size_t bytes = s.n * sizeof(Item);
    bool write = bytes && (!saved.slot || s.n != plan.n || memcmp(candidate.items, plan.items, bytes));
    s.slot = write ? (saved.slot == 1 ? 2 : 1) : (bytes ? saved.slot : 0);
    const char *key = rowsKey(s.slot);
    if (write) {
      // Read back into the scratch candidate. No second array on the task stack.
      uint32_t check = checksum(s, candidate);
      if (db.putBytes(key, candidate.items, bytes) != bytes ||
          db.getBytes(key, candidate.items, bytes) != bytes || checksum(s, candidate) != check) {
        db.remove(key);
        return false;
      }
    }
    uint8_t old = saved.slot;
    if (!commit(db, s, candidate)) {
      if (write) db.remove(key);
      return false;
    }
    // Only cleanup remains. Neither a failed erase nor an interruption here
    // can make a previous plan current again.
    if (old && old != s.slot) db.remove(rowsKey(old));
    if (!old) {
      if (db.isKey("json")) db.remove("json");
      if (db.isKey("prog")) db.remove("prog");
    }
    return true;
  }

 public:
  Plan plan;
  Progress prog;

  // Only a complete, committed nonempty plan may be acknowledged to the coach.
  uint32_t reportId() const { return saved.slot ? saved.progress.planId : 0; }
  bool needsResume() const { return pending.planId != 0; }

  // Called once at startup. Even when there is too little space to migrate,
  // keep using the original pair offline until a replacement can be committed.
  template <class NVS> bool restore(NVS &db) {
    if (db.isKey("state")) {
      SavedPlan s;
      if (db.getBytes("state", &s, sizeof s) != sizeof s || s.version != 1 ||
          s.n > MAX_ITEMS || s.slot > 2 || !!s.slot != !!s.n || s.stale > 1) return false;
      size_t bytes = s.n * sizeof(Item);
      if ((bytes && db.getBytes(rowsKey(s.slot), plan.items, bytes) != bytes) ||
          checksum(s, plan) != s.check) return false;
      saved = s;
      plan.n = s.n;
      plan.read = s.read;
      plan.stale = s.stale;
      prog = s.progress;
      plan.id = prog.planId;
      settle(plan, prog);
      return true;
    }
    if (!db.isKey("json")) return true;
    auto text = db.getString("json", "");
    bool omissions = false;
    auto old = readPlan(text.c_str(), text.length(), nullptr, &omissions);
    if (!old) return false;
    OldProgress g;
    bool have = db.getBytes("prog", &g, sizeof g) == sizeof g;
    if (have && g.planId && g.planId != old->id && validPosition(g, LEGACY_ITEMS)) {
      // A failed JSON write could leave a shorter, unrelated plan. Don't
      // expose its rows for sets or let offline updates overwrite prog.
      pending = g;
      return true;
    }
    plan = *old;
    if (have && g.planId == plan.id && validPosition(g, plan.n)) importProgress(g, plan, prog);
    else restart(plan, prog);
    // Older software sometimes saved an incomplete reply. It remains usable
    // offline in its original format, without confirming delivery of that ID.
    return omissions || save(db, *old, prog);
  }

  template <class NVS> bool keepProgress(NVS &db) {
    if (!saved.slot) {
      if (!plan.n) return true;
      OldProgress g{prog.planId, prog.day, {}, prog.cur, prog.chosen};
      memcpy(g.done, prog.done, sizeof g.done);
      return db.putBytes("prog", &g, sizeof g) == sizeof g;
    }
    SavedPlan s = saved;
    s.progress = prog;
    return commit(db, s, plan);
  }

  template <class NVS> bool install(NVS &db, Plan &candidate) {
    Progress next = prog;
    if (needsResume()) {
      // Only the signed reply can associate these counters with rows. The
      // stale JSON gives us neither their names nor their positions.
      int n = candidate.n < LEGACY_ITEMS ? candidate.n : LEGACY_ITEMS;
      uint32_t id = candidate.n <= LEGACY_ITEMS ? candidate.id : candidate.prefixId;
      if (n && id == pending.planId && pending.day && pending.day == candidate.day && validPosition(pending, n))
        importProgress(pending, candidate, next);
      else
        restart(candidate, next);
    } else replace(plan, next, candidate);
    if (!save(db, candidate, next)) return false;
    pending = OldProgress();
    plan = candidate;
    prog = next;
    return true;
  }

  template <class NVS> bool clear(NVS &db) {
    // This namespace is exclusive to the plan. Clear all keys, including any
    // leftover old-format or staged data from an interrupted replacement.
    if (!db.clear()) return false;
    saved = SavedPlan();
    pending = OldProgress();
    plan.n = plan.read = plan.id = plan.prefixId = plan.day = 0;
    plan.stale = false;
    restart(plan, prog);
    return true;
  }
};

}  // namespace pln
