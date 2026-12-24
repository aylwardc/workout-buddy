
#include "config.h"
#include "shared.h"
#include "ui.h"
#include "lift.h"
#include "tester_relay.h"
#include "lift_plan_store.h"
#include <Preferences.h>

uint32_t netConnId();   // net.cpp

static Preferences pp;
static pln::Store store;
static pln::Plan &plan = store.plan;
static pln::Progress &prog = store.prog;
static volatile bool askFlag = true;  // ask at the first chance after a start
static volatile bool urgentFlag = false;   // a press or a set just sent: ask now, and fresh
static uint32_t lastAsk = 0, lastOk = 0, askConn = 0, lastProf = 0;
static bool lastFailed = false, lastWasFirst = false;
static String status = "not asked yet";
// the asks a person made on the stick (planAskNow): one is answered when doneGen reaches its number
static volatile uint32_t reqGen = 0, doneGen = 0;
static volatile uint32_t lastActive = 0;
static volatile bool active = false;

static void keepProg() {
  if (!store.keepProgress(pp)) status = "progress not saved";
}

void planBegin() {
  if (!pp.begin(NVS_PLAN, false) || !store.restore(pp)) status = "plan storage error";
}

static uint32_t today() {
  if (!gTimeKnown) return 0;
  time_t t = nowT();
  struct tm lt;
  localtime_r(&t, &lt);
  return pln::dayOf(lt.tm_year + 1900, lt.tm_mon + 1, lt.tm_mday);
}
static uint32_t dayOfEpoch(uint32_t e) {
  if (!e) return 0;
  time_t t = e;
  struct tm lt;
  localtime_r(&t, &lt);
  return pln::dayOf(lt.tm_year + 1900, lt.tm_mon + 1, lt.tm_mday);
}


uint32_t planTodayId() {
  if (!plan.n || !plan.id || !plan.read) return 0;
  uint32_t day = today();
  return day && dayOfEpoch(plan.read) == day ? store.reportId() : 0;
}

// a new day: yesterday's sets do not count (main loop and web task, holding the lock)
static void dayCheck() {
  if (pln::newDay(plan, prog, today())) keepProg();
}

void planAskSoon() { askFlag = true; }

// (2026-12-13b) a press or a set: the minute asks go on for 20 minutes from here
void planActivity() {
  lastActive = millis();
  active = true;
}
// a person asks now (a press on the stick): returns the ask's number for planAskAnswer
uint32_t planAskNow() {
  Lock l;
  planActivity();
  urgentFlag = true;
  return ++reqGen;
}
// right after a set has been sent (door.cpp, tester_service.cpp): the natural moment between sets
void planAfterSent() { urgentFlag = true; }
// the person's ask number `gen` has been answered: true, with what came in the stick's words
bool planAskAnswer(uint32_t gen, String &words) {
  Lock l;
  if ((int32_t)(doneGen - gen) < 0) return false;
  words = status;
  return true;
}
// the asks waiting cannot be made now (tester_service.cpp: not paired): answered with these words
void planAskCannot(const char *why) {
  Lock l;
  if (doneGen == reqGen) return;
  status = why;
  doneGen = reqGen;
}
// when it last asked (seconds ago, -1: not yet) and what it got
int planLastAsk(String &words) {
  Lock l;
  words = status;
  return lastAsk ? (int)((millis() - lastAsk) / 1000) : -1;
}

static void answered(uint32_t gen, const String &words) {
  Lock l;
  status = words;
  if ((int32_t)(gen - doneGen) > 0) doneGen = gen;
}

// Network task. One GET at a time, outside the lock; the answer applied under it.
static bool refreshed;
bool planRefreshed() { return refreshed; }
void planNetWork(bool signedTime) {
  refreshed = false;
  if (!wifiUp() && !relayReady()) {
    if (doneGen != reqGen) answered(reqGen, "no Wi-Fi");
    return;
  }
  uint32_t c = netConnId();
  pln::AskIn a;
  a.now = millis();
  a.asked = lastAsk != 0;
  a.lastAsk = lastAsk;
  a.lastFailed = lastFailed;
  a.lastWasFirst = lastWasFirst;
  a.signedTime = signedTime;
  a.urgent = urgentFlag || doneGen != reqGen;
  a.flagged = askFlag;
  a.newConn = c != askConn;
  a.inLift = appCurrent() == liftApp();
  a.onReady = a.inLift && liftAppOnReady();
  a.active = active;
  a.lastActive = lastActive;
  if (!pln::askDue(a)) return;
  bool fresh = a.urgent;
  uint32_t gen = reqGen;
  askFlag = false;
  urgentFlag = false;
  askConn = c;
  lastWasFirst = !a.asked;
  lastAsk = millis();
  if (!lastAsk) lastAsk = 1;
  uint32_t planIdBefore;
  bool resume;
  {
    Lock l;
    planIdBefore = plan.id;
    resume = store.needsResume();
  }
  {  // release the response and candidate before fetching profiles
    String out;
    int code = gsRequest("GET", pln::requestPath(fresh, resume), "", "", nullptr, 0, out, 15000);
    if (code != 200) {
      lastFailed = true;
      answered(gen, code > 0 ? SERVER_WORD " answered " + String(code) : String("no way to " SERVER_WORD));
      if (code > 0 && (!lastProf || millis() - lastProf >= pln::ASK_SLOW_MS)) { lastProf = millis(); profNetWork(); }
      return;
    }
    std::string why;
    auto p = pln::readPlan(out.c_str(), out.length(), &why);
    if (!p) {
      lastFailed = true;
      answered(gen, String(SERVER_WORD ": ") + why.c_str());
    } else {
      Lock l;
      lastFailed = !store.install(pp, *p);
      if (lastFailed) answered(gen, "plan not saved");
      else {
        refreshed = !plan.stale;
        lastOk = millis();
        answered(gen, plan.n ? "got " + String(plan.n) + (plan.n == 1 ? " exercise" : " exercises") +
                               (plan.stale ? " (an older copy)" : "") : String("nothing planned"));
      }
    }
  }
  // (2026-12-04 phase B) the learned profiles travel with the plan's ask, whatever the plan's answer was: every profile
  // in use on service, kept on the stick (liftprof.cpp). The plan, its id and where he is in it are not touched.
  // (2026-12-13b) at most every 5 minutes, or when the plan changed: the minute asks are for the plan.
  if (!lastProf || millis() - lastProf >= pln::ASK_SLOW_MS || plan.id != planIdBefore) {
    lastProf = millis();
    if (!lastProf) lastProf = 1;
    profNetWork();
  }
}

PlanView planView() {
  dayCheck();
  PlanView v;
  pln::settle(plan, prog);
  pln::Next x = pln::next(plan, prog);
  v.held = x.held;
  v.done = x.done;
  v.extra = x.extra;
  v.n = plan.n;
  v.read = plan.read;
  uint32_t t = today();
  v.today = !t || !plan.read || dayOfEpoch(plan.read) == t;
  v.stale = plan.stale;
  for (int i = 0; i < plan.n; i++) {
    v.setsTotal += plan.items[i].sets;
    v.setsDone += prog.done[i] < plan.items[i].sets ? prog.done[i] : plan.items[i].sets;
  }
  if (x.held && !x.done) {
    const pln::Item &it = plan.items[x.item];
    v.item = x.item;
    v.name = it.name;
    v.weightTenths = it.weightTenths;
    v.setNo = x.setNo;
    v.sets = it.sets;
    v.reps = it.reps;
    v.limit = it.limit;
  }
  return v;
}

void planOther() {
  dayCheck();
  pln::other(plan, prog);
  keepProg();
}

bool planLabelNow(lf::LiftLabel &l, int rowLimit) {
  dayCheck();
  pln::settle(plan, prog);
  return pln::labelFor(plan, prog, rowLimit, l);
}

void planAfterSet(const lf::LiftLabel &l, const lf::LiftResult &r) {
  if (pln::afterSet(plan, prog, l, r, today())) keepProg();
}

void planClear() {
  status = store.clear(pp) ? "cleared" : "plan not cleared";
}

static String esc(const char *t) {
  String s = t;
  s.replace("\\", "\\\\");
  s.replace("\"", "\\\"");
  return s;
}

String planJson() {
  PlanView v = planView();
  String s = "{\"held\":" + String(v.held ? "true" : "false") + ",\"items\":[";
  for (int i = 0; i < plan.n; i++) {
    const pln::Item &it = plan.items[i];
    s += String(i ? "," : "") + "{\"exercise\":\"" + esc(it.name) + "\",\"weight\":" +
         (it.weightTenths == pln::NO_WEIGHT ? String("null") : String(it.weightTenths / 10.0, 1)) + ",\"sets\":" +
         String(it.sets) + ",\"reps\":" + String(it.reps) + ",\"limit\":" + String(it.limit) + ",\"done\":" +
         String(prog.done[i]) + "}";
  }
  char id[12];
  snprintf(id, sizeof id, "%08lx", (unsigned long)plan.id);
  s += "],\"id\":\"" + String(id) + "\",\"read\":" + String(plan.read) + ",\"today\":" + (v.today ? "true" : "false") +
       ",\"stale\":" + (plan.stale ? "true" : "false") + ",\"current\":" + String(prog.cur) + ",\"chosen\":" +
       (prog.chosen ? "true" : "false") + ",\"set\":" + String(v.setNo) + ",\"done\":" + (v.done ? "true" : "false") +
       ",\"day\":" + String(prog.day) + ",\"status\":\"" + status + "\",\"asked_s_ago\":" +
       String(lastAsk ? (millis() - lastAsk) / 1000 : -1) + "}";
  return s;
}
