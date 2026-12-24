

// program has none of that: the networks are the ones the person kept through the setup page (several: home, the
// gym...), and updates are pulled from the service (tester_service.cpp).
//
//   - The networks kept: names and passwords in the settings store (namespace NVS_NETS), newest first, at most 5
//     (tester_rules.h). The Wi-Fi driver keeps nothing of its own (WiFi.persistent(false)), so Forget really forgets.
//   - Which one to join: a scan, the strongest kept network in range (wifi_pick.h); one that failed is left alone for 2
//     minutes; none in range: each kept network is tried by name too (a hidden one), then a scan again in 30 s.
//   - The clock: internet time (NTP) once joined; else the time in the service's signed answers; the board's clock
//     chip at start and whenever the time arrives. The time zone: the phone's (setup page) or one picked in Settings;
//     none known: UTC.
//   - Resting (power.cpp): Wi-Fi off and on again.
//   - A program pulled from the service starts on trial: it must get a signed answer from the service within 5 minutes
//     or the stick goes back to the program before it by itself (tester_service.cpp decides; checked here).
//
// Everything slow runs in the network task (core 0): joining, the setup page, the service's calls.
#include "config.h"
#include "shared.h"
#include "ui.h"
#include "tester.h"
#include "coach_control.h"
#include "tester_relay.h"
#include "tester_rules.h"
#include "wifi_pick.h"
#include "tz_table.h"
#include <M5Unified.h>
#include <WiFi.h>
#include <Preferences.h>
#include <esp_sntp.h>
#include <esp_mac.h>
#include <esp_ota_ops.h>
#include <sys/time.h>

void portalNetWork();          // tester_portal.cpp: the setup network, its page (network task)
bool portalActive();           // the setup network is on (the join steps wait meanwhile)
void testerTrialWork();        // tester_service.cpp: a pulled program on trial (network task)

volatile bool gRtcFound = false;
volatile bool gRtcTimeUsed = false;
volatile uint8_t gTimeSource = TIME_NONE;
volatile uint32_t gTimeSetMs = 0;
// power.cpp: the clock just after a wake, measured against the next internet time (the drift while asleep)
volatile int64_t gWakeClockUs = 0, gWakeTimerUs = 0;
volatile int32_t gDriftMs = 0;
volatile uint32_t gDriftAtMs = 0;
volatile bool gDriftNew = false;
static volatile bool timeArrived = false;   // a time just arrived: written to the clock chip
static bool sntpStarted = false;
static String nameOfStick;                  // "stick-ab12": the last two bytes of the Wi-Fi address

// ------------------------------------------------------------------ the clock
static void onTimeSync(struct timeval *tv) {
  if (gWakeTimerUs && tv) {
    int64_t now = (int64_t)tv->tv_sec * 1000000LL + tv->tv_usec;
    int64_t trueAtWake = now - (esp_timer_get_time() - gWakeTimerUs);
    gDriftMs = (int32_t)((gWakeClockUs - trueAtWake) / 1000);
    gDriftAtMs = millis();
    if (!gDriftAtMs) gDriftAtMs = 1;
    gDriftNew = true;
    gWakeTimerUs = 0;
  }
  gTimeKnown = true;
  gTimeSource = TIME_INTERNET;
  gTimeSetMs = millis();
  timeArrived = true;
}

bool timeFromOutside(int64_t epoch, uint8_t source, const char **why) {   // the test page only (POST /time)
  if (epoch < 1767225600LL || epoch > 4102444800LL) { *why = "not a believable time"; return false; }
  if (gTimeKnown && millis() - gTimeSetMs < 86400000UL) { *why = "the stick's own time is fresh: kept"; return false; }
  struct timeval tv = {(time_t)epoch, 0};
  settimeofday(&tv, nullptr);
  gTimeKnown = true;
  gTimeSource = source;
  gTimeSetMs = millis();
  timeArrived = true;
  *why = "set";
  return true;
}

// The time in a signed answer of the service (seconds since 1970, and how long the call took): taken when the stick has
// none, or when it is 3 s or more off and the internet's clocks have not set it lately. Network task.
bool testerTimeFromService(int64_t serverSeconds, uint32_t rttMs) {
  if (serverSeconds < 1767225600LL || serverSeconds > 4102444800LL) return false;
  int64_t ms = serverSeconds * 1000 + 500 + rttMs / 2;   // its clock read somewhere in its second, halfway back
  struct timeval cur;
  gettimeofday(&cur, nullptr);
  int64_t own = (int64_t)cur.tv_sec * 1000 + cur.tv_usec / 1000;
  int64_t off = own - ms;
  if (off < 0) off = -off;
  bool freshNtp = gTimeSource == TIME_INTERNET && millis() - gTimeSetMs < 6UL * 3600 * 1000;
  if (gTimeKnown && (off < 3000 || (freshNtp && off < 60000))) return false;
  struct timeval tv = {(time_t)(ms / 1000), (suseconds_t)((ms % 1000) * 1000)};
  settimeofday(&tv, nullptr);
  gTimeKnown = true;
  gTimeSource = TIME_DOOR;   // "from the service" (the door's place in the list: the same kind of time)
  gTimeSetMs = millis();
  timeArrived = true;
  return true;
}

void timeForget() {
  struct timeval tv = {0, 0};
  settimeofday(&tv, nullptr);
  gTimeKnown = false;
  gTimeSource = TIME_NONE;
  gTimeSetMs = 0;
}

// No zone known yet: UTC (the clock says so on its screen).
void applyTimeZone() {
  const char *rule = S.tz[0] ? tr::zoneRule(S.tz) : nullptr;
  setenv("TZ", rule ? rule : "UTC0", 1);
  tzset();
}

static int64_t daysFromCivil(int y, unsigned m, unsigned d) {
  y -= m <= 2;
  const int era = (y >= 0 ? y : y - 399) / 400;
  const unsigned yoe = (unsigned)(y - era * 400);
  const unsigned doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
  const unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
  return (int64_t)era * 146097 + (int64_t)doe - 719468;
}

// Main loop: the clock chip read once at start; every time that arrives is written to it.
void timeLoop() {
  static bool readOnce = false;
  if (!readOnce) {
    readOnce = true;
    gRtcFound = M5.Rtc.isEnabled();
    if (M5.Rtc.isEnabled() && !M5.Rtc.getVoltLow()) {
      auto dt = M5.Rtc.getDateTime();
      if (dt.date.year >= 2026 && dt.date.year < 2100 && dt.date.month >= 1 && dt.date.month <= 12) {
        int64_t days = daysFromCivil(dt.date.year, dt.date.month, dt.date.date);
        struct timeval tv = {(time_t)(days * 86400 + dt.time.hours * 3600 + dt.time.minutes * 60 + dt.time.seconds), 0};
        settimeofday(&tv, nullptr);
        gTimeKnown = true;
        gRtcTimeUsed = true;
        gTimeSource = TIME_CHIP;
        gTimeSetMs = millis();
      }
    }
  }
  if (timeArrived) {
    timeArrived = false;
    if (M5.Rtc.isEnabled()) {
      time_t t = nowT();
      struct tm g;
      gmtime_r(&t, &g);
      M5.Rtc.setDateTime(&g);
    }
  }
}

// ------------------------------------------------------------------ the time zone
static Preferences zp;   // NVS_SETTINGS: "tzname", the zone's name as the service is told it
static String zoneName;
static SemaphoreHandle_t zMx = nullptr;
String testerZoneName() {
  if (zMx) xSemaphoreTake(zMx, portMAX_DELAY);
  String z = zoneName;
  if (zMx) xSemaphoreGive(zMx);
  return z;
}
bool testerZoneKnown() { Lock l; return S.tz[0] != 0; }
// A zone of tz_table.h (the stick's own clock rule) and the name the service is told (the phone's own name for it, or
// the same). Any task: the settings under the lock.
void testerSetZone(const char *tableName, const char *serviceName) {
  {
    Lock l;
    if (tableName && tr::zoneRule(tableName)) {
      strncpy(S.tz, tableName, sizeof S.tz - 1);
      S.tz[sizeof S.tz - 1] = 0;
    } else S.tz[0] = 0;
    saveSettings();
    applyTimeZone();
  }
  String n = serviceName && tr::zoneNameOk(serviceName) ? String(serviceName) : String(S.tz);
  if (zMx) xSemaphoreTake(zMx, portMAX_DELAY);
  zoneName = n;
  zp.putString("tzname", n);
  if (zMx) xSemaphoreGive(zMx);
}

// ------------------------------------------------------------------ the networks kept
static Preferences np;
static SemaphoreHandle_t nMx = nullptr;
struct NLock { NLock() { xSemaphoreTake(nMx, portMAX_DELAY); } ~NLock() { xSemaphoreGive(nMx); } };
static std::vector<tr::Net> nets;              // newest (or last joined) first
static std::vector<uint32_t> failedAt;         // beside nets: when joining it last failed (0 = not lately)

static void netsLoad() {
  nets.clear();
  int n = np.getUChar("n", 0);
  for (int i = 0; i < n && i < tr::NETS_MAX; i++) {
    char ks[4], kp[4];
    snprintf(ks, sizeof ks, "s%d", i);
    snprintf(kp, sizeof kp, "p%d", i);
    String s = np.getString(ks, ""), p = np.getString(kp, "");
    if (s.length() && tr::checkNet(s.c_str(), p.c_str()).empty()) nets.push_back({s.c_str(), p.c_str()});
  }
  failedAt.assign(nets.size(), 0);
}
static void netsSave() {   // holding nMx
  for (int i = 0; i < tr::NETS_MAX; i++) {
    char ks[4], kp[4];
    snprintf(ks, sizeof ks, "s%d", i);
    snprintf(kp, sizeof kp, "p%d", i);
    if (i < (int)nets.size()) { np.putString(ks, nets[i].name.c_str()); np.putString(kp, nets[i].pass.c_str()); }
    else { np.remove(ks); np.remove(kp); }
  }
  np.putUChar("n", nets.size());
}
// The setup page's Save, after the network joined (tester_portal.cpp). "" = kept.
String netsKeep(const String &name, const String &pass) {
  NLock l;
  std::string dropped;
  std::string why = tr::addNet(nets, name.c_str(), pass.c_str(), &dropped);
  if (!why.empty()) return why.c_str();
  failedAt.assign(nets.size(), 0);
  netsSave();
  return "";
}
std::vector<KeptNet> netsKept() {
  NLock l;
  std::vector<KeptNet> v;
  for (auto &n : nets) v.push_back({n.name.c_str()});
  return v;
}
int netsCount() { NLock l; return nets.size(); }
static volatile bool forgetJoined = false;
bool netForgetKept(const String &name) {
  NLock l;
  if (!tr::forgetNet(nets, name.c_str())) return false;
  failedAt.assign(nets.size(), 0);
  netsSave();
  if (WiFi.status() == WL_CONNECTED && WiFi.SSID() == name) forgetJoined = true;   // the network task leaves it
  return true;
}

// ------------------------------------------------------------------ joining
enum JoinStep : uint8_t { J_IDLE, J_SCANNING, J_JOINING, J_UP };
static JoinStep step = J_IDLE;
static uint32_t nextScanAt = 0, scanStart = 0, joinStart = 0;
static String joining, joinedName, lastWhy;
static std::vector<String> tryByName;          // none seen in the scan: kept networks tried by name (hidden ones)
static uint32_t connId = 0;
uint32_t netConnId() { return connId; }

bool wifiUp() { return step == J_UP && WiFi.status() == WL_CONNECTED; }
String wifiName() { return WiFi.status() == WL_CONNECTED ? WiFi.SSID() : String(); }
int wifiSignal() { return WiFi.status() == WL_CONNECTED ? WiFi.RSSI() : 0; }
String stickAddress() { return WiFi.status() == WL_CONNECTED ? WiFi.localIP().toString() : String(); }
String stickName() { return nameOfStick; }
bool onHomeWifi() { return false; }   // a tester's stick has no "home" (shared.h's question has one answer here)

static void startJoin(const String &name) {
  String pass;
  {
    NLock l;
    for (auto &n : nets) if (n.name == name.c_str()) pass = n.pass.c_str();
  }
  WiFi.begin(name.c_str(), pass.length() ? pass.c_str() : nullptr);
  joining = name;
  joinStart = millis();
  step = J_JOINING;
}
static void markFailed(const String &name) {
  NLock l;
  for (size_t i = 0; i < nets.size(); i++) if (nets[i].name == name.c_str()) failedAt[i] = millis() ? millis() : 1;
}
static void joinedOk(const String &name) {
  NLock l;
  tr::joinedNet(nets, name.c_str());
  failedAt.assign(nets.size(), 0);
  netsSave();
}

static void joinLoop() {
  if (forgetJoined) {
    forgetJoined = false;
    WiFi.disconnect();
    step = J_IDLE;
    nextScanAt = millis() + 500;
  }
  wl_status_t ws = WiFi.status();
  if (step == J_UP) {
    if (ws != WL_CONNECTED) { step = J_IDLE; nextScanAt = millis() + 2000; lastWhy = "lost " + joinedName; }
    return;
  }
  if (ws == WL_CONNECTED && step != J_SCANNING) {   // joined (the setup page's Save leaves it joined, too)
    joinedName = WiFi.SSID();
    step = J_UP;
    joinedOk(joinedName);
    lastWhy = "";
    return;
  }
  if (step == J_JOINING) {
    if (millis() - joinStart > 15000 || ws == WL_CONNECT_FAILED || ws == WL_NO_SSID_AVAIL) {
      markFailed(joining);
      lastWhy = "could not join " + joining;
      WiFi.disconnect();
      step = J_IDLE;
      nextScanAt = millis() + 500;
    }
    return;
  }
  if (step == J_SCANNING) {
    int n = WiFi.scanComplete();
    if (n == WIFI_SCAN_RUNNING && millis() - scanStart < 15000) return;
    std::vector<wp::Seen> seen;
    for (int i = 0; i < n; i++) {
      wp::Seen s;
      s.name = WiFi.SSID(i).c_str();
      memcpy(s.bssid, WiFi.BSSID(i) ? WiFi.BSSID(i) : (const uint8_t *)"\0\0\0\0\0\0", 6);
      s.rssi = WiFi.RSSI(i);
      seen.push_back(s);
    }
    WiFi.scanDelete();
    std::vector<wp::Known> known;
    {
      NLock l;
      for (size_t i = 0; i < nets.size(); i++) {
        wp::Known k;
        k.name = nets[i].name;
        k.kind = wp::ADDED;
        k.failedAt = failedAt[i];
        known.push_back(k);
      }
    }
    int i = wp::choose(known, seen, millis());
    if (i >= 0) { startJoin(known[i].name.c_str()); return; }
    // none in range: each kept network not failed lately is tried by its name (it may be hidden), then a scan again
    tryByName.clear();
    for (auto &k : known) if (!wp::recentlyFailed(k, millis())) tryByName.push_back(k.name.c_str());
    lastWhy = known.empty() ? "no network kept" : "no kept network in range";
    step = J_IDLE;
    nextScanAt = millis() + 30000;
  }
  if (step == J_IDLE) {
    if (tryByName.size()) {
      String n = tryByName.back();
      tryByName.pop_back();
      startJoin(n);
      return;
    }
    if ((int32_t)(millis() - nextScanAt) < 0 || !netsCount()) return;
    WiFi.scanNetworks(true, false, false, 120);
    scanStart = millis();
    step = J_SCANNING;
  }
}

// ------------------------------------------------------------------ Wi-Fi off and on (power.cpp)
static volatile bool wantRadioOff = false, radioIsOff = false, kickSntp = false;
void netRadio(bool on) { wantRadioOff = !on; }
bool netRadioIsOff() { return radioIsOff; }

static uint32_t pausedAt, relayOnlyAt;
static bool paused, relayOnly, pauseStanding, relayStanding;
void netCoachWifi(bool on, bool standing) {
  relayOnly = !on;
  relayOnlyAt = millis();
  relayStanding = standing;
}
void netRestartWifi(bool standing) { pausedAt = millis(); paused = true; pauseStanding = standing; }
static void applyRadio() {
  if (paused && (portalActive() || !coach::radioHold(millis(), pausedAt, pauseStanding, coachSeconds(), 15000))) paused = false;
  if (relayOnly && (!relayReady() || portalActive() ||
                    !coach::radioHold(millis(), relayOnlyAt, relayStanding, coachSeconds(), 300000))) relayOnly = false;
  bool off = wantRadioOff || paused || relayOnly;
  if (off == radioIsOff) return;
  if (off) {
    if (step == J_SCANNING) WiFi.scanDelete();
    WiFi.disconnect(true);
    WiFi.mode(WIFI_OFF);
    step = J_IDLE;
    radioIsOff = true;
  } else {
    WiFi.mode(WIFI_STA);
    WiFi.setHostname(nameOfStick.c_str());
    WiFi.setAutoReconnect(false);   // the join steps above do it, with every kept network
    radioIsOff = false;
    step = J_IDLE;
    nextScanAt = millis();
    tryByName.clear();
    {
      NLock l;   // the network that worked last is tried at once, by name (no scan first: a short wake)
      if (nets.size()) tryByName.push_back(nets[0].name.c_str());
    }
    kickSntp = true;
  }
}

// ------------------------------------------------------------------ the network task
static void netTask(void *) {
  bool wasUp = false, hadPhone = false;
  for (;;) {
    relayWork();
    applyRadio();
    if (radioIsOff && !relayOnly) { wasUp = false; vTaskDelay(pdMS_TO_TICKS(50)); continue; }
    bool wasPortal = portalActive();
    portalNetWork();
    if (wasPortal && !portalActive()) {
      step = J_IDLE;
      wasUp = false;
      testerTransportChanged();
    }
    if (!radioIsOff && !portalActive()) joinLoop();
    bool up = wifiUp();
    if (up && !wasUp) {
      connId++;
      if (!connId) connId = 1;
      // A button or timer wake should collect queued work on this connection.
      testerTransportChanged();
      if (kickSntp && sntpStarted) { kickSntp = false; sntp_restart(); }
    }
    wasUp = up;
    if (up && !sntpStarted) {
      sntpStarted = true;
      sntp_set_time_sync_notification_cb(onTimeSync);
      configTzTime(S.tz[0] && tr::zoneRule(S.tz) ? tr::zoneRule(S.tz) : "UTC0", "pool.ntp.org", "time.google.com",
                   "time.cloudflare.com");
    }
    testerTrialWork();
    bool phone = relayReady();
    if (phone != hadPhone) {
      hadPhone = phone;
      connId++;
      if (!connId) connId = 1;
      testerTransportChanged();
    }
    if ((up || phone) && !portalActive()) testerNetWork();
    vTaskDelay(pdMS_TO_TICKS(20));
  }
}

void netBegin() {
  nMx = xSemaphoreCreateMutex();
  zMx = xSemaphoreCreateMutex();
  np.begin(NVS_NETS, false);
  zp.begin(NVS_SETTINGS, false);
  zoneName = zp.getString("tzname", "");
  netsLoad();
  uint8_t mac[6] = {0};
  esp_read_mac(mac, ESP_MAC_WIFI_STA);
  char n[24];
  snprintf(n, sizeof n, "stick-%02x%02x", mac[4], mac[5]);
  nameOfStick = n;
  WiFi.persistent(false);   // the driver keeps nothing of its own: only NVS_NETS holds the networks
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(nameOfStick.c_str());
  WiFi.setAutoReconnect(false);
  WiFi.setScanActiveMinTime(40);
  {
    NLock l;
    if (nets.size()) tryByName.push_back(nets[0].name.c_str());   // the last that worked, at once
  }
  // Core 0 with the Wi-Fi driver; 16 KB of stack (a secure connection's handshake needs several KB on its own).
  xTaskCreatePinnedToCore(netTask, "net", 16384, nullptr, 2, nullptr, 0);
}

static String jsonEsc(const String &s) {
  String o;
  for (size_t i = 0; i < s.length(); i++) {
    char c = s[i];
    if (c == '"' || c == '\\') { o += '\\'; o += c; }
    else if ((unsigned char)c < 0x20) o += ' ';
    else o += c;
  }
  return o;
}

String netStateJson() {   // names only, never a password
  String s = "{\"up\":" + String(wifiUp() ? "true" : "false") + ",\"name\":\"" + jsonEsc(wifiName()) + "\",\"rssi\":" +
             String(wifiSignal()) + ",\"address\":\"" + stickAddress() + "\",\"radio_off\":" +
             (radioIsOff ? "true" : "false") + ",\"setup\":" + (setupOn() ? "true" : "false") + ",\"why\":\"" +
             jsonEsc(lastWhy) + "\",\"conn\":" + String(connId) + ",\"kept\":[";
  auto k = netsKept();
  for (size_t i = 0; i < k.size(); i++) s += String(i ? "," : "") + "\"" + jsonEsc(k[i].name) + "\"";
  s += "],\"zone\":\"" + jsonEsc(testerZoneName()) + "\",\"tz\":\"" + jsonEsc(String(S.tz)) + "\"}";
  return s;
}
