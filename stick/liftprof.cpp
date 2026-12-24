
// profile per exercise from the sets whose count a person gave ("how many did you do?"); the stick keeps a copy of every
// profile that is in use there, in one small file (/liftprof.bin, lift_learn.h's container), and counts a set of that
// exercise with it, with no network at all (lift.cpp countIt). The bytes are lift_learn.h's ProfileWire.
//
// They travel with the plan's ask (plan.cpp): after GET /lift/plan the stick asks GET /lift/profiles (at home straight
// to the stick server, away through the door) and gets service's whole list; profilesMerge keeps the newer of each,
// drops any service no longer lists. The plan and its id are not touched by this.
#include "config.h"
#include "shared.h"
#include "lift.h"
#include "lift_learn.h"
#include "json_mini.h"
#include "fsx.h"   // the file area (LittleFS; in the testers' program only its own folder)

static const char *PATH = LIFTPROF_PATH;
static lm::ProfileWire held[lm::PROFILES_MAX];
static int nHeld = 0;
static SemaphoreHandle_t mx = nullptr;
static String status = "not asked yet";
static uint32_t lastOkEpoch = 0;
static int fileBad = 0;   // profiles in the file that were not sound when it was read (the rest are used)

struct ProfLock {
  ProfLock() { if (!mx) mx = xSemaphoreCreateMutex(); xSemaphoreTake(mx, portMAX_DELAY); }
  ~ProfLock() { xSemaphoreGive(mx); }
};

static void loadFile() {   // holding the lock
  nHeld = 0;
  fileBad = 0;
  File f = FSX.open(PATH, "r");
  if (!f) return;
  size_t len = f.size();
  if (len > 6 + (size_t)lm::PROFILES_MAX * sizeof(lm::ProfileWire) + 64) len = 6 + lm::PROFILES_MAX * sizeof(lm::ProfileWire);
  uint8_t *b = (uint8_t *)malloc(len ? len : 1);
  if (!b) { f.close(); return; }
  size_t got = f.read(b, len);
  f.close();
  nHeld = lm::profilesRead(b, got, held, lm::PROFILES_MAX);
  int listed = got >= 6 && !memcmp(b, "LPS1", 4) ? (b[4] | b[5] << 8) : (got ? 1 : 0);
  fileBad = listed > nHeld ? listed - nHeld : 0;
  free(b);
}
static bool writeFile(const lm::ProfileWire *p, int n) {   // holding the lock; whole or not at all
  size_t len = 6 + (size_t)n * sizeof(lm::ProfileWire);
  uint8_t *b = (uint8_t *)malloc(len);
  if (!b) return false;
  lm::profilesWrite(p, n, b);
  File f = FSX.open(LIFTPROF_TMP, "w");
  bool ok = f && f.write(b, len) == len;
  if (f) f.close();
  free(b);
  if (!ok) { FSX.remove(LIFTPROF_TMP); return false; }
  FSX.remove(PATH);
  return FSX.rename(LIFTPROF_TMP, PATH);
}

void profBegin() {
  ProfLock l;
  loadFile();
}

bool profFind(const char *exercise, lm::ProfileWire &out) {
  ProfLock l;
  const lm::ProfileWire *p = lm::profileFor(held, nHeld, exercise);
  if (!p) return false;
  out = *p;
  return true;
}

int profCount() { ProfLock l; return nHeld; }

// service's answer to GET /lift/profiles: {"profiles": ["<368 hex letters>", ...]}. False: not understood (nothing
// changed). A list that parses but holds a broken profile keeps the rest.
static bool applyAnswer(const String &text, String &why) {
  js::Value v;
  if (!js::parse(text.c_str(), text.length(), v)) { why = "not JSON"; return false; }
  const js::Value *a = v.get("profiles");
  if (!a || a->type != js::Value::ARR) { why = "no list"; return false; }
  static lm::ProfileWire got[lm::PROFILES_MAX], out[lm::PROFILES_MAX];
  int ng = 0, bad = 0;
  for (auto &e : a->arr) {
    if (e.type != js::Value::STR || e.str.size() != 2 * sizeof(lm::ProfileWire) || ng >= lm::PROFILES_MAX) { bad++; continue; }
    uint8_t *b = (uint8_t *)&got[ng];
    bool okHex = true;
    for (size_t i = 0; i < sizeof(lm::ProfileWire); i++) {
      char h[3] = {e.str[2 * i], e.str[2 * i + 1], 0};
      char *end;
      b[i] = (uint8_t)strtol(h, &end, 16);
      if (*end) okHex = false;
    }
    if (okHex && lm::profileValid(got[ng])) ng++;
    else bad++;
  }
  ProfLock l;
  int n = lm::profilesMerge(held, nHeld, got, ng, out, lm::PROFILES_MAX);
  bool same = n == nHeld && !memcmp(out, held, (size_t)n * sizeof(lm::ProfileWire));
  if (!same) {
    if (!writeFile(out, n)) { why = "could not write the file"; return false; }
    memcpy(held, out, (size_t)n * sizeof(lm::ProfileWire));
    nHeld = n;
    fileBad = 0;
  }
  why = String(n) + (n == 1 ? " profile" : " profiles") + (same ? ", none changed" : ", kept") +
        (bad ? ", " + String(bad) + " refused" : "");
  return true;
}

// Network task, right after the plan's ask (plan.cpp). One GET, outside the lock.
void profNetWork() {
  String out;
  int code = gsRequest("GET", "/lift/profiles", "", "", nullptr, 0, out, 15000);
  if (code != 200) { status = code > 0 ? SERVER_WORD " answered " + String(code) : String("no way to " SERVER_WORD); return; }
  String why;
  bool ok = applyAnswer(out, why);
  status = (ok ? "" : "not used: ") + why;
  if (ok) lastOkEpoch = gTimeKnown ? (uint32_t)nowT() : 1;
}

// TEST ONLY (POST /lift/profiles with a body): the file's bytes as given (a broken file to try, or test profiles), then
// read back as at a start. clear=1: no profiles.
bool profTestWrite(const uint8_t *b, size_t len) {
  ProfLock l;
  File f = FSX.open(PATH, "w");
  bool ok = f && f.write(b, len) == len;
  if (f) f.close();
  loadFile();
  return ok;
}
void profTestClear() {
  ProfLock l;
  FSX.remove(PATH);
  loadFile();
}

static String esc(const char *t) {
  String s = t;
  s.replace("\\", "\\\\");
  s.replace("\"", "\\\"");
  return s;
}
String profJson() {
  ProfLock l;
  String s = "{\"profiles\":[";
  for (int i = 0; i < nHeld; i++) {
    const lm::ProfileWire &p = held[i];
    char k[64];
    lm::exerciseKey(p.name, k, sizeof k);
    char name[41];
    memcpy(name, p.name, 40);
    name[40] = 0;
    s += String(i ? "," : "") + "{\"name\":\"" + esc(name) + "\",\"key\":\"" + k + "\",\"version\":" + String(p.version) +
         ",\"learned_at\":" + String(p.learnedAt) + ",\"sets\":" + String(p.nSets) + ",\"cycle_s\":" + String(p.T, 3) +
         ",\"fit_min\":" + String(p.fitMin, 4) + ",\"check\":\"" + String(p.check, HEX) + "\"}";
  }
  s += "],\"file\":\"" + String(PATH) + "\",\"broken_in_file\":" + String(fileBad) + ",\"last\":\"" + esc(status.c_str()) +
       "\",\"last_ok\":" + String(lastOkEpoch) + "}";
  return s;
}
