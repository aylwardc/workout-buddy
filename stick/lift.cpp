// lift.cpp: the Lift recorder (trial, SPEC section 11). While recording, the motion chip (BMI270) samples
// its accelerometer and gyroscope by itself, 200 times a second, into its own FIFO memory (6 KB, about 2.3 s
// of readings); the main loop empties it about every 20 ms into a buffer in the extra memory (PSRAM). Each
// read is timed by the ESP32's clock and about once a second a time mark is kept, so the rate is measured,
// not assumed. At the stop the chip is put back exactly as it was and the file is written to the file area
// by a task of its own (flash writes never get in the way of the sampling, and the screen keeps going).
// The file layout is in lift_fifo.h.

// service's analyze.py v3.1) on the readings still in memory, then writes the file with that result after the marks.
#include "fsx.h"   // the file area (LittleFS; in the testers' program only its own folder)
#include <Preferences.h>
#include <esp_timer.h>
#include <algorithm>
#include <vector>
#include "ui.h"
#include "guard.h"
#include "bt.h"
#include "lift.h"
#include "lift_fifo.h"
#include "lift_cal.h"
#include "lift_maths.h"
#include "lift_learn.h"
#include "lift_plan.h"
#include "lift_count.h"

int gLiftTestBeepVolume = -1;
bool gLiftTestPlanLabel = false;   // test only (POST /lift/test plan=1): the next test recording takes the plan's label
String gLiftTestLabelName;         // test only (phase B, POST /lift/test label=NAME): a made-up label for the next test recording
int gLiftTestLabelReps = 0;        //   and its planned reps
bool gLiftTestOwn = false;         // test only (own=1): the Lift app shows the test recording's result as its own (the question)
uint32_t gLiftTestBeepSetMs = 0;   // when the test volume was set: it holds for 5 minutes only (app_lift.cpp)

static const uint8_t BMI = 0x68;
static const uint32_t I2C_HZ = 400000;            // the motion chip is fine at 400 kHz (the power chip is not)
static const uint16_t RATE_HZ = 200;
static const uint8_t ACC_CONF_REC = 0xA9;         // 200 Hz, normal filter, performance mode
static const uint8_t ACC_RANGE_REC = 0x03;        // +-16 g since 2026-12-02 (was +-8 g). The reason given then (readings at the top of the
                                                 // range) was a misreading by the planning session: the largest real reading was 4.4 g.
                                                 // Kept: it costs nothing that matters and leaves room for harder crashes.
static const uint8_t GYR_CONF_REC = 0xA9;         // 200 Hz, normal filter, performance mode
static const uint8_t GYR_RANGE_REC = 0x00;        // +-2000 deg/s
static const uint32_t READ_EVERY_MS = 20;
static const int FIFO_MAX = 6144;
static const int MAX_MARKS = 400;
static const uint32_t BYTES_PER_S = RATE_HZ * lf::SAMPLE_BYTES + lf::MARK_BYTES;
static const size_t FILE_SLACK = 8192;            // the file area's own overhead for one file (2 blocks)

// The chip's registers the recording changes, saved at the start and written back at the stop:
// ACC_CONF, ACC_RANGE, GYR_CONF, GYR_RANGE, FIFO_DOWNS, FIFO_WTM_0/1, FIFO_CONFIG_0/1, PWR_CTRL, PWR_CONF.
static const uint8_t REGS[] = {0x40, 0x41, 0x42, 0x43, 0x45, 0x46, 0x47, 0x48, 0x49, 0x7D, 0x7C};
static const int NREGS = sizeof REGS;
static uint8_t regsBefore[NREGS], regsAfter[NREGS];
static bool regsSame = true, regsKnown = false;
static uint8_t chipErr = 0;   // the chip's error register (0x02) after the recording set-up: 0 = fine

static volatile LiftPhase phase = L_IDLE;
static bool testRun = false;
static uint32_t testSeconds = 0;
static int testReps = 0;
static uint32_t maxSeconds = 0, targetSamples = 0;
static bool roomLimited = false;

static lf::Sample *buf = nullptr;     // PSRAM: the readings, then the FIFO read buffer behind them
static uint8_t *fifo = nullptr;
static uint32_t cap = 0, count = 0;
static uint32_t mCount[MAX_MARKS], mUs[MAX_MARKS], mSt[MAX_MARKS];
static int nMarks = 0;
static int64_t t0Us = 0, lastReadUs = 0, lastMarkUs = -10000000, lastDataUs = 0;
static uint32_t worstGapUs = 0, startMs = 0, lastReadMs = 0;
static lf::FifoStats fst;
static lf::Sample lastS;
static bool haveFull = false;
static uint32_t overStore = 0;

static lf::LiftHeader hdr;
static int curNumber = 0, lastNumber = 0;
static float lastSeconds = 0, lastHz = 0;
static uint32_t lastLost = 0, lastSamples = 0, lastWorstUs = 0, lastResidUs = 0, lastPatched = 0;
static float lastSensorHz = 0;
static LiftStop lastStop = LS_FRONT;
static String lastError;
static int nextNumber = 1;
static Preferences lp;
static SemaphoreHandle_t fileMx;
static int pendingReps = -1;          // reps given while the file was still being written
static lf::LiftAnswer lastAns;        // (phase B) the last answer given on the stick, and for which recording
static int lastAnsFor = 0;
static lf::LiftAnswer pendingAns;     // an answer given while the file was still being written
static bool pendingAnsValid = false;
static uint32_t sentAt = 0;           // the sent marks' summary (below) is worked out again when this is 0

// its limit used for the count, written after the result block (file version 4), and once the result is known the
// plan moves on (liftLoop, main loop).
static lf::LiftLabel curLabel, lastLabel;
static bool curLabelValid = false, lastLabelValid = false;
static int lastLabelFor = 0;
static volatile bool labelToApply = false;


static bool bmiW(uint8_t reg, uint8_t v) { bool ok = M5.In_I2C.writeRegister8(BMI, reg, v, I2C_HZ); delayMicroseconds(500); return ok; }
static uint8_t bmiR(uint8_t reg) { return M5.In_I2C.readRegister8(BMI, reg, I2C_HZ); }

static String pathOf(int n) {
  char b[24];
  snprintf(b, sizeof b, LIFT_DIR "/%03d.bin", n);
  return b;
}

void liftBegin() {
  fileMx = xSemaphoreCreateMutex();
  FSX.mkdir(LIFT_DIR);
  lp.begin(NVS_LIFT, false);
  nextNumber = lp.getUInt("next", 1);
  File d = FSX.open(LIFT_DIR);
  if (d) {
    for (File f = d.openNextFile(); f; f = d.openNextFile()) {
      int n = atoi(f.name());
      if (n >= nextNumber) nextNumber = n + 1;
    }
  }
  planBegin();
  profBegin();   // the learned profiles kept here (2026-12-04 phase B)
}

LiftPhase liftPhase() { return phase; }
bool liftBusy() { return phase != L_IDLE; }   // calibrating and counting too: the chip, or the readings, are ours
static bool writing() { return phase == L_SAVING || phase == L_COUNTING; }   // the file of curNumber is not there yet
bool liftTestRun() { return testRun; }
uint32_t liftElapsedMs() { return phase == L_RECORDING ? millis() - startMs : 0; }
uint32_t liftMaxSeconds() { return maxSeconds; }
int liftLastNumber() { return lastNumber; }
float liftLastSeconds() { return lastSeconds; }
LiftStop liftLastStop() { return lastStop; }

// The count of files and the room are asked at every frame by the Lift screen. Both read the file area (a directory
// scan, and LittleFS's used bytes, which walks the whole file system), and a flash read stalls the other core too: on
// 2026-12-03 that stretched the door's secure hello (about 4.4 s on core 0) past the 5 s watchdog with Lift open, and
// the stick restarted. So both are kept and worked out again only after a change here or after a few seconds.
static volatile uint32_t filesGen = 1;
static void filesChanged() { filesGen++; }
uint32_t liftRoomSeconds() {
  static uint32_t at = 0, gen = 0, val = 0;
  if (at && gen == filesGen && millis() - at < 3000) return val;
  gen = filesGen;
  at = millis();
  if (!at) at = 1;
  size_t fr = storageFree();
  if (fr <= LIFT_KEEP_FREE + FILE_SLACK + sizeof(lf::LiftHeader)) val = 0;
  else val = (fr - LIFT_KEEP_FREE - FILE_SLACK - sizeof(lf::LiftHeader)) / BYTES_PER_S;
  return val;
}

int liftFileCount() {
  static uint32_t at = 0, gen = 0;
  static int val = 0;
  if (at && gen == filesGen && millis() - at < 10000) return val;
  gen = filesGen;
  at = millis();
  if (!at) at = 1;
  int n = 0;
  File d = FSX.open(LIFT_DIR);
  if (d)
    for (File f = d.openNextFile(); f; f = d.openNextFile()) n++;
  val = n;
  return n;
}

// ------------------------------------------------------------------ the chip
static void readRegs(uint8_t *out) { for (int i = 0; i < NREGS; i++) out[i] = bmiR(REGS[i]); }

static bool chipForRecording() {
  readRegs(regsBefore);
  regsKnown = true;
  bool ok = bmiW(0x7C, 0x00);            // power saving off (the FIFO and full rate need it)
  ok = bmiW(0x7D, 0x0E) && ok;           // accelerometer, gyroscope and temperature on
  delay(2);
  ok = bmiW(0x41, ACC_RANGE_REC) && ok;
  ok = bmiW(0x43, GYR_RANGE_REC) && ok;
  ok = bmiW(0x40, ACC_CONF_REC) && ok;
  ok = bmiW(0x42, GYR_CONF_REC) && ok;
  ok = bmiW(0x45, 0x88) && ok;           // FIFO gets the filtered readings, not thinned out
  ok = bmiW(0x48, 0x00) && ok;           // FIFO: keeps the newest when full (an overflow is reported), no time frames
  ok = bmiW(0x49, 0xD0) && ok;           // FIFO: gyroscope + accelerometer, with headers
  delay(50);                             // the gyroscope's start-up (about 45 ms when it was off)
  chipErr = bmiR(0x02);
  ok = bmiW(0x7E, 0xB0) && ok;           // empty the FIFO
  // read back what matters: a setting not taken would make a wrong file
  ok = ok && bmiR(0x40) == ACC_CONF_REC && bmiR(0x42) == GYR_CONF_REC && bmiR(0x41) == ACC_RANGE_REC &&
       bmiR(0x43) == GYR_RANGE_REC && bmiR(0x49) == 0xD0;
  return ok;
}

static void chipBack() {
  bmiW(0x7C, 0x00);
  bmiW(0x49, 0x00);                      // FIFO off first, emptied, then each setting as it was
  bmiW(0x7E, 0xB0);
  for (int i = 0; i < NREGS - 1; i++) bmiW(REGS[i], regsBefore[i]);   // PWR_CONF last
  delay(2);
  bmiW(0x7C, regsBefore[NREGS - 1]);
  delay(1);
  readRegs(regsAfter);
  regsSame = memcmp(regsBefore, regsAfter, NREGS) == 0;
}

static int16_t readTempC100() {
  uint8_t t[2];
  if (!M5.In_I2C.readRegister(BMI, 0x22, t, 2, I2C_HZ)) return INT16_MIN;
  int16_t raw = (int16_t)(t[0] | t[1] << 8);
  if (raw == INT16_MIN) return INT16_MIN;
  return (int16_t)lroundf((23.0f + raw / 512.0f) * 100);
}

// ------------------------------------------------------------------ start, read, stop
bool liftMayStart(bool test, String &why) {
  if (phase == L_CALIBRATING) { why = "Busy|calibrating"; return false; }
  if (phase == L_COUNTING) { why = "Busy|still counting"; return false; }
  if (phase != L_IDLE) { why = "Busy|still saving"; return false; }
  if (guardPhase() != G_OFF) { why = "Door alarm on|turn it off first"; return false; }
  // 2026-12-04: a TEST recording asked by Phone link's page ("record 20") is made with Phone link on (the stick lying
  // still); with the keyboard on, or for any real set, Bluetooth still refuses
  if (btrOn() && !(test && plOn())) { why = "Bluetooth on|leave it first"; return false; }
  if (!M5.Imu.isEnabled()) { why = "No motion chip|found"; return false; }
  if (liftRoomSeconds() < 10) { why = "No room|get them off first"; return false; }
  
  lf::LiftLabel l;
  if (!test && !planLabelNow(l, liftLimitPct())) { why = "No exercise|no plan set to do"; return false; }
  return true;
}

bool liftStart(bool test, uint32_t seconds, int reps, String &why) {
  if (!liftMayStart(test, why)) return false;
  uint32_t room = liftRoomSeconds();
  uint32_t want = seconds ? seconds : LIFT_MAX_SECONDS;
  if (want > LIFT_MAX_SECONDS) want = LIFT_MAX_SECONDS;
  roomLimited = room < want;
  maxSeconds = roomLimited ? room : want;
  targetSamples = maxSeconds * RATE_HZ;
  cap = targetSamples + targetSamples / 32 + 2 * RATE_HZ;   // room for a chip running up to 3 % fast
  buf = (lf::Sample *)heap_caps_malloc(cap * sizeof(lf::Sample) + FIFO_MAX + 16, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!buf) { why = "No memory|for it"; return false; }
  fifo = (uint8_t *)(buf + cap);
  memset(&hdr, 0, sizeof hdr);
  hdr.tempC100 = readTempC100();
  if (!chipForRecording()) {
    chipBack();
    free(buf);
    buf = nullptr;
    why = "Motion chip|did not answer";
    return false;
  }
  testRun = test;
  testSeconds = seconds;
  testReps = reps;
  count = 0;
  nMarks = 0;
  fst = lf::FifoStats();
  memset(&lastS, 0, sizeof lastS);
  haveFull = false;
  overStore = 0;
  worstGapUs = 0;
  pendingReps = -1;
  pendingAnsValid = false;
  t0Us = esp_timer_get_time();
  lastReadUs = t0Us;
  lastDataUs = t0Us;
  lastMarkUs = t0Us - 10000000;
  startMs = millis();
  lastReadMs = startMs;
  hdr.startEpoch = gTimeKnown ? (uint32_t)nowT() : 0;
  hdr.battStart = gPower.percent;
  curNumber = 0;
  lastError = "";
  curLabelValid = false;
  if (!test || gLiftTestPlanLabel) curLabelValid = planLabelNow(curLabel, liftLimitPct());
  gLiftTestPlanLabel = false;
  if (test && gLiftTestLabelName.length()) {   // TEST ONLY (phase B): a made-up label, not from the plan (the plan is untouched)
    memset(&curLabel, 0, sizeof curLabel);
    memcpy(curLabel.magic, "LLB1", 4);
    curLabel.bytes = sizeof curLabel;
    curLabel.flags = 0;
    curLabel.setNo = curLabel.sets = 1;
    curLabel.reps = (uint8_t)gLiftTestLabelReps;
    curLabel.limitPct = (uint8_t)liftLimitPct();
    curLabel.weightTenths = 0xFFFF;
    strncpy(curLabel.exercise, gLiftTestLabelName.c_str(), sizeof curLabel.exercise - 1);
    curLabelValid = true;
  }
  gLiftTestLabelName = "";
  phase = L_RECORDING;
  return true;
}

static void readFifo() {
  int64_t now = esp_timer_get_time();
  uint8_t st[3] = {0, 0, 0}, ln[2] = {0, 0};
  M5.In_I2C.readRegister(BMI, 0x18, st, 3, I2C_HZ);   // the chip's own clock
  if (!M5.In_I2C.readRegister(BMI, 0x24, ln, 2, I2C_HZ)) return;
  int len = ln[0] | (ln[1] & 0x3F) << 8;
  uint32_t gap = (uint32_t)(now - lastReadUs);
  if (gap > worstGapUs) worstGapUs = gap;
  lastReadUs = now;
  if (len > 0) {
    if (len > FIFO_MAX) len = FIFO_MAX;
    if (M5.In_I2C.readRegister(BMI, 0x26, fifo, len, I2C_HZ)) {
      lf::parseFifo(fifo, len, fst, lastS, haveFull, [](const lf::Sample &s) {
        if (count < cap) buf[count++] = s;
        else overStore++;
      });
      lastDataUs = now;
    }
  }
  if (now - lastMarkUs >= 1000000 && nMarks < MAX_MARKS && count > 0) {
    mCount[nMarks] = count;
    mUs[nMarks] = (uint32_t)(now - t0Us);
    mSt[nMarks] = st[0] | st[1] << 8 | st[2] << 16;
    nMarks++;
    lastMarkUs = now;
  }
}

static void calLoop();
static const lc::CalRec &calKeptFresh();
static bool lastResValidNow();
void liftLoop() {
  if (labelToApply && lastResValidNow()) {   // a labelled set's result is known: the plan moves on if it was counted
    labelToApply = false;
    lf::LiftResult r;
    if (liftLastResult(r, nullptr)) planAfterSet(lastLabel, r);
  }
  if (phase == L_CALIBRATING) { calLoop(); return; }
  if (phase != L_RECORDING) return;
  uint32_t ms = millis();
  if (ms - lastReadMs < READ_EVERY_MS) return;
  lastReadMs = ms;
  readFifo();
  int64_t now = esp_timer_get_time();
  uint32_t el = ms - startMs;   // by the ESP32's clock (the chip's own runs about 1 % off: measured 2026-12-02)
  if (testRun && testSeconds && el >= testSeconds * 1000) liftStop(LS_TEST);
  else if (el >= maxSeconds * 1000) liftStop(roomLimited ? LS_ROOM : LS_TIME);
  else if (count + 50 >= cap) liftStop(LS_ROOM);   // the buffer is full (a chip much faster than 200 a second)
  else if (now - lastDataUs > 1500000) liftStop(LS_ERROR);   // the chip stopped giving readings
}

// ------------------------------------------------------------------ the stick's own count (lift_maths.h)
// The maths runs in a task of its own (the saving task below, or the web task for /lift/analyze), never in the main
// loop: a 3-minute set takes seconds on this chip and the buttons and the screen must keep going. Every few thousand
// steps it calls lmTick(), which lets the other tasks on its core run (the watchdog checks that they do) and notes the
// least free memory. One run at a time (lmMx).
static SemaphoreHandle_t lmMx = nullptr;
static uint32_t lmYieldMs = 0;
static size_t lmMinInt = 0, lmMinPs = 0;
static void lmTick() {
  size_t a = heap_caps_get_free_size(MALLOC_CAP_INTERNAL), b = heap_caps_get_free_size(MALLOC_CAP_SPIRAM);
  if (a < lmMinInt) lmMinInt = a;
  if (b < lmMinPs) lmMinPs = b;
  if (millis() - lmYieldMs >= 20) { vTaskDelay(1); lmYieldMs = millis(); }
}
static int limitPct = -1;
int liftLimitPct() {
  if (limitPct < 0) limitPct = lp.getUChar("limit", 20);
  return limitPct;
}
void liftSetLimitPct(int pct) {
  limitPct = pct < 0 ? 0 : pct > 90 ? 90 : pct;
  lp.putUChar("limit", (uint8_t)limitPct);
}

// The maths on n readings (12 bytes each, as in the file) with the header's facts; the result block, how long it took.
// Memory: about 70 bytes a reading at most (measured on service: 2.4 MB for 3 minutes); refused (not worked out)
// when the extra memory has less than 80 bytes a reading and 128 KB to spare.
// exercise (2026-12-04 phase B): the set's exercise name (its plan label; empty: none). With a name, the exercise's
// learned profile kept on the stick (liftprof.cpp) counts it (lift_learn.h), or the general maths says "not learned yet".
static void countIt(const uint8_t *samples, const lf::LiftHeader &h, lf::LiftResult &b, lm::Result *full = nullptr,
                    int limit = -1, const char *exercise = nullptr) {
  memset(&b, 0, sizeof b);
  memcpy(b.magic, "LRS1", 4);
  b.bytes = sizeof b;
  b.mathsVersion = lm::MATHS_VERSION;
  b.trust = lm::T_NONE;
  b.limitPct = limit >= 0 ? limit : liftLimitPct();   // a planned set's own limit, else the Limit row
  lm::Input in;
  in.samples = samples;
  in.n = h.samples;
  in.rate = h.measuredHz > 0 ? (double)h.measuredHz : (double)h.nominalHz;
  in.accToMs2 = h.accToMs2;
  in.gyrToRads = h.gyrToRads;
  in.accRangeG = h.accRangeG;
  in.gyrRangeDps = h.gyrRangeDps;
  in.entered = h.reps;
  lc::CalRec cr;
  memcpy(&cr, h.cal, sizeof cr);
  if (lc::recValid(cr)) {
    in.haveCal = true;
    for (int k = 0; k < 3; k++) {
      in.calOffMs2[k] = cr.offCmg[k] / 100.0 / 1000.0 * lc::G;
      in.calScale[k] = lc::recScale(cr, k);
      in.calGyrRads[k] = lc::recGyrDps(cr, k) * M_PI / 180.0;
    }
  }
  if (heap_caps_get_free_size(MALLOC_CAP_SPIRAM) < (size_t)h.samples * 80 + 128 * 1024) return;   // not worked out
  lm::Result r;
  uint32_t t0 = millis();
  lm::tickHook() = lmTick;
  lmYieldMs = millis();
  bool ok = false;
  try {
    if (exercise && *exercise) {
      lm::ProfileWire pw;
      bool have = profFind(exercise, pw);
      ok = lm::analyzeNamed(in, lm::Rules(), r, have ? &pw : nullptr);
    } else ok = lm::analyze(in, lm::Rules(), r);
  } catch (...) {
    ok = false;
  }
  lm::tickHook() = nullptr;
  b.mathsMs = millis() - t0;
  if (!ok || !r.ran) return;
  b.trust = r.trust;
  b.reps = r.full > 255 ? 255 : r.full;
  b.partials = r.partials > 255 ? 255 : r.partials;
  b.limitRep = (uint8_t)lm::limitRep(r, b.limitPct);
  auto mms = [](float v) { return (uint16_t)(v <= 0 ? 0 : v * 1000 > 65535 ? 65535 : lroundf(v * 1000)); };
  b.bestMms = mms(r.best);
  b.lastMms = mms(r.last);
  b.meanMms = mms(r.meanSpeed);
  b.slowedPm = (uint16_t)lroundf(r.loss * 1000);
  b.flags = 1 | (r.fell ? 2 : 0) | (r.turns ? 4 : 0) | (r.calUsed ? 8 : 0);
  b.countedBy = r.countedBy;
  b.confidence = r.confidence;
  b.profileSets = r.profileSets;
  b.generalReps = (uint8_t)std::min(255, (exercise && *exercise) ? r.generalReps : r.full);
  if (r.runs.size() >= 2 && r.runs.size() <= 3)
    for (size_t q = 0; q < r.runs.size(); q++) b.runs[q] = (uint8_t)std::min(255, r.runs[q]);
  if (full) *full = r;
}

static String labelName(const lf::LiftLabel &l) {
  char nm[41];
  memcpy(nm, l.exercise, 40);
  nm[40] = 0;
  return String(nm);
}

static lf::LiftResult lastRes;
static volatile bool lastResValid = false;
static int lastResFor = 0;
static bool lastResValidNow() { return lastResValid; }

bool liftPlanPending() { return labelToApply; }

bool liftLastLabel(lf::LiftLabel &l, int *number) {
  if (!lastLabelValid) return false;
  l = lastLabel;
  if (number) *number = lastLabelFor;
  return true;
}

bool liftLastResult(lf::LiftResult &r, int *number) {
  if (!lastResValid) return false;
  r = lastRes;
  if (number) *number = lastResFor;
  return true;
}

String liftResultJson(const lf::LiftResult &r) {
  if (!(r.flags & 1)) return "{\"worked_out\":false,\"ms\":" + String(r.mathsMs) + "}";
  String s = "{\"worked_out\":true,\"reps\":" + String(r.reps) + ",\"partials\":" + String(r.partials) + ",\"trust\":\"" +
             lm::trustWords(r.trust) + "\",\"best\":" + String(r.bestMms / 1000.0, 3) + ",\"last\":" +
             String(r.lastMms / 1000.0, 3) + ",\"mean\":" + String(r.meanMms / 1000.0, 3) + ",\"slowed\":" +
             String(r.slowedPm / 10.0, 1) + ",\"limit\":" + String(r.limitPct) + ",\"limit_rep\":" + String(r.limitRep) +
             ",\"fell\":" + (r.flags & 2 ? "true" : "false") + ",\"turned\":" + (r.flags & 4 ? "true" : "false") +
             ",\"cal\":" + (r.flags & 8 ? "true" : "false") + ",\"maths\":" + String(r.mathsVersion) + ",\"ms\":" +
             String(r.mathsMs) + ",\"counted_by\":" + String(r.countedBy) + ",\"confidence\":\"" + lm::confWords(r.confidence) +
             "\",\"profile_sets\":" + String(r.profileSets) + ",\"general_reps\":" + String(r.generalReps) + "}";
  return s;
}

String liftAnalyzeJson(const uint8_t *file, size_t len, const char *exercise) {
  if (!lmMx) lmMx = xSemaphoreCreateMutex();
  if (xSemaphoreTake(lmMx, 0) != pdTRUE) return "";
  lf::LiftHeader h;
  String out;
  if (len < sizeof h || memcmp(file, "LFT1", 4)) out = "{\"error\":\"not a Lift recording\"}";
  else {
    memcpy(&h, file, sizeof h);
    if ((size_t)h.headerBytes + (size_t)h.samples * 12 > len || h.headerBytes < sizeof h) out = "{\"error\":\"cut short\"}";
    else {
      size_t ps0 = heap_caps_get_free_size(MALLOC_CAP_SPIRAM), in0 = heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
      lmMinInt = in0;
      lmMinPs = ps0;
      lm::memCount() = lm::MemCount();
      lf::LiftResult b;
      lm::Result r;
      countIt(file + h.headerBytes, h, b, &r, -1, exercise);
      out = "{\"ok\":true,\"samples\":" + String(h.samples) + ",\"rate\":" + String(h.measuredHz, 3) + ",\"result\":" +
            liftResultJson(b) + ",\"lifts\":[";
      for (size_t i = 0; i < r.lifts.size(); i++) {
        const lm::Lift &L = r.lifts[i];
        out += String(i ? "," : "") + "{\"mean\":" + String(L.mean, 4) + ",\"peak\":" + String(L.peak, 4) + ",\"net\":" +
               String(L.net, 4) + ",\"secs\":" + String(L.secs, 3) + ",\"start\":" + String(L.start) + ",\"end\":" +
               String(L.end) + ",\"partial\":" + (L.partial ? "true" : "false") + ",\"sure\":" + (L.speedSure ? "true" : "false") + "}";
      }
      out += "],\"best_no\":" + String(r.bestNo) + ",\"last_no\":" + String(r.lastNo) + ",\"loss\":" + String(r.loss, 5) +
             ",\"window\":" + String(r.window, 3) + ",\"g0\":" + String(r.g0, 4) + ",\"ms\":" + String(b.mathsMs) +
             ",\"maths_bytes\":" + String((unsigned long)lm::memCount().peak) + ",\"free_psram_before\":" +
             String((unsigned long)ps0) + ",\"min_free_psram\":" + String((unsigned long)lmMinPs) +
             ",\"free_internal_before\":" + String((unsigned long)in0) + ",\"min_free_internal\":" +
             String((unsigned long)lmMinInt) + "}";
    }
  }
  xSemaphoreGive(lmMx);
  return out;
}

static void saveTask(void *) {
  {   // 1. the count, on the readings still in memory
    if (!lmMx) lmMx = xSemaphoreCreateMutex();
    xSemaphoreTake(lmMx, portMAX_DELAY);
    lmMinInt = heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
    lmMinPs = heap_caps_get_free_size(MALLOC_CAP_SPIRAM);
    countIt((const uint8_t *)buf, hdr, lastRes, nullptr, curLabelValid ? curLabel.limitPct : -1,
            curLabelValid ? labelName(curLabel).c_str() : nullptr);
    xSemaphoreGive(lmMx);
    // (2026-12-08) under the file lock: a number changed on the stick before the maths had finished (a planned set's
    // result screen comes at once) gets the stick's own count as "shown" now (lift_count.h fillShown)
    xSemaphoreTake(fileMx, portMAX_DELAY);
    lastResFor = curNumber;
    lastResValid = true;
    if (pendingAnsValid) lcn::fillShown(pendingAns, lastRes);
    if (lastAnsFor == curNumber) lcn::fillShown(lastAns, lastRes);
    xSemaphoreGive(fileMx);
    phase = L_SAVING;
  }
  String path = pathOf(curNumber);
  bool ok = false;
  File f = FSX.open(path, "w");
  if (f) {
    ok = f.write((const uint8_t *)&hdr, sizeof hdr) == sizeof hdr;
    const uint8_t *p = (const uint8_t *)buf;
    size_t left = (size_t)hdr.samples * lf::SAMPLE_BYTES;
    while (ok && left) {
      size_t k = left > 4800 ? 4800 : left;
      ok = f.write(p, k) == k;
      p += k;
      left -= k;
    }
    for (int i = 0; ok && i < nMarks; i++) {
      uint32_t m[3] = {mCount[i], mUs[i], mSt[i]};
      ok = f.write((const uint8_t *)m, 12) == 12;
    }
    if (ok) ok = f.write((const uint8_t *)&lastRes, sizeof lastRes) == sizeof lastRes;   // version 3: the stick's result
    if (ok && curLabelValid) ok = f.write((const uint8_t *)&curLabel, sizeof curLabel) == sizeof curLabel;   // version 4
    if (ok && curLabelValid) {   // version 5: the answer block, "no answer" until one is given (liftSetAnswer)
      lf::LiftAnswer a = lf::noAnswer();
      xSemaphoreTake(fileMx, portMAX_DELAY);
      if (pendingAnsValid) a = pendingAns;
      pendingAnsValid = false;
      xSemaphoreGive(fileMx);
      ok = f.write((const uint8_t *)&a, sizeof a) == sizeof a;
    }
    f.close();
  }
  xSemaphoreTake(fileMx, portMAX_DELAY);
  if (!ok) { FSX.remove(path); lastError = "could not write " + path; lastNumber = 0; }
  else if (pendingReps >= 0) {
    File g = FSX.open(path, "r+");
    uint16_t r = pendingReps;
    if (g) { g.seek(lf::REPS_OFFSET); g.write((const uint8_t *)&r, 2); g.close(); }
  }
  pendingReps = -1;
  if (ok && pendingAnsValid && curLabelValid) {   // an answer given after its block was written, before the file was done
    File g = FSX.open(path, "r+");
    if (g) { g.seek(lf::answerOffset(hdr)); g.write((const uint8_t *)&pendingAns, sizeof pendingAns); g.close(); }
  }
  pendingAnsValid = false;
  free(buf);
  buf = nullptr;
  fifo = nullptr;
  phase = L_IDLE;
  sentAt = 0;
  filesChanged();
  xSemaphoreGive(fileMx);
  vTaskDelete(nullptr);
}

void liftStop(LiftStop reason) {
  if (phase != L_RECORDING) return;
  readFifo();   // what is still in the chip
  chipBack();
  lf::Fit fit = lf::fitRate(mCount, mUs, nMarks);
  float sensorHz = 0;
  if (nMarks >= 2 && mUs[nMarks - 1] - mUs[0] >= 1000000) {
    uint64_t ticks = 0;
    for (int i = 1; i < nMarks; i++) ticks += lf::sensorTicksBetween(mSt[i - 1], mSt[i]);
    if (ticks) sensorHz = (mCount[nMarks - 1] - mCount[0]) / (ticks * 39.0625e-6);
  }
  memcpy(hdr.magic, "LFT1", 4);
  hdr.version = lf::VERSION;
  hdr.headerBytes = sizeof hdr;
  strncpy(hdr.build, BUILD, sizeof hdr.build - 1);
  hdr.samples = count;
  hdr.lost = fst.lost + overStore;
  hdr.patched = fst.patched;
  hdr.nominalHz = RATE_HZ;
  hdr.reps = testRun ? testReps : 0;
  hdr.measuredHz = fit.hz;
  hdr.sensorHz = sensorHz;
  hdr.seconds = count / (fit.hz > 0 ? fit.hz : RATE_HZ);
  hdr.accRangeG = 16;
  hdr.gyrRangeDps = 2000;
  hdr.accToMs2 = lf::accToMs2(16);
  hdr.gyrToRads = lf::gyrToRads(2000);
  hdr.battStop = gPower.percent;
  hdr.marks = nMarks;
  hdr.worstGapUs = worstGapUs;
  hdr.fitResidUs = (uint32_t)fit.residUs;
  hdr.stopReason = reason;
  hdr.flags = testRun ? 1 : 0;
  hdr.accConf = ACC_CONF_REC;
  hdr.gyrConf = GYR_CONF_REC;
  {   // version 2: the kept calibration, if any (the readings stay raw)
    const lc::CalRec &cr = calKeptFresh();   // straight from the store
    if (lc::recValid(cr)) memcpy(hdr.cal, &cr, sizeof cr);
  }
  lastStop = reason;
  lastSeconds = hdr.seconds;
  lastHz = fit.hz;
  lastLost = hdr.lost;
  lastSamples = count;
  lastWorstUs = worstGapUs;
  lastResidUs = hdr.fitResidUs;
  lastSensorHz = sensorHz;
  lastPatched = hdr.patched;
  if (count == 0) {   // nothing came: no file
    free(buf);
    buf = nullptr;
    lastNumber = 0;
    lastError = "no readings came from the chip";
    phase = L_IDLE;
    return;
  }
  curNumber = nextNumber++;
  lp.putUInt("next", nextNumber);
  lastNumber = curNumber;
  lastResValid = false;
  lastLabel = curLabel;
  lastLabelValid = curLabelValid;
  lastLabelFor = curNumber;
  labelToApply = curLabelValid;
  phase = L_COUNTING;
  if (xTaskCreatePinnedToCore(saveTask, "liftsave", 8192, nullptr, 1, nullptr, 0) != pdPASS) {
    free(buf);
    buf = nullptr;
    lastError = "could not start saving";
    lastNumber = 0;
    labelToApply = false;   // (2026-12-13b) no result will come: nothing waits on it
    phase = L_IDLE;
  }
}

bool liftSetReps(int n, int reps) {
  if (n <= 0 || reps < 0 || reps > 999) return false;
  bool ok = false;
  xSemaphoreTake(fileMx, portMAX_DELAY);
  if (writing() && n == curNumber) { pendingReps = reps; ok = true; }
  else {
    File g = FSX.open(pathOf(n), "r+");
    if (g) {
      uint16_t r = reps;
      ok = g.seek(lf::REPS_OFFSET) && g.write((const uint8_t *)&r, 2) == 2;
      g.close();
    }
  }
  xSemaphoreGive(fileMx);
  return ok;
}

// ------------------------------------------------------------------ the answer to "how many did you do?" (phase B)
// Patched into the recording's answer block (file version 5, after its label). A recording service already has is
// marked not sent, so it goes again with the answer (service replaces its copy when only the answer differs).

static void sentDrop(int n);
bool liftSetAnswer(int n, int reps, uint8_t how, uint8_t asked, uint8_t shown) {
  if (n <= 0 || reps < 0 || reps > 99) return false;
  bool ok = false;
  xSemaphoreTake(fileMx, portMAX_DELAY);
  if (writing() && n == curNumber) {   // still being written: put in when it is (saveTask)
    lf::LiftAnswer a = lf::noAnswer();
    a.reps = (uint8_t)reps; a.how = how; a.source = 1; a.asked = asked; a.shown = shown;
    a.answeredAt = gTimeKnown ? (uint32_t)nowT() : 0;
    if (lastResValid && lastResFor == n) lcn::fillShown(a, lastRes);   // the maths has finished: its count now
    pendingAns = a;
    pendingAnsValid = true;
    lastAns = a;
    lastAnsFor = n;
    ok = true;
  } else {
    File g = FSX.open(pathOf(n), "r+");
    if (g) {
      lf::LiftHeader h;
      if (g.read((uint8_t *)&h, sizeof h) == sizeof h && h.version >= 5 && lf::answerOffset(h) + 16 <= g.size()) {
        lf::LiftAnswer a;
        g.seek(lf::answerOffset(h));
        if (g.read((uint8_t *)&a, sizeof a) == sizeof a && !memcmp(a.magic, "LAN1", 4)) {
          a.reps = (uint8_t)reps;
          a.how = how;
          a.source = 1;
          a.asked = asked;
          a.shown = shown;
          a.answeredAt = gTimeKnown ? (uint32_t)nowT() : 0;
          if (a.shown == lcn::SHOWN_LATER) {   // the file is done, so its result block is there: the stick's own count
            lf::LiftResult fr;
            if (g.seek(lf::resultOffset(h)) && g.read((uint8_t *)&fr, sizeof fr) == sizeof fr) lcn::fillShown(a, fr);
          }
          ok = g.seek(lf::answerOffset(h)) && g.write((const uint8_t *)&a, sizeof a) == sizeof a;
          if (ok) { lastAns = a; lastAnsFor = n; }
        }
      }
      g.close();
    }
  }
  if (ok) sentDrop(n);
  xSemaphoreGive(fileMx);
  return ok;
}
bool liftAnswerOf(int n, lf::LiftAnswer &a) {
  if (n == lastAnsFor && n) { a = lastAns; return true; }
  return false;
}

// ------------------------------------------------------------------ Calibrate (lift_cal.h)
// The chip set up exactly as for a recording (chipForRecording / chipBack), its FIFO emptied every 20 ms like a
// recording's, each reading fed to the stillness test; a pose is taken after 3 s dead still (lift_cal.h has the
// thresholds and why). Six poses at least 40 degrees apart, then the fit; a good one replaces the kept one.
static lc::Still still;
static lc::Pose poses[lc::POSES];
static int nPoses = 0;
static double calTempSum = 0;
static int calTempN = 0;
static bool calReal = true;          // test switch: real stillness takes poses (false: only made-up ones)
static uint8_t calStatus = 0;        // 0 moving, 1 holding still, 2 turn it another way
static uint8_t calResult = 0;
static String calWhy;
static float calMaxOff = 0;
static uint32_t calTicks = 0;
static uint8_t *calFifo = nullptr;

static String calDate(uint32_t when) {
  if (!when) return String();
  time_t t = when;
  struct tm lt;
  localtime_r(&t, &lt);
  char b[16];
  strftime(b, sizeof b, "%Y-%m-%d", &lt);
  return b;
}

// The kept record, read from the settings store once and then held (the Ready screen asks at every frame).
static lc::CalRec calRec;
static int calLoaded = 0;   // 0 not read yet, 1 read
static const lc::CalRec &calKeptRec() {
  if (!calLoaded) {
    memset(&calRec, 0, sizeof calRec);
    if (lp.getBytesLength("cal") == sizeof calRec) lp.getBytes("cal", &calRec, sizeof calRec);
    calLoaded = 1;
  }
  return calRec;
}

static const lc::CalRec &calKeptFresh() { calLoaded = 0; return calKeptRec(); }

bool liftCalKept(uint32_t *when) {
  const lc::CalRec &r = calKeptRec();
  if (!lc::recValid(r)) return false;
  if (when) *when = r.when;
  return true;
}

bool liftCalStart(String &why) {
  if (phase == L_CALIBRATING) { why = "Busy|calibrating"; return false; }
  if (phase != L_IDLE) { why = "Busy|still saving"; return false; }
  if (guardPhase() != G_OFF) { why = "Door alarm on|turn it off first"; return false; }
  if (btrOn()) { why = "Bluetooth on|leave it first"; return false; }
  if (!M5.Imu.isEnabled()) { why = "No motion chip|found"; return false; }
  calFifo = (uint8_t *)heap_caps_malloc(FIFO_MAX + 16, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!calFifo) { why = "No memory|for it"; return false; }
  if (!chipForRecording()) {
    chipBack();
    free(calFifo);
    calFifo = nullptr;
    why = "Motion chip|did not answer";
    return false;
  }
  still.reset();
  nPoses = 0;
  calTempSum = 0;
  calTempN = 0;
  calStatus = 0;
  calResult = 0;
  calWhy = "";
  calMaxOff = 0;
  fst = lf::FifoStats();
  memset(&lastS, 0, sizeof lastS);
  haveFull = false;
  lastReadMs = millis();
  phase = L_CALIBRATING;
  return true;
}

static void calEnd() {
  chipBack();
  free(calFifo);
  calFifo = nullptr;
  phase = L_IDLE;
}

void liftCalCancel() {
  if (phase != L_CALIBRATING) return;
  calEnd();
  calResult = 0;
}

static void calFinish() {
  lc::Cal c;
  lc::Verdict v = lc::fit(poses, nPoses, c);
  calMaxOff = c.maxOffMg();
  if (v == lc::FIT_OK) {
    int16_t t = calTempN ? (int16_t)lround(calTempSum / calTempN) : INT16_MIN;
    lc::CalRec r = lc::toRec(c, nPoses, gTimeKnown ? (uint32_t)nowT() : 0, t, 16);
    calLoaded = 0;   // read again from the store: what is shown is what was kept
    if (lp.putBytes("cal", &r, sizeof r) == sizeof r) calResult = 1;
    else { calResult = 2; calWhy = "could not keep it"; }
  } else {
    calResult = 2;
    calWhy = lc::verdictWords(v);
  }
  calEnd();
}

// A pose (real or made up): taken unless it is too like one taken already.
static bool calTake(const lc::Pose &p) {
  if (!lc::farEnough(poses, nPoses, p)) { calStatus = 2; return false; }
  poses[nPoses++] = p;
  int16_t t = readTempC100();
  if (t != INT16_MIN) { calTempSum += t; calTempN++; }
  calTicks++;
  calStatus = 0;
  return true;   // the sixth: the caller runs the fit (calFinish) once it is done with the FIFO buffer
}

static void calLoop() {
  uint32_t ms = millis();
  if (ms - lastReadMs < READ_EVERY_MS) return;
  lastReadMs = ms;
  uint8_t ln[2] = {0, 0};
  if (!M5.In_I2C.readRegister(BMI, 0x24, ln, 2, I2C_HZ)) return;
  int len = ln[0] | (ln[1] & 0x3F) << 8;
  if (len <= 0) return;
  if (len > FIFO_MAX) len = FIFO_MAX;
  if (!M5.In_I2C.readRegister(BMI, 0x26, calFifo, len, I2C_HZ)) return;
  static const double A = lf::accToMs2(16), Gd = 2000.0 / 32768.0;   // m/s^2 and deg/s per count
  lf::parseFifo(calFifo, len, fst, lastS, haveFull, [](const lf::Sample &s) {
    if (nPoses >= lc::POSES) return;
    double a[3] = {s.ax * A, s.ay * A, s.az * A}, g[3] = {s.gx * Gd, s.gy * Gd, s.gz * Gd};
    still.feed(a, g);
    lc::StillState st = still.state();
    if (st == lc::STILL) {
      if (calReal) calTake(still.take());   // (too alike: status 2 until it moves)
      else if (calStatus != 2) calStatus = 1;   // test: made-up poses only; still is still
    } else if (st == lc::MOVING) calStatus = 0;
    else if (calStatus != 2) calStatus = 1;
  });
  if (nPoses >= lc::POSES) calFinish();
}

LiftCalRun liftCalRun() {
  LiftCalRun r;
  r.taken = nPoses;
  r.status = calStatus;
  r.stillS = still.seconds();
  r.result = calResult;
  r.why = calWhy;
  r.maxOffMg = calMaxOff;
  r.ticks = calTicks;
  return r;
}

bool liftCalFeed(const double a[3], const double g[3], String &why) {
  if (phase != L_CALIBRATING) { why = "not calibrating"; return false; }
  lc::Pose p;
  for (int k = 0; k < 3; k++) { p.a[k] = a[k]; p.g[k] = g[k]; }
  p.n = lc::BLOCK * lc::BLOCKS;
  if (!calTake(p)) { why = "too like a pose taken: turn it another way"; return false; }
  if (nPoses >= lc::POSES) calFinish();
  return true;
}

void liftCalUseReal(bool use) { calReal = use; }

bool liftCalClear() {
  calLoaded = 0;
  if (lp.getBytesLength("cal") == 0) return true;
  return lp.remove("cal");
}

String liftCalJson() {
  calLoaded = 0;   // GET /lift/cal reads the store itself
  lc::CalRec r = calKeptRec();
  bool kept = lc::recValid(r);
  String s = "{\"kept\":";
  if (!kept) s += "null";
  else {
    auto tri = [](double a, double b, double c, int d) {
      return "[" + String(a, d) + "," + String(b, d) + "," + String(c, d) + "]";
    };
    s += "{\"off_mg\":" + tri(r.offCmg[0] / 100.0, r.offCmg[1] / 100.0, r.offCmg[2] / 100.0, 2) + ",\"scale\":" +
         tri(lc::recScale(r, 0), lc::recScale(r, 1), lc::recScale(r, 2), 5) + ",\"gyr_dps\":" +
         tri(lc::recGyrDps(r, 0), lc::recGyrDps(r, 1), lc::recGyrDps(r, 2), 3) + ",\"when\":" + String(r.when) +
         ",\"date\":\"" + calDate(r.when) + "\",\"temp_c\":" + (r.tempC100 == INT16_MIN ? String("null") : String(r.tempC100 / 100.0, 2)) +
         ",\"leftover_mg\":" + String(r.leftoverCmg / 100.0, 2) + ",\"poses\":" + String(r.poses) + ",\"range_g\":" +
         String(r.accRangeG) + ",\"bytes\":\"";
    const uint8_t *b = (const uint8_t *)&r;
    for (int i = 0; i < (int)sizeof r; i++) { char h[4]; snprintf(h, sizeof h, "%02x", b[i]); s += h; }
    s += "\"}";
  }
  s += ",\"running\":" + String(phase == L_CALIBRATING ? "true" : "false") + ",\"taken\":" + String(nPoses) +
       ",\"result\":" + String(calResult) + ",\"why\":\"" + calWhy + "\",\"max_off_mg\":" + String(calMaxOff, 2) +
       ",\"real\":" + (calReal ? "true" : "false") + ",\"poses\":[";
  for (int i = 0; i < nPoses; i++) {
    if (i) s += ",";
    s += "[" + String(poses[i].a[0], 4) + "," + String(poses[i].a[1], 4) + "," + String(poses[i].a[2], 4) + "]";
  }
  s += "]}";
  return s;
}

// ------------------------------------------------------------------ the files
struct FileInfo { int n; size_t bytes; lf::LiftHeader h; bool good; bool haveRes; lf::LiftResult res; bool haveLabel; lf::LiftLabel label;
                  bool haveAns; lf::LiftAnswer ans; };

static std::vector<FileInfo> listFiles() {
  std::vector<FileInfo> out;
  File d = FSX.open(LIFT_DIR);
  if (!d) return out;
  for (File f = d.openNextFile(); f; f = d.openNextFile()) {
    FileInfo fi;
    fi.n = atoi(f.name());
    fi.bytes = f.size();
    fi.good = f.read((uint8_t *)&fi.h, sizeof fi.h) == sizeof fi.h && !memcmp(fi.h.magic, "LFT1", 4);
    fi.haveRes = false;
    if (fi.good && fi.h.version >= 3 && lf::resultOffset(fi.h) + sizeof fi.res <= fi.bytes && f.seek(lf::resultOffset(fi.h)) &&
        f.read((uint8_t *)&fi.res, sizeof fi.res) == sizeof fi.res && !memcmp(fi.res.magic, "LRS1", 4))
      fi.haveRes = true;
    fi.haveLabel = false;
    if (fi.haveRes && fi.h.version >= 4 && lf::resultOffset(fi.h) + 32 + sizeof fi.label <= fi.bytes &&
        f.read((uint8_t *)&fi.label, sizeof fi.label) == sizeof fi.label && !memcmp(fi.label.magic, "LLB1", 4))
      fi.haveLabel = true;
    fi.haveAns = false;
    if (fi.haveLabel && fi.h.version >= 5 && lf::answerOffset(fi.h) + sizeof fi.ans <= fi.bytes &&
        f.read((uint8_t *)&fi.ans, sizeof fi.ans) == sizeof fi.ans && !memcmp(fi.ans.magic, "LAN1", 4))
      fi.haveAns = true;
    if (fi.n == curNumber && writing()) continue;   // still being written
    out.push_back(fi);
  }
  std::sort(out.begin(), out.end(), [](const FileInfo &a, const FileInfo &b) { return a.n < b.n; });
  return out;
}

int liftDelete(int n) {
  if (phase != L_IDLE) return -1;
  sentAt = 0;   // the sent marks' summary is worked out again
  int k = 0;
  for (auto &fi : listFiles())
    if (n < 0 || fi.n == n) k += FSX.remove(pathOf(fi.n)) ? 1 : 0;
  filesChanged();
  return k;
}

// ------------------------------------------------------------------ sent through the door
// The numbers of kept recordings service has, as "13,14," in NVS "lift"/"sent" (numbers are never reused).
static String sentList() { return lp.getString("sent", ""); }
static bool inList(const String &l, int n) {
  String k = String(n) + ",";
  return l.startsWith(k) || l.indexOf("," + k) >= 0;
}
// Looked at often (the power loop, the screen): worked out at most every 2 s, or at once after a change.
static int sentSkip = -1, sentNext = 0, sentCount = 0;
static void sentForget() { sentAt = 0; }
static void sentWork(int skip) {   // holding fileMx
  if (sentAt && millis() - sentAt < 2000 && sentSkip == skip) return;
  String l = sentList();
  sentNext = 0;
  sentCount = 0;
  for (auto &fi : listFiles()) {
    if (inList(l, fi.n)) sentCount++;
    else if (!sentNext && fi.good && fi.n != skip) sentNext = fi.n;
  }
  sentSkip = skip;
  sentAt = millis();
  if (!sentAt) sentAt = 1;
}
int liftNextUnsent(int skip) {
  if (phase != L_IDLE) return 0;
  xSemaphoreTake(fileMx, portMAX_DELAY);
  sentWork(skip);
  int n = sentNext;
  xSemaphoreGive(fileMx);
  return n;
}

// stick may free it, keeping the newest three for its own screen (lift_plan.h toFree; service keeps every raw file).
// One workout fills the stick's 7.5 minutes of room. Returns how many were freed.
int liftMarkSent(int n) {
  xSemaphoreTake(fileMx, portMAX_DELAY);
  String l, old = sentList();
  std::vector<int> nums;
  std::vector<bool> sent;
  for (auto &fi : listFiles()) {   // only numbers whose file is still kept (so the list never grows)
    bool s = fi.n == n || inList(old, fi.n);
    nums.push_back(fi.n);
    sent.push_back(s);
  }
  int freed = 0;
  std::vector<int> fr = pln::toFree(nums, sent, LIFT_KEEP_NEWEST);
  for (int k : fr)
    if (!(k == curNumber && writing()) && FSX.remove(pathOf(k))) freed++;
  for (size_t i = 0; i < nums.size(); i++)
    if (sent[i] && std::find(fr.begin(), fr.end(), nums[i]) == fr.end()) l += String(nums[i]) + ",";
  lp.putString("sent", l);
  sentForget();
  filesChanged();
  xSemaphoreGive(fileMx);
  return freed;
}
static void sentDrop(int n) {   // holding fileMx: n is no longer marked sent (it goes again)
  String l = sentList(), k = String(n) + ",", out;
  int from = 0;
  while (from < (int)l.length()) {
    int c = l.indexOf(',', from);
    if (c < 0) break;
    String one = l.substring(from, c + 1);
    if (one != k) out += one;
    from = c + 1;
  }
  if (out != l) lp.putString("sent", out);
  sentForget();
}
int liftSentCount() {
  xSemaphoreTake(fileMx, portMAX_DELAY);
  sentWork(sentSkip < 0 ? 0 : sentSkip);
  int k = sentCount;
  xSemaphoreGive(fileMx);
  return k;
}

bool liftFilePath(int n, String &path) {
  if (writing() && n == curNumber) return false;
  path = pathOf(n);
  return FSX.exists(path);
}

static String labelJson(const lf::LiftLabel &l) {
  char nm[41];
  memcpy(nm, l.exercise, 40);
  nm[40] = 0;
  String e = nm;
  e.replace("\\", "/");
  e.replace("\"", "'");
  return "{\"exercise\":\"" + e + "\",\"weight\":" +
         (l.weightTenths == 0xFFFF ? String("null") : String(l.weightTenths / 10.0, 1)) + ",\"set\":" + String(l.setNo) +
         ",\"sets\":" + String(l.sets) + ",\"reps\":" + String(l.reps) + ",\"limit\":" + String(l.limitPct) +
         ",\"item\":" + String(l.item) + "}";
}

String liftListJson() {
  String sentNums = "[";
  {
    String l = sentList();
    bool first = true;
    for (auto &fi : listFiles())
      if (inList(l, fi.n)) { sentNums += String(first ? "" : ",") + String(fi.n); first = false; }
    sentNums += "]";
  }
  String s = "{\"files\":[";
  bool first = true;
  for (auto &fi : listFiles()) {
    if (!first) s += ",";
    first = false;
    s += "{\"n\":" + String(fi.n) + ",\"bytes\":" + String((unsigned long)fi.bytes);
    if (fi.good)
      s += ",\"seconds\":" + String(fi.h.seconds, 2) + ",\"samples\":" + String(fi.h.samples) + ",\"reps\":" +
           String(fi.h.reps) + ",\"start\":" + String(fi.h.startEpoch) + ",\"rate\":" + String(fi.h.measuredHz, 3) +
           ",\"lost\":" + String(fi.h.lost) + ",\"test\":" + (fi.h.flags & 1 ? "true" : "false") + ",\"version\":" +
           String(fi.h.version) + ",\"stick\":" + (fi.haveRes ? liftResultJson(fi.res) : String("null")) +
           ",\"label\":" + (fi.haveLabel ? labelJson(fi.label) : String("null")) + ",\"answer\":" +
           (fi.haveAns && fi.ans.reps != 255 ? "{\"reps\":" + String(fi.ans.reps) + ",\"how\":" + String(fi.ans.how) + ",\"asked\":" +
            String(fi.ans.asked) + ",\"shown\":" + String(fi.ans.shown) + ",\"at\":" + String(fi.ans.answeredAt) + "}" : String("null"));
    else s += ",\"damaged\":true";
    s += "}";
  }
  s += "],\"sent\":" + sentNums + ",\"room_s\":" + String(liftRoomSeconds()) + ",\"keep_free\":" + String((unsigned long)LIFT_KEEP_FREE) +
       ",\"busy\":" + (liftBusy() ? "true" : "false") + ",\"limit\":" + String(liftLimitPct()) + "}";
  return s;
}

String liftStateJson() {
  static const char *const PH[] = {"idle", "recording", "saving", "calibrating", "counting"};
  static const char *const WHY[] = {"front", "time", "room", "test", "error"};
  String s = String("{\"phase\":\"") + PH[phase] + "\",\"recording\":" + (phase == L_RECORDING ? "true" : "false");
  if (phase == L_RECORDING)
    s += ",\"seconds\":" + String(liftElapsedMs() / 1000.0f, 1) + ",\"samples\":" + String(count) + ",\"max_s\":" +
         String(maxSeconds) + ",\"lost_so_far\":" + String(fst.lost + overStore) + ",\"worst_gap_ms\":" +
         String(worstGapUs / 1000.0f, 1) + ",\"test\":" + (testRun ? "true" : "false");
  s += ",\"files\":" + String(liftFileCount()) + ",\"room_s\":" + String(liftRoomSeconds());
  if (lastNumber || lastSamples) {
    s += ",\"last\":{\"n\":" + String(lastNumber) + ",\"seconds\":" + String(lastSeconds, 2) + ",\"samples\":" +
         String(lastSamples) + ",\"rate\":" + String(lastHz, 3) + ",\"lost\":" + String(lastLost) + ",\"stop\":\"" +
         WHY[lastStop] + "\",\"worst_gap_ms\":" + String(lastWorstUs / 1000.0f, 1) + ",\"fit_resid_ms\":" +
         String(lastResidUs / 1000.0f, 2) + ",\"sensor_rate\":" + String(lastSensorHz, 3) + ",\"patched\":" +
         String(lastPatched) + ",\"partial_start\":" + String(fst.partialStart) + ",\"unknown\":" + String(fst.unknown) +
         ",\"configs\":" + String(fst.configs) + ",\"regs_back\":" + (regsSame ? "true" : "false") + ",\"chip_err\":" + String(chipErr) +
         ",\"stick\":" + (lastResValid && lastResFor == lastNumber ? liftResultJson(lastRes) : String("null")) + "}";
  }
  s += ",\"limit\":" + String(liftLimitPct());
  if (lastError.length()) s += ",\"error\":\"" + lastError + "\"";
  s += ",\"test_beeps\":" + String(gLiftTestBeepVolume);
  uint32_t when = 0;
  bool kept = liftCalKept(&when);
  s += String(",\"cal\":{\"kept\":") + (kept ? "true" : "false");
  if (kept) s += ",\"date\":\"" + calDate(when) + "\"";
  if (phase == L_CALIBRATING) {
    static const char *const CS[] = {"moving", "hold still", "turn it another way"};
    LiftCalRun r = liftCalRun();
    s += ",\"running\":{\"taken\":" + String(r.taken) + ",\"status\":\"" + CS[r.status] + "\",\"still_s\":" +
         String(r.stillS, 2) + ",\"real\":" + (calReal ? "true" : "false") + "}";
  }
  s += "}}";
  return s;
}

String liftRegsJson() {
  uint8_t now[NREGS];
  readRegs(now);
  auto hex = [](const uint8_t *r) {
    String s = "[";
    for (int i = 0; i < NREGS; i++) { char b[8]; snprintf(b, sizeof b, "%s\"%02X\"", i ? "," : "", r[i]); s += b; }
    return s + "]";
  };
  String s = "{\"regs\":[";
  for (int i = 0; i < NREGS; i++) { char b[8]; snprintf(b, sizeof b, "%s\"%02X\"", i ? "," : "", REGS[i]); s += b; }
  s += "],\"now\":" + hex(now);
  if (regsKnown) s += ",\"before_last\":" + hex(regsBefore) + ",\"after_last\":" + hex(regsAfter);
  s += String(",\"same\":") + (regsSame ? "true" : "false") + "}";
  return s;
}

int liftMathsVersion() { return lm::MATHS_VERSION; }
