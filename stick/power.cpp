// power.cpp: low power and the battery log (SPEC section 10, "Low power").
//
// The battery log: a record each minute while awake, at each wake from a sleep and when the state changes
// (battery_log.h), kept in the file area (/batlog.bin, a few days), read as GET /battery.csv and summed up
// per state on the page (GET /battery.json, `stick.py battery`). Nothing on this board measures the battery's
// current (the power chip reports voltages only), so how long each state lasts can only come from this log.
//
// Three states (on battery only; plugged in the stick never sleeps, so service can always reach it):
//  - Resting: the screen dark for a minute and nothing going on (no sound, recording, ask being answered,
//    alarm ringing or about to, infrared learning, door alarm counting down, Bluetooth): Wi-Fi off and the
//    chip in "light sleep" (memory kept, everything paused). Either button wakes it at once (the press
//    lights the screen, as on any dark screen; holding Front on the clock still records). It wakes by
//    itself for the alarm (3 s early, or 10 minutes early with the wake light), and every 15 minutes for
//    about 20 seconds with Wi-Fi on: kept recordings and door events go out, the clock is set right from
//    the internet (the error it had is written to the log: that is the drift measurement), and an update
//    sent at that moment gets in. Plugging in wakes it for good.
//  - Door alarm asleep: the same sleep, but the motion chip (BMI270) watches with its own "any-motion"
//    setting; its signal reaches the chip through the power chip (BMI270 INT1 -> power chip PYG4 -> its IRQ
//    output PYG1 -> ESP32 G13). Waking on it counts as the door moving and the siren or chime starts at
//    once; then the stick watches with its own, finer detection again.
//  - Bluetooth: not asleep (see bt.cpp: this core's Bluetooth can't keep a link through a sleep); the
//    Bluetooth app runs the chip slower and keeps the screen dark instead.
//
// Why light sleep and not the deep sleep or the power-off through the power chip: both restart the
// program on waking (a second or more before anything can sound or be shown, and everything in memory
// lost: a recording waiting to be sent, the asks being followed, the door alarm's state). Light sleep
// wakes in about a millisecond and carries on where it stopped. What it costs is measured by the log.
#include <M5Unified.h>
#include "fsx.h"   // the file area (LittleFS; in the testers' program only its own folder)
#include <esp_sleep.h>
#include <driver/gpio.h>
#include <sys/time.h>
#include "ui.h"
#include "screen.h"
#include "guard.h"
#include "bt.h"
#include "battery_log.h"
#include "power.h"
#include "lift.h"

extern volatile int64_t gWakeClockUs, gWakeTimerUs;
extern volatile int32_t gDriftMs;
extern volatile bool gDriftNew;
void netRadio(bool on);
bool netRadioIsOff();
bool audioIdle();
bool notesBusy(bool follow);
void notesRetrySoon();
uint32_t frontDownMs();

static const gpio_num_t PIN_FRONT = GPIO_NUM_11, PIN_SIDE = GPIO_NUM_12, PIN_PM1_IRQ = GPIO_NUM_13;
static const uint8_t BMI = 0x68, PM1 = 0x6e;
static const uint32_t I2C_HZ = 400000;
static void ledSet(bool on);   // the green light (below)

static const uint32_t REST_AFTER_DARK_MS = 60000;   // dark this long (and nothing going on): rest
static const uint32_t WAKE_EVERY_S = 900;           // timed wake while resting
static const uint32_t WINDOW_MS = 20000;            // Wi-Fi on this long after it joined, at a timed wake
static const uint32_t JOIN_GIVEUP_MS = 15000;       // no Wi-Fi by then: back to sleep
static const uint32_t WINDOW_MAX_MS = 60000;        // at most this long awake for one timed wake
// Resting on battery for real. False until it has been proven on the stick with the test switch (a build
// with false never sleeps unless POST /power rest=1 asks it to).
static const bool REST_LIVE = true;
static const uint32_t NO_REST_AFTER_START_MS = 120000;   // after a start: reachable (a new program confirms itself)

// ------------------------------------------------------------------ test-only switches (never kept)
static bool testRest = false;          // rest even when plugged in (POST /power rest=1), ends by itself
static uint32_t testUntil = 0;
static uint32_t testWakeS = 0;         // a shorter timed wake (60..900 s)
static int testMotionLsb = -1;         // the motion chip's threshold, in its own steps (0.49 mg), for the test
static bool testNow = false;           // rest at the next chance (skip the minute of dark)
static bool testActive() {
  if (testRest && (int32_t)(millis() - testUntil) >= 0) testRest = false;   // 2 hours at most
  return testRest;
}

// ------------------------------------------------------------------ what happened (GET /state "power")
enum Mode : uint8_t { M_AWAKE, M_WINDOW };
static Mode mode = M_AWAKE;
static bool windowGuard = false;
static uint32_t windowStart = 0, wifiUpAt = 0;
static uint32_t sleeps = 0, wakesTimer = 0, wakesButton = 0, wakesMotion = 0, wakesPlug = 0, wakesAlarm = 0;
static uint64_t sleptMs = 0;
static String lastWake = "none", lastBlock = "", lastErr = "";
static uint32_t watchingSince = 0;
static int32_t lastDriftMs = 0;
static uint32_t lastDriftAt = 0;
static uint32_t lastSleepMs = 0, lastWakeAt = 0;

// The sleeping clock's own error, learned (power.cpp, measured 2026-12-01: the internal oscillator runs about
// 0.8% fast asleep: +2.5 s after 300 s, +0.45 s after 60 s). After each sleep the time is put back by this
// much per second slept; each internet time at a timed wake shows what is left and the rate is nudged
// toward it (kept across a restart, in the settings store). So away from Wi-Fi the alarm stays close.
#include <Preferences.h>
static Preferences pwPrefs;
static float clockPpm = 8000;          // + = the sleeping clock runs fast; corrected by this much
static uint64_t sleptSinceSyncMs = 0;  // asleep since the last internet time (what the next error is over)
static bool ppmLoaded = false;
static void loadPpm() {
  if (ppmLoaded) return;
  ppmLoaded = true;
  pwPrefs.begin(NVS_POWER, false);
  clockPpm = pwPrefs.getFloat("ppm", clockPpm);
}
// The error found at a timed wake (ms, + = still fast after the correction): nudge the rate.
static void learnPpm(int32_t errMs) {
  if (sleptSinceSyncMs < 50000) { sleptSinceSyncMs = 0; return; }
  float left = errMs * 1e6f / (float)sleptSinceSyncMs;
  float before = clockPpm;
  clockPpm += 0.5f * left;
  if (clockPpm > 30000) clockPpm = 30000;
  if (clockPpm < -30000) clockPpm = -30000;
  sleptSinceSyncMs = 0;
  if (fabsf(clockPpm - pwPrefs.getFloat("ppm", 1e9f)) > 100) pwPrefs.putFloat("ppm", clockPpm);
  (void)before;
}

// ------------------------------------------------------------------ the battery log
static uint32_t lastRec = 0;
static uint8_t curState = bl::AWAKE;
static bool started = false;

static void writeRec(uint8_t state, bool fresh, bool drift = false, int32_t driftMs = 0) {
  bl::Rec r = {};
  r.epoch = gTimeKnown ? (uint32_t)nowT() : 0;
  r.up_s = (uint32_t)(esp_timer_get_time() / 1000000);
  int mv = gPower.vbatMv, pct = gPower.percent;
  if (fresh) {   // just woke: read the battery now (the main loop's reading is a few seconds old and smoothed)
    mv = M5.Power.getBatteryVoltage();
    pct = M5.Power.getBatteryLevel();
  }
  r.mv = mv > 0 && mv < 65535 ? mv : 0;
  r.pct = pct >= 0 && pct <= 100 ? pct : 255;
  r.state = state;
  r.flags = (gPower.plugged ? bl::PLUGGED : 0) | (gPower.charging ? bl::CHARGING : 0) | (gTimeKnown ? bl::TIME_KNOWN : 0) |
            (screenIsDark() ? 0 : bl::SCREEN_LIT);
  if (drift) {
    r.flags |= bl::DRIFT;
    int32_t ds = driftMs / 100;
    r.drift_ds = ds > 32767 ? 32767 : ds < -32767 ? -32767 : ds;
  }
  File f = FSX.open(BATLOG_PATH, "a");
  if (!f) return;
  f.write((const uint8_t *)&r, sizeof r);
  size_t size = f.size();
  f.close();
  lastRec = millis();
  if (size > bl::KEEP * sizeof r) {   // keep the newest records: read them, write them back
    size_t keep = bl::TRIM_TO * sizeof r;
    uint8_t *buf = (uint8_t *)heap_caps_malloc(keep, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!buf) return;
    File g = FSX.open(BATLOG_PATH, "r");
    if (g) {
      g.seek(size - keep);
      size_t got = g.read(buf, keep);
      g.close();
      if (got == keep) {
        File h = FSX.open(BATLOG_PATH, "w");
        if (h) { h.write(buf, keep); h.close(); }
      }
    }
    free(buf);
  }
}

// Reads the whole log (oldest first) into memory from PSRAM. The caller frees it.
static bl::Rec *readLog(size_t *n) {
  *n = 0;
  File f = FSX.open(BATLOG_PATH, "r");
  if (!f) return nullptr;
  size_t size = f.size() / sizeof(bl::Rec) * sizeof(bl::Rec);
  bl::Rec *r = (bl::Rec *)heap_caps_malloc(size ? size : 1, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (r && f.read((uint8_t *)r, size) == size) *n = size / sizeof(bl::Rec);
  f.close();
  return r;
}

void batteryCsvEach(int lastN, void (*emit)(const char *line, void *ctx), void *ctx) {
  size_t n;
  bl::Rec *r;
  { Lock l; r = readLog(&n); }
  emit(bl::csvHeader(), ctx);
  if (!r) return;
  size_t from = lastN > 0 && (size_t)lastN < n ? n - lastN : 0;
  char line[128], local[24];
  for (size_t i = from; i < n; i++) {
    local[0] = 0;
    if (r[i].flags & bl::TIME_KNOWN) {
      time_t t = r[i].epoch;
      struct tm lt;
      localtime_r(&t, &lt);
      strftime(local, sizeof local, "%Y-%m-%d %H:%M:%S", &lt);
    }
    bl::csvLine(r[i], local, line, sizeof line);
    emit(line, ctx);
  }
  free(r);
}

String batteryJson() {
  size_t n;
  bl::Rec *r;
  { Lock l; r = readLog(&n); }
  bl::Estimate est[bl::STATE_COUNT];
  int pairs = 0;
  double ppm = 0;
  if (r) { bl::estimate(r, n, est); ppm = bl::driftPpm(r, n, &pairs); }
  String s = "{\"records\":" + String((unsigned long)n);
  if (n) s += ",\"first_epoch\":" + String((unsigned long)r[0].epoch) + ",\"last_epoch\":" + String((unsigned long)r[n - 1].epoch);
  s += ",\"percent\":" + String(gPower.percent) + ",\"battery_mv\":" + String(gPower.vbatMv) + ",\"plugged\":" + (gPower.plugged ? "true" : "false");
  s += ",\"states\":{";
  bool firstOut = true;
  for (int i = 0; i < bl::STATE_COUNT; i++) {
    if (i == bl::START) continue;
    char b[200];
    double full = est[i].fullHours(), left = full > 0 && gPower.percent >= 0 ? full * gPower.percent / 100.0 : 0;
    snprintf(b, sizeof b, "%s\"%s\":{\"name\":\"%s\",\"hours\":%.2f,\"percent_used\":%.1f,\"stretches\":%d,\"percent_per_hour\":%.2f,"
             "\"full_battery_hours\":%.1f,\"hours_left_now\":%.1f}",
             firstOut ? "" : ",", bl::STATE_KEYS[i], bl::STATE_NAMES[i], est[i].hours, est[i].drop, est[i].stretches, est[i].perHour(),
             full, left);
    s += b;
    firstOut = false;
  }
  char d[120];
  snprintf(d, sizeof d, "},\"clock_drift\":{\"ppm\":%.0f,\"seconds_per_hour\":%.1f,\"pairs\":%d}", ppm, ppm * 3600 / 1e6, pairs);
  s += d;
  // the last 12 records, newest first, for the page's table
  s += ",\"recent\":[";
  for (size_t k = 0; k < 12 && k < n; k++) {
    const bl::Rec &x = r[n - 1 - k];
    char b[160];
    snprintf(b, sizeof b, "%s{\"epoch\":%lu,\"state\":\"%s\",\"mv\":%u,\"percent\":%d,\"plugged\":%s,\"drift_s\":%s}", k ? "," : "",
             (unsigned long)x.epoch, x.state < bl::STATE_COUNT ? bl::STATE_KEYS[x.state] : "?", x.mv, x.pct <= 100 ? x.pct : -1,
             (x.flags & bl::PLUGGED) ? "true" : "false", (x.flags & bl::DRIFT) ? String(x.drift_ds / 10.0, 1).c_str() : "null");
    s += b;
  }
  free(r);
  return s + "]}";
}

// The state now, for the log: what the stick is doing while awake.
static uint8_t awakeState() {
  if (btrOn()) return bl::BLUETOOTH;
  if (mode == M_WINDOW) return bl::WAKE;
  return bl::AWAKE;
}

static void logLoop() {
  if (!started) {
    if (millis() < 4000) return;   // the battery reading settles for a few seconds after start
    started = true;
    Lock l;
    curState = awakeState();
    writeRec(bl::START, false);
    return;
  }
  uint8_t st = awakeState();
  if (st != curState) {   // the state changed: close the stretch of the old one
    Lock l;
    writeRec(curState, false);
    curState = st;
    return;
  }
  if (gDriftNew) {   // the clock's error at the last wake, now that the internet time has come
    gDriftNew = false;
    lastDriftMs = gDriftMs;
    lastDriftAt = millis();
    learnPpm(gDriftMs);
    Lock l;
    writeRec(curState, false, true, gDriftMs);
    return;
  }
  if (millis() - lastRec >= 60000) {
    Lock l;
    writeRec(curState, false);
  }
}

// ------------------------------------------------------------------ the motion chip (BMI270)
// Its "any-motion" feature: an interrupt when the change of acceleration on any axis stays above a
// threshold for a set time. Configured through its feature page (Bosch BMI270 data sheet: page 1, offset
// 0x0C; duration bits 0-12 in 20 ms steps with the x/y/z bits 13-15; threshold bits 0-10 in steps of
// 1/2048 g (0.49 mg) with "enable" bit 15). Registers saved before and put back after, so M5Unified's
// reading and the awake door alarm are as they were.
static uint8_t savedAcc = 0, savedGyr = 0, savedPwrCtrl = 0, savedPwrConf = 0, savedIo1 = 0, savedLatch = 0, savedMap1 = 0,
               savedMapData = 0;
static bool imuChanged = false;

static bool bmiW(uint8_t reg, uint8_t v) { bool ok = M5.In_I2C.writeRegister8(BMI, reg, v, I2C_HZ); delayMicroseconds(500); return ok; }
static uint8_t bmiR(uint8_t reg) { return M5.In_I2C.readRegister8(BMI, reg, I2C_HZ); }

// The chip's threshold and how long it must last, for each sensitivity (gm::LOW_S, MEDIUM_S, HIGH_S). The
// awake detection watches turning (the gyro) and jolts; the motion chip asleep sees only changes of
// acceleration: a door swinging on its hinges barely changes it (about 0.05 g at the start and the end of a
// normal swing for a stick 80 cm from the hinge), so asleep it is less sensitive to a slow, smooth door.
// The lowest thresholds are kept well above the still noise measured on 2026-11-30 (largest jolt 0.0043 g).
struct ChipLevel { uint16_t lsb; uint16_t dur20ms; };
static const ChipLevel CHIP_LEVELS[3] = {
    {164, 10},   
    {82, 3},     
    {41, 2},     
};

static bool imuSave() {
  if (imuChanged) return true;
  savedAcc = bmiR(0x40);
  savedGyr = bmiR(0x42);
  savedPwrCtrl = bmiR(0x7D);
  savedPwrConf = bmiR(0x7C);
  savedIo1 = bmiR(0x53);
  savedLatch = bmiR(0x55);
  savedMap1 = bmiR(0x56);
  savedMapData = bmiR(0x58);   // M5Unified maps data-ready etc. to INT1 and INT2 (0xFF): off while sleeping
  imuChanged = true;
  return true;
}

// Low power for the chip: only the accelerometer, 50 readings a second, averaged lightly, power saving on.
static int tAcc = 0x17, tPsave = 1, tOff = 0x0C;   // test overrides (POST /power/chain acc= psave= off=)
static bool imuAnyMotion(uint8_t sens) {
  imuSave();
  bmiW(0x7C, 0x00);   // power saving off while writing
  ChipLevel lv = CHIP_LEVELS[sens < 3 ? sens : 1];
  if (testMotionLsb >= 0) lv.lsb = testMotionLsb, lv.dur20ms = 1;
  // as Bosch's driver does it: read the whole 16-byte feature page, change the any-motion part, write the
  // whole page back from its start (a write of only those 4 bytes was not taken: checked on the stick)
  uint16_t w0 = (lv.dur20ms & 0x1FFF) | 0xE000;             // duration, x, y, z
  uint16_t w1 = (lv.lsb & 0x07FF) | 0x8000;                 // threshold, enable
  uint8_t page[16] = {0}, back[16] = {0};
  bool ok = bmiW(0x2F, 1);                                  // feature page 1
  ok = ok && M5.In_I2C.readRegister(BMI, 0x30, page, 16, I2C_HZ);
  page[tOff] = w0 & 0xFF; page[tOff + 1] = w0 >> 8; page[tOff + 2] = w1 & 0xFF; page[tOff + 3] = w1 >> 8;
  ok = ok && M5.In_I2C.writeRegister(BMI, 0x30, page, 16, I2C_HZ);
  delayMicroseconds(500);
  M5.In_I2C.readRegister(BMI, 0x30, back, 16, I2C_HZ);
  ok = ok && memcmp(back, page, 16) == 0;
  bmiW(0x2F, 0);
  ok = ok && bmiW(0x53, 0x08);    // INT1: output on, push-pull, active low
  ok = ok && bmiW(0x55, 0x01);    // latched: stays low until read
  ok = ok && bmiW(0x58, 0x00);    // nothing else on INT1 / INT2 (data ready would wake it 50 times a second)
  ok = ok && bmiW(0x56, 0x40);    // any-motion on INT1
  ok = ok && bmiW(0x42, savedGyr);
  ok = ok && bmiW(0x40, tAcc);    // accelerometer 50 Hz, low-power averaging (0x17)
  ok = ok && bmiW(0x7D, 0x04);    // accelerometer only (gyro off)
  bmiR(0x1C);                     // clear anything latched
  bmiW(0x7C, tPsave ? 0x01 : 0x00);   // power saving on
  return ok;
}

// Just the accelerometer and gyro off (resting, no door alarm): the chip draws next to nothing.
static void imuSuspend() {
  imuSave();
  bmiW(0x7C, 0x00);
  bmiW(0x56, 0x00);
  bmiW(0x7D, 0x00);
  bmiW(0x7C, 0x01);
}

static void imuRestore() {
  if (!imuChanged) return;
  bmiW(0x7C, 0x00);
  delay(1);
  bmiW(0x2F, 1);   // any-motion off (the whole page read, changed, written back)
  uint8_t page[16] = {0};
  M5.In_I2C.readRegister(BMI, 0x30, page, 16, I2C_HZ);
  page[tOff + 3] &= 0x7F;
  M5.In_I2C.writeRegister(BMI, 0x30, page, 16, I2C_HZ);
  delayMicroseconds(500);
  bmiW(0x2F, 0);
  bmiW(0x56, savedMap1);
  bmiW(0x58, savedMapData);
  bmiW(0x55, savedLatch);
  bmiW(0x53, savedIo1);
  bmiW(0x40, savedAcc);
  bmiW(0x42, savedGyr);
  bmiW(0x7D, savedPwrCtrl ? savedPwrCtrl : 0x0E);
  bmiW(0x7C, savedPwrConf);
  bmiR(0x1C);
  imuChanged = false;
}

// ------------------------------------------------------------------ the power chip's alert line (G13)
// PYG4 (the motion chip's INT1) as an input with a pull-up whose falling edge raises the power chip's
// alert; USB being plugged in raises it too; everything else masked. PYG1 is the alert output to G13.
static bool pm1Armed = false;
static bool pm1Arm(bool motion) {
  auto &p = M5.Power.M5pm1;
  bool ok = p.setGPIOFunction(m5::M5PM1_Class::gpio4, m5::M5PM1_Class::gpio);
  ok = p.setGPIOMode(m5::M5PM1_Class::gpio4, m5::M5PM1_Class::input) && ok;
  ok = p.setGPIOPull(m5::M5PM1_Class::gpio4, m5::M5PM1_Class::pull_up) && ok;
  ok = p.setGPIOMode(m5::M5PM1_Class::gpio1, m5::M5PM1_Class::output) && ok;
  ok = p.setGPIODrive(m5::M5PM1_Class::gpio1, m5::M5PM1_Class::push_pull) && ok;
  ok = p.setGPIOPull(m5::M5PM1_Class::gpio1, m5::M5PM1_Class::pull_up) && ok;
  ok = p.setGPIOOutput(m5::M5PM1_Class::gpio1, true) && ok;
  ok = p.setGPIOFunction(m5::M5PM1_Class::gpio1, m5::M5PM1_Class::irq) && ok;
  ok = p.setGPIOIRQMaskBits(motion ? 0x0F : 0x1F) && ok;   // bit = 1 masked; GPIO4 open only for the door alarm
  ok = p.setSystemIRQMaskBits(0x3E) && ok;                 // USB plugged in (bit 0) only
  ok = p.setButtonIRQMaskBits(0x07) && ok;                 // the power button's clicks: not ours
  p.clearIRQStatus();
  pinMode(PIN_PM1_IRQ, INPUT_PULLUP);
  pm1Armed = ok;
  return ok;
}
static void pm1Disarm() {
  auto &p = M5.Power.M5pm1;
  p.setGPIOIRQMaskBits(0x1F);
  p.setSystemIRQMaskBits(0x3F);
  p.clearIRQStatus();
  pm1Armed = false;
}
// What raised the alert: bits of GPIO (0x10 = PYG4, the motion chip) and system (0x01 = USB plugged in).
// (Read at the power chip's default 100 kHz. On the stick these status bits read 0 even while the line was
// low, so the decision below goes by the lines themselves; the bits only tell USB apart.)
static void pm1Why(uint8_t *gpio, uint8_t *sys) {
  *gpio = M5.In_I2C.readRegister8(PM1, 0x40, 100000);
  *sys = M5.In_I2C.readRegister8(PM1, 0x41, 100000);
}

// ------------------------------------------------------------------ deciding to rest
static bool lineLow(gpio_num_t p) { return gpio_get_level(p) == 0; }

// Why the stick may not rest now ("" = it may). `guard` gets whether it would be the door alarm's sleep.
static const char *restBlock(bool *guard) {
  *guard = false;
  bool test = testActive();
  if (!onBattery() && !test) return "plugged in";
  if (!REST_LIVE && !test) return "resting not switched on in this build";
  if (millis() < NO_REST_AFTER_START_MS) return "just started";
  if (btrOn()) return "Bluetooth";
  if (alarmRinging() || toneActive() || !audioIdle()) return "sound";
  if (soundState().playing) return "sound playing";
  if (noteRecording() || notesBusy(true)) return "recording or an ask";
  if (irReceiving()) return "infrared";
  if (messageShowing()) return "message";
  if (alarmWakeLight() > 0) return "wake light";
  if (lineLow(PIN_FRONT) || lineLow(PIN_SIDE)) return "button down";
  if (liftBusy()) return "recording motion";   // the Lift app (lift.cpp): the chip is sampling
  // the door (door.cpp): a fresh program has 5 minutes to reach the door or home (asleep it could not), an update
  // downloading, a check or a Lift file to send while the door can be reached
  if (doorOnTrial()) return "trying a new program";
  if (doorKeepsAwake()) return "door: working";
  GuardPhase gp = guardPhase();
  if (gp == G_WATCHING) {
    if (!watchingSince) watchingSince = millis();
    if (millis() - watchingSince < 5000 && !testNow) return "door alarm settling";
    *guard = true;
    return "";
  }
  watchingSince = 0;
  if (gp != G_OFF) return "door alarm";
  if (appCurrent()->busy()) return "app busy";
  if (!screenIsDark()) return "screen lit";
  uint32_t darkAt = onBattery() ? DARK_MS_BATTERY : DARK_MS;
  if (sinceLastPress() < darkAt + REST_AFTER_DARK_MS && !testNow) return "dark less than a minute";
  return "";
}

// Seconds until the next timed wake: 15 minutes, or sooner for the alarm (3 s early; 10 minutes early with
// the wake light, which starts then). 0 = the alarm is so close the stick should stay awake.
static uint32_t nextWakeS() {
  uint32_t s = testWakeS ? testWakeS : WAKE_EVERY_S;
  time_t a = alarmNext();
  if (a && gTimeKnown) {
    long lead = S.wakeLight ? 600 : 0;
    long d = (long)(a - nowT()) - lead - 3;
    if (d <= 2) return 0;
    if ((uint32_t)d < s) s = d;
  }
  return s;
}

enum Wake : uint8_t { W_NONE, W_BUTTON, W_TIMER, W_ALARM, W_MOTION, W_PLUG, W_ERROR };

// Display, infrared, motion chip and alert line set for sleeping (main loop, holding the lock).
static void prepare(bool guard) {
  if (!gPower.plugged) ledSet(false);
  M5.Display.sleep();   // backlight off and the screen's controller asleep
  irPowerOff();
  if (guard) { imuAnyMotion(G.sens); guardChipWatching(true); }
  else imuSuspend();
  pm1Arm(guard);
}

// The chip asleep until a button, the alert line or the timer; returns why it woke. Holding the lock.
static Wake sleepOnce(bool guard) {
  uint32_t secs = nextWakeS();
  if (!secs) return W_ALARM;
  if (lineLow(PIN_FRONT) || lineLow(PIN_SIDE)) return W_BUTTON;
  if (pm1Armed && lineLow(PIN_PM1_IRQ)) {   // raised while getting ready: look at why, without sleeping
    uint8_t g, s;
    pm1Why(&g, &s);
    M5.Power.M5pm1.clearIRQStatus();
    if (s & 0x01) return W_PLUG;
    if (guard) return W_MOTION;
  }
  gpio_wakeup_enable(PIN_FRONT, GPIO_INTR_LOW_LEVEL);
  gpio_wakeup_enable(PIN_SIDE, GPIO_INTR_LOW_LEVEL);
  if (pm1Armed && !lineLow(PIN_PM1_IRQ)) gpio_wakeup_enable(PIN_PM1_IRQ, GPIO_INTR_LOW_LEVEL);
  esp_sleep_enable_gpio_wakeup();
  esp_sleep_enable_timer_wakeup((uint64_t)secs * 1000000ULL);
  int64_t t0 = esp_timer_get_time();
  esp_err_t e = esp_light_sleep_start();
  int64_t t1 = esp_timer_get_time();
  struct timeval tv;
  gettimeofday(&tv, nullptr);
  if (gTimeKnown) {   // the sleeping clock runs fast: put the time back by the learned rate
    int64_t corrUs = (int64_t)((double)(t1 - t0) * clockPpm / 1e6);
    int64_t us = (int64_t)tv.tv_sec * 1000000LL + tv.tv_usec - corrUs;
    tv.tv_sec = us / 1000000LL;
    tv.tv_usec = us % 1000000LL;
    settimeofday(&tv, nullptr);
  }
  sleptSinceSyncMs += (uint64_t)((t1 - t0) / 1000);
  gWakeClockUs = (int64_t)tv.tv_sec * 1000000LL + tv.tv_usec;   // the clock as the sleep left it...
  gWakeTimerUs = t1;                                             // ...measured against the next internet time
  gpio_wakeup_disable(PIN_FRONT);
  gpio_wakeup_disable(PIN_SIDE);
  gpio_wakeup_disable(PIN_PM1_IRQ);
  esp_sleep_disable_wakeup_source(ESP_SLEEP_WAKEUP_ALL);
  sleeps++;
  lastSleepMs = (uint32_t)((t1 - t0) / 1000);
  sleptMs += lastSleepMs;
  lastWakeAt = millis();
  writeRec(guard ? bl::GUARD_SLEEP : bl::REST, true);
  esp_sleep_wakeup_cause_t c = esp_sleep_get_wakeup_cause();
  if (e == ESP_OK && c == ESP_SLEEP_WAKEUP_TIMER) return nextWakeS() == 0 ? W_ALARM : W_TIMER;
  // a line went low (or one fell just as it was going to sleep: then the sleep is refused, which is the same
  // thing: seen on the stick, error 259): which one
  bool front = lineLow(PIN_FRONT), side = lineLow(PIN_SIDE), alert = pm1Armed && lineLow(PIN_PM1_IRQ);
  if (alert) {
    uint8_t g, s;
    pm1Why(&g, &s);
    M5.Power.M5pm1.clearIRQStatus();
    if (guard) bmiR(0x1C);   // let the motion chip's line go
    if (front || side) return W_BUTTON;   // a press moves the stick too: it is the press
    if (s & 0x01) return W_PLUG;
    if (guard) return W_MOTION;
  }
  if (e != ESP_OK && !front && !side) { lastErr = "light sleep refused: " + String((int)e); return W_ERROR; }
  return W_BUTTON;   // (a button let go again before it could be read still counts as a press)
}

// Back to normal: screen, motion chip, alert line, Wi-Fi.
static void wakeFully(bool guard) {
  M5.Display.wakeup();
  if (pm1Armed) pm1Disarm();
  imuRestore();
  if (guard) guardChipWatching(false);
  netRadio(true);
  mode = M_AWAKE;
}

static void handleWake(Wake w, bool guard) {
  if (w == W_TIMER) {   // a timed wake: Wi-Fi on for a short while, the screen stays dark
    wakesTimer++;
    lastWake = "timer";
    mode = M_WINDOW;
    windowGuard = guard;
    windowStart = millis();
    wifiUpAt = 0;
    notesRetrySoon();
    netRadio(true);
    return;
  }
  wakeFully(guard);
  switch (w) {
    case W_BUTTON:   // as on any dark screen: the press lights it (holding Front on the clock still records);
                     // a tap already let go before the chip was up lights it here, so it is never lost
      wakesButton++;
      lastWake = "button";
      if (!lineLow(PIN_FRONT) && !lineLow(PIN_SIDE)) screenPressed();
      break;
    case W_MOTION: wakesMotion++; lastWake = "motion"; guardWokenByMotion(); break;
    case W_PLUG: wakesPlug++; lastWake = "plugged in"; screenPressed(); break;
    case W_ALARM: wakesAlarm++; lastWake = "alarm"; break;
    default: lastWake = "error"; break;
  }
}

// Wi-Fi off (asked of the network task, which does it between two pieces of work), then sleep.
static void goRest(bool guard) {
  netRadio(false);
  uint32_t t0 = millis();
  while (!netRadioIsOff() && millis() - t0 < 4000) delay(10);
  if (!netRadioIsOff()) { netRadio(true); lastBlock = "Wi-Fi did not stop"; return; }
  Lock l;
  // A command may have lit the display or started a cue while the network
  // task was finishing its last signed exchange before radio shutdown.
  if (!screenIsDark() || messageShowing() || toneActive() || doorKeepsAwake()) {
    netRadio(true);
    return;
  }
  writeRec(mode == M_WINDOW ? bl::WAKE : curState, false);   // close the awake stretch
  testNow = false;
  prepare(guard);
  Wake w = sleepOnce(guard);
  handleWake(w, guard);
  curState = awakeState();
}

// A timed wake: back to sleep once Wi-Fi had its 20 seconds (or never came), unless something needs the
// stick awake: a press, the motion chip, USB, the alarm, or work that isn't finished.
static void windowLoop() {
  uint32_t el = millis() - windowStart;
  if (wifiUp() && !wifiUpAt) wifiUpAt = millis();
  if (windowGuard && lineLow(PIN_PM1_IRQ)) {
    Lock l;
    uint8_t g, s;
    pm1Why(&g, &s);
    M5.Power.M5pm1.clearIRQStatus();
    bmiR(0x1C);
    if (s & 0x01) { wakeFully(true); wakesPlug++; lastWake = "plugged in"; return; }
    if (!lineLow(PIN_FRONT) && !lineLow(PIN_SIDE)) { wakeFully(true); wakesMotion++; lastWake = "motion"; guardWokenByMotion(); return; }
  }
  bool pressed = sinceLastPress() < el;
  if (pressed || (!onBattery() && !testActive()) || nextWakeS() == 0 || btrOn()) {
    Lock l;
    wakeFully(windowGuard);
    if (pressed) screenPressed();
    lastWake += pressed ? ", then a press" : ", then awake";
    return;
  }
  if (doorDownloading() && el < 300000) return;   // an update coming through the door: up to 5 minutes
  bool workLeft = notesBusy(false) || (wifiUpAt && (notesWaiting() > 0 || guardUnsent() > 0 || doorKeepsAwake()) && el < WINDOW_MAX_MS - 5000);
  bool done = (wifiUpAt && millis() - wifiUpAt >= WINDOW_MS && !workLeft) || (!wifiUpAt && el > JOIN_GIVEUP_MS) || el > WINDOW_MAX_MS;
  if (!done) return;
  bool guard = false;
  const char *why = restBlock(&guard);
  if (*why && strcmp(why, "dark less than a minute") != 0 && strcmp(why, "screen lit") != 0) {   // something started meanwhile
    Lock l;
    wakeFully(windowGuard);
    lastBlock = why;
    return;
  }
  if (guard != windowGuard) { Lock l; wakeFully(windowGuard); return; }   // the door alarm changed: start over
  goRest(windowGuard);
}


// What drives it (the stick's schematic, sheet 2, "STATUS_LED"): green LED1 from the always-on 3.3 V through
// 1 kOhm, switched by a small transistor whose gate is the power chip's pin LED_EN (net PY_STATUS_LED). The
// charger (LGS4056) has no light of its own: its "charging" output only reaches the power chip (PYG0). The
// program sets LED_EN through the power chip's PWR_CFG register (0x06) bit 4, "LED_EN default level".
// Wanted: off unplugged; flashing (half a second on, half off) while charging; solid when plugged in and
// full. "Charging" is the smoothed reading (stick.ino: the charger said so in the last 30 s), so the light
// doesn't flicker between flashing and solid near full. Asleep it stays as it was (unplugged = off).
static int ledReg = -1;           // PWR_CFG as last read (for GET /state)
static uint8_t ledWant = 255;     // 0 off, 1 on, 2 flashing (what the program asks for)
static uint8_t ledForce = 0;      // test only: hold the light off (0), on (1) or flashing (2) for a while,
static uint32_t ledForceUntil = 0; 
void powerLedTest(int mode, int seconds) {
  ledForce = mode < 0 ? 0 : mode > 2 ? 2 : mode;
  ledForceUntil = seconds > 0 ? (millis() + (uint32_t)seconds * 1000UL) | 1 : 0;
}
// The light is on when LED_EN is HIGH (PWR_CFG bit 4 = 1), as the schematic and the power chip's manual say;
// the chip starts with it high, so the light is on from power-up until this program turns it off.
// What went wrong for half a day (2026-12-01): this code talked to the power chip at 400 kHz. The chip
// answers at 100 kHz only (its I2C_CFG speed bit is off), so every read came back as 0 and every write was
// lost, silently: the light never obeyed, and "PWR_CFG reads 0" was no reading at all (the real value has

// of the on/off sense, made on that fake reading, was wrong and is undone. Now it goes through M5Unified's
// own power chip class (100 kHz; it changes the one bit only after a good read, so a failed read can
// never clear the supply bits), and what /state shows is read back for real (-1 = the read failed).
static bool ledIs = false, ledKnown = false;
static uint32_t ledSetAt = 0;
static void ledSet(bool on) {
  uint32_t now = millis();
  if (ledKnown && ledIs == on && now - ledSetAt < 10000) return;   // as asked already; said again every 10 s
  bool ok = M5.Power.M5pm1.setLedEnLevel(on);
  uint8_t v = 0;
  ledReg = M5.In_I2C.readRegister(PM1, 0x06, &v, 1, 100000) ? v : -1;
  if (ok) { ledIs = on; ledKnown = true; ledSetAt = now; }
}
static void ledLoop() {
  static uint32_t last = 0;
  uint32_t now = millis();
  if (now - last < 250) return;
  last = now;
  // how much of the last half-minute the charger was putting current in (its line flickers when nearly full:
  // topping off counts as full). Flashing above 70 %, solid below 50 %, as it was in between.
  static float duty = 0;
  duty += (((gPower.plugged && gPower.chargePin) ? 1.0f : 0.0f) - duty) * 0.01f;
  static bool charging = false;
  if (duty > 0.7f) charging = true;
  else if (duty < 0.5f) charging = false;
  uint8_t want = !gPower.plugged ? 0 : charging ? 2 : 1;
  if (ledForceUntil && (int32_t)(now - ledForceUntil) < 0) want = ledForce;   // test only: POST /power led=
  else ledForceUntil = 0;
  ledWant = want;
  Lock l;
  if (want == 2) ledSet((now / 500) % 2);
  else ledSet(want == 1);
}

// ------------------------------------------------------------------ the main loop's call (not holding the lock)
void powerLoop() {
  loadPpm();
  logLoop();
  ledLoop();
  if (mode == M_WINDOW) { windowLoop(); return; }
  bool guard = false;
  const char *why = restBlock(&guard);
  lastBlock = why;
  if (*why) return;
  goRest(guard);
}

bool powerResting() { return mode == M_WINDOW; }

// ------------------------------------------------------------------ test-only calls (POST /power)
String powerChainTest(int lsb, int ms, int acc, int psave, int off, int map, bool doSleep, int latch) {
  if (ms <= 0 || ms > 10000) ms = 3000;
  Lock l;
  int kAcc = tAcc, kPs = tPsave, kOff = tOff;
  if (acc >= 0) tAcc = acc;
  if (psave >= 0) tPsave = psave;
  if (off >= 0 && off <= 12) tOff = off;
  int keep = testMotionLsb;
  testMotionLsb = lsb < 0 ? -1 : lsb > 2047 ? 2047 : lsb;
  bool okImu = imuAnyMotion(G.sens);
  testMotionLsb = keep;
  uint8_t feat[4] = {0};
  bmiW(0x2F, 1);
  M5.In_I2C.readRegister(BMI, 0x30 + 0x0C, feat, 4, I2C_HZ);
  bmiW(0x2F, 0);
  if (latch >= 0) bmiW(0x55, latch);   // 0: INT1 pulses instead of staying low until read
  if (map >= 0) bmiW(0x58, map);   // e.g. 0x04: "data ready" on INT1 too (pulses 50 times a second): tests the wires
  bool okPm = pm1Arm(true);
  int16_t a0[3] = {0}, a1[3] = {0};
  M5.In_I2C.readRegister(BMI, 0x0C, (uint8_t *)a0, 6, I2C_HZ);
  int n = 0, g13Low = 0, pyg4Low = 0, st0Any = 0, pmGpio = 0, pmSys = 0;
  uint8_t lastSt0 = 0, internal = bmiR(0x21), err = bmiR(0x02), io1 = bmiR(0x53), map1 = bmiR(0x56), conf = bmiR(0x40), pctl = bmiR(0x7D);
  uint32_t t0 = millis();
  while ((int)(millis() - t0) < ms) {
    n++;
    if (lineLow(PIN_PM1_IRQ)) g13Low++;
    uint8_t bits = 0;
    if (M5.Power.M5pm1.getGPIOInputBits(&bits) && !(bits & 0x10)) pyg4Low++;
    uint8_t g, sy;
    pm1Why(&g, &sy);
    pmGpio |= g;
    pmSys |= sy;
    uint8_t st0 = bmiR(0x1C);   // reading it lets go of the latch
    if (map >= 0) bmiR(0x1D);   // (and the data-ready one)
    if (st0) { st0Any++; lastSt0 = st0; }
    delay(50);
  }
  // sleep=1: then light sleep up to 5 s with the alert line (G13) as the only pin that wakes it, and the
  // timer: shows a pin really wakes the chip (the buttons use the same way)
  String slept = "null";
  if (doSleep) {
    M5.Power.M5pm1.clearIRQStatus();
    bmiR(0x1C);
    bmiR(0x1D);
    bool lowBefore = lineLow(PIN_PM1_IRQ);
    gpio_wakeup_enable(PIN_PM1_IRQ, GPIO_INTR_LOW_LEVEL);
    esp_sleep_enable_gpio_wakeup();
    esp_sleep_enable_timer_wakeup(5000000ULL);
    int64_t s0 = esp_timer_get_time();
    esp_err_t e = esp_light_sleep_start();
    int64_t s1 = esp_timer_get_time();
    gpio_wakeup_disable(PIN_PM1_IRQ);
    esp_sleep_disable_wakeup_source(ESP_SLEEP_WAKEUP_ALL);
    esp_sleep_wakeup_cause_t c = esp_sleep_get_wakeup_cause();
    slept = String("{\"err\":") + (int)e + ",\"ms\":" + (long)((s1 - s0) / 1000) + ",\"cause\":\"" +
            (c == ESP_SLEEP_WAKEUP_GPIO ? "pin" : c == ESP_SLEEP_WAKEUP_TIMER ? "timer" : "other") + "\",\"line_low_before\":" +
            (lowBefore ? "true" : "false") + "}";
  }
  M5.In_I2C.readRegister(BMI, 0x0C, (uint8_t *)a1, 6, I2C_HZ);
  uint8_t page[16] = {0};
  bmiW(0x7C, 0x00);
  delay(1);
  bmiW(0x2F, 1);
  M5.In_I2C.readRegister(BMI, 0x30, page, 16, I2C_HZ);
  bmiW(0x2F, 0);
  pm1Disarm();
  imuRestore();
  tAcc = kAcc; tPsave = kPs; tOff = kOff;
  char pg[50];
  for (int i = 0; i < 16; i++) snprintf(pg + i * 3, 4, "%02x ", page[i]);
  char b[900];
  snprintf(b, sizeof b,
           "{\"imu_ok\":%s,\"pm1_ok\":%s,\"feature\":\"%02x %02x %02x %02x\",\"internal_status\":%u,\"err\":%u,\"int1_io\":%u,"
           "\"int1_map\":%u,\"acc_conf\":%u,\"pwr_ctrl\":%u,\"samples\":%d,\"motion_status_seen\":%d,\"last_status\":%u,"
           "\"pyg4_low\":%d,\"pm1_gpio_irq\":%d,\"pm1_sys_irq\":%d,\"g13_low\":%d,\"page1\":\"%s\",\"acc_before\":[%d,%d,%d],"
           "\"acc_after\":[%d,%d,%d],\"sleep\":%s}",
           okImu ? "true" : "false", okPm ? "true" : "false", feat[0], feat[1], feat[2], feat[3], internal, err, io1, map1, conf, pctl,
           n, st0Any, lastSt0, pyg4Low, pmGpio, pmSys, g13Low, pg, a0[0], a0[1], a0[2], a1[0], a1[1], a1[2], slept.c_str());
  return b;
}

String powerTest(int rest, int wakeS, int motionLsb, bool now) {
  if (rest == 1) { testRest = true; testUntil = millis() + 2 * 3600000UL; }
  if (rest == 0) testRest = false;
  if (wakeS >= 0) testWakeS = wakeS == 0 ? 0 : (wakeS < 30 ? 30 : wakeS > 900 ? 900 : wakeS);
  if (motionLsb >= -1) testMotionLsb = motionLsb > 2047 ? 2047 : motionLsb;
  if (now) testNow = true;
  return powerJson();
}

static int ledRegForJson() { return ledReg; }
String powerJson() {
  char b[640];
  bool g;
  const char *why = mode == M_WINDOW ? "" : restBlock(&g);
  snprintf(b, sizeof b,
           "{\"mode\":\"%s\",\"may_rest\":%s,\"not_resting_because\":\"%s\",\"sleeps\":%lu,\"slept_s\":%lu,\"last_sleep_s\":%lu,"
           "\"last_wake\":\"%s\",\"last_wake_ago_s\":%ld,\"wakes\":{\"timer\":%lu,\"button\":%lu,\"motion\":%lu,\"plugged\":%lu,\"alarm\":%lu},"
           "\"last_error\":\"%s\",\"clock_error_at_last_wake_ms\":%ld,\"clock_error_age_s\":%ld,"
           "\"test\":{\"rest_when_plugged\":%s,\"wake_s\":%lu,\"motion_lsb\":%d},\"wake_every_s\":%lu,"
           "\"clock_correction_ppm\":%.0f,\"light\":{\"want\":\"%s\",\"pwr_cfg\":%d}}",
           mode == M_WINDOW ? (windowGuard ? "timed wake (door alarm)" : "timed wake") : "awake", *why ? "false" : "true", why,
           (unsigned long)sleeps, (unsigned long)(sleptMs / 1000), (unsigned long)(lastSleepMs / 1000), lastWake.c_str(),
           lastWakeAt ? (long)((millis() - lastWakeAt) / 1000) : -1L, (unsigned long)wakesTimer, (unsigned long)wakesButton,
           (unsigned long)wakesMotion, (unsigned long)wakesPlug, (unsigned long)wakesAlarm, lastErr.c_str(), (long)lastDriftMs,
           lastDriftAt ? (long)((millis() - lastDriftAt) / 1000) : -1L, testActive() ? "true" : "false", (unsigned long)testWakeS,
           testMotionLsb, (unsigned long)WAKE_EVERY_S, clockPpm,
           ledWant == 0 ? "off" : ledWant == 1 ? "on" : ledWant == 2 ? "flashing" : "?", ledRegForJson());
  return b;
}
