// tester_service.cpp: the testers' program (WB_TESTER) and the service (SERVICE_URL, config.h), on any network: there

// (tester_net.cpp calls testerNetWork), one call at a time, except the getters, pairBegin/pairEnd/pairForget (main
// loop) and doorMainLoop (the main loop, holding the lock: what the stick is doing, so an update is pulled only when
// it is idle).
//
//   Pairing (as proof 4, stick-pair/): POST /pair/start {"stick": the chip id, "proof": 64 random hex, "tz": the time
//     zone's name}, a QR of the link it answers, POST /pair/poll every 3 s; "paired" gives the stick's id and its own
//     key, kept in the settings store (NVS_PAIR) and nowhere else: never on the screen, never in a log, never sent.
//   Every later call is signed with that key (tester_rules.h signCall): X-Stick, X-Time, X-Sign = HMAC-SHA256 over
//     X-Time + "\n" + the raw body (a POST) or the path with its query (a GET); https with the certificate checked
//     against the core's built-in roots (never setInsecure); User-Agent WorkoutBuddyStick/<version>. The service signs
//     its answer back (X-Time, X-Reply-Sign: tied to that very call); an answer not signed so is never used, and the
//     stick takes its time from one that is (tester_net.cpp testerTimeFromService).
//   Lift: GET /stick/lift/plan and /stick/lift/profiles stand in for service's /lift/plan and /lift/profiles

//     POST /stick/lift/up?n=N, oldest first, and is marked sent only when the answer gives back its size and SHA-256
//     (then lift.cpp frees sent ones but the newest three). Recordings made before pairing wait for it.
//   Updates: GET /stick/update?v=<version>&tz=<zone> now and then (at the start, every 3 hours, Settings > Check for
//     update); an offer (version, size, SHA-256) signed with THIS stick's key (tester_rules.h judgeOffer); the program
//     fetched in pieces of 32 KB, each answer signed, the whole SHA-256 checked before the slot is switched; the new
//     program starts on trial and goes back by itself if it gets no signed answer within 5 minutes.
#include "config.h"
#include "shared.h"
#include "ui.h"
#include "screen.h"
#include "power.h"
#include "sound_gen.h"
#include <atomic>
#include "update_screen.h"
#include "sys_screens.h"
#include "lift.h"
#include "lift_plan.h"
#include "fsx.h"
#include "tester.h"
#include "tester_relay.h"
#include "relay_frame.h"
#include "tester_rules.h"
#include "json_mini.h"
#include "coach_control.h"
#include <WiFi.h>
#include <NetworkClientSecure.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <esp_ota_ops.h>
#include <esp_heap_caps.h>
#include <esp_random.h>
#include <esp_mac.h>
#include <esp_task_wdt.h>

#define USER_AGENT "WorkoutBuddyStick/" WB_VERSION

extern "C" const char WB_TESTER_MARK[] __attribute__((used)) = "WBTESTER:" WB_VERSION ":" WB_FLAVOUR ";";
static const char* volatile wbMarkRef = nullptr;

// A program pulled from the service starts unconfirmed: the core must not confirm it by itself at start (a C

extern "C" bool verifyRollbackLater() { return true; }

static const uint32_t CHECK_EVERY_MS = 3UL * 3600 * 1000;   // update checks
static const uint32_t LIFT_RETRY_MS = 120000;               // an upload that failed is tried again after this
static const uint32_t LIFT_WAIT_MS = 1800000;               // ... or this, when the service said "too many today"
static const uint32_t IDLE_CLOSE_MS = 15000;                // the secure connection closed after this without calls
static const uint32_t TRIAL_MS = 300000;                    // a pulled program: a signed answer within 5 minutes
static const int PAIR_POLL_MS = 3000;

volatile int gLiftAskingFor = 0;   // lift.cpp's and app_lift.cpp's: the recording not to send yet (0: none)

// ------------------------------------------------------------------ the pairing kept (NVS_PAIR)
static Preferences pp;
static SemaphoreHandle_t kMx = nullptr;
struct KLock { KLock() { xSemaphoreTake(kMx, portMAX_DELAY); } ~KLock() { xSemaphoreGive(kMx); } };
static String pid, pwho;             // the stick's id at the service, the masked account
static uint8_t pkey[32];             // the key's 32 bytes (kept as 64 hex in NVS)
static bool pkeyOk = false;
static String chipId;                // this chip's Wi-Fi address, 12 hex (the service's "stick" at pairing)

bool paired() { KLock l; return pkeyOk && pid.length(); }
String pairedWho() { KLock l; return pkeyOk ? pwho : String(); }
static bool keyCopy(uint8_t out[32], String &id) {
  KLock l;
  if (!pkeyOk || !pid.length()) return false;
  memcpy(out, pkey, 32);
  id = pid;
  return true;
}
static void keep(const String &id, const String &keyHex, const String &who) {
  KLock l;
  pp.putString("id", id);
  pp.putString("key", keyHex);
  pp.putString("who", who);
  pid = id;
  pwho = who;
  pkeyOk = tr::keyBytes(keyHex.c_str(), pkey);
}
static volatile bool autoRelay = true;
bool relayAuto() { return autoRelay; }
bool relaySetAuto(bool enable) {
  KLock l;
  if (!pp.putBool("autoRelay", enable)) return false;
  autoRelay = enable;
  if (!enable) relayLift(false);
  return true;
}
static volatile bool forgotten = false;   // the network task drops its connection and what it learned
void pairForget() {
  relayEnable(false);
  coachClose();
  KLock l;
  pp.remove("id");
  pp.remove("key");
  pp.remove("who");
  memset(pkey, 0, sizeof pkey);
  pkeyOk = false;
  pid = "";
  pwho = "";
  forgotten = true;
}

// ------------------------------------------------------------------ state shown elsewhere (copied under sMx)
static SemaphoreHandle_t sMx = nullptr;
struct SLock { SLock() { xSemaphoreTake(sMx, portMAX_DELAY); } ~SLock() { xSemaphoreGive(sMx); } };
static String refusal;               // the last refusal by the service, in plain words ("" none)
static uint32_t refusalAt = 0;
static String checkWords;            // Settings > Check for update
static String lastLiftResult, lastError;
static PairView pv;                  // the Pair screen
static uint32_t calls = 0, failures = 0;
static int lastStatus = 0;
static volatile bool serviceUnreachable = false;
static uint32_t directConn, directAt, tryWifiAfter;
bool wifiVerified() {
  return wifiUp() && directConn && directConn == netConnId() && millis() - directAt < 150000;
}
static uint32_t provedAt = 0;        // the last signed answer believed (millis; 0 none since the start)
static void setRefusal(const String &w) { SLock l; refusal = w; refusalAt = millis() ? millis() : 1; }
static void clearRefusal() { SLock l; refusal = ""; }
static void setWords(const String &w) { SLock l; checkWords = w; }
static void setErr(const String &e) { SLock l; lastError = e; }

// ------------------------------------------------------------------ the secure connection
// Keep TLS buffers, including the smaller certificate allocations, out of
// the internal RAM needed by the Bluetooth controller and host task.
static void *tlsCalloc(size_t n, size_t size) {
  void *p = heap_caps_calloc(n, size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  return p ? p : calloc(n, size);
}
static void tlsFree(void *p) { free(p); }
static NetworkClientSecure *tls = nullptr;
static uint32_t lastUseAt = 0;
static NetworkClientSecure &client() {
  if (!tls) {
    mbedtls_platform_set_calloc_free(tlsCalloc, tlsFree);
    tls = new NetworkClientSecure();
    tls->useBuiltinCACertBundle();   // the core's list of root certificates (never setInsecure)
    tls->setHandshakeTimeout(15);
  }
  return *tls;
}
static void closeConn() { if (tls) tls->stop(); }
static HTTPClient &http() { static HTTPClient h; return h; }

// A handshake keeps core 0 busy for 3 to 4.6 s, close to the 5 s its idle watchdog allows: 20 s during a call.
struct LongWatch {
  LongWatch() { set(20000); }
  ~LongWatch() { set(5000); }
  static void set(uint32_t ms) {
    esp_task_wdt_config_t c = {};
    c.timeout_ms = ms;
    c.idle_core_mask = 1 << 0;
    c.trigger_panic = true;
    esp_task_wdt_reconfigure(&c);
  }
};

// ------------------------------------------------------------------ one call
struct Ans {
  int status = 0;                    // HTTP status, or below 0: no answer
  String text;                       // the answer (into == nullptr)
  const uint8_t *data = nullptr;     // the answer in the caller's buffer (into)
  size_t got = 0;
  bool signedOk = false;             // signed by the service for this very call (signed calls only)
  bool timeTaken = false;            // the stick's clock was set from it
};

// One call to the service. `sign`: signed with the stick's key (false only for /pair/start and /pair/poll). `into`: a
// buffer for a binary answer of at most intoMax bytes; else the answer goes to a.text (at most 16 KB). False: no
// answer read (no Wi-Fi, not paired, no connection, an answer too big).
static bool call(const char *method, const String &path, const uint8_t *body, size_t len, const char *ctype, bool sign,
                 Ans &a, uint8_t *into = nullptr, size_t intoMax = 0, uint32_t timeoutMs = 20000,
                 bool phone = false) {
  a = Ans();
  // The regular join loop is paused while the phone is on the setup hotspot.
  bool setupProbe = sign && setupOn() && path.startsWith("/stick/pending?n=");
  bool justJoined = (setupProbe || (!sign && path == "/pair/start" && setupOn())) && WiFi.status() == WL_CONNECTED;
  if (!wifiUp() && !phone && !justJoined) { a.status = -1; return false; }
  uint8_t key[32];
  String id, xt, sig;
  if (sign) {
    if (!keyCopy(key, id)) { a.status = -3; return false; }
    xt = String((long long)(gTimeKnown ? (long long)time(nullptr) : 0LL));
    bool post = strcmp(method, "GET") != 0;
    sig = tr::signCall(key, xt.c_str(), post ? (const void *)body : (const void *)path.c_str(),
                       post ? len : path.length()).c_str();
  }
  LongWatch lw;
  if (phone) {
    String hdr = "{\"path\":\"" + path + "\",\"stick\":\"" + id + "\",\"time\":\"" + xt +
                 "\",\"sig\":\"" + sig + "\"}\n";
    String rxt, rsig;
    uint32_t t0 = millis();
    bool ok = relayRequest(hdr, body, len, max(timeoutMs, (uint32_t)15000), a.status, rxt, rsig, a.text);
    a.got = a.text.length();
    a.signedOk = ok && tr::replyGood(key, sig.c_str(), rxt.c_str(), a.status,
                                     (const uint8_t*)a.text.c_str(), a.got, rsig.c_str());
    memset(key, 0, sizeof key);
    if (!a.signedOk) { a.status = -5; a.text = ""; return false; }
    provedAt = millis() | 1;
    a.timeTaken = testerTimeFromService(atoll(rxt.c_str()), millis() - t0);
    return true;
  }
  HTTPClient &h = http();
  h.setReuse(true);
  h.setConnectTimeout(setupProbe ? 3000 : 10000);
  h.setTimeout(timeoutMs);
  static const char *KEEP[] = {"X-Time", "X-Reply-Sign"};
  uint32_t t0 = millis();
  if (!h.begin(client(), String(SERVICE_URL) + path)) { a.status = -4; memset(key, 0, 32); return false; }
  h.collectHeaders(KEEP, 2);
  h.setUserAgent(USER_AGENT);
  if (path.startsWith("/stick/lift/up?")) h.addHeader("X-Workout-Route", "wifi");
  if (ctype && *ctype) h.addHeader("Content-Type", ctype);
  if (sign) {
    h.addHeader("X-Stick", id);
    h.addHeader("X-Time", xt);
    h.addHeader("X-Sign", sig);
  }
  int code = h.sendRequest(method, (uint8_t *)body, len);
  calls++;
  a.status = code;
  size_t cap = into ? intoMax : 16384;
  uint8_t *buf = into;
  bool own = false, ok = code > 0;
  int size = ok ? h.getSize() : -1;
  if (ok && (size < 0 || (size_t)size > cap)) ok = false;
  if (ok && !buf) {
    buf = (uint8_t *)heap_caps_malloc(size ? size : 1, MALLOC_CAP_SPIRAM);
    own = true;
    if (!buf) ok = false;
  }
  size_t got = 0;
  if (ok) {
    WiFiClient *s = h.getStreamPtr();
    uint32_t last = millis();
    while (got < (size_t)size && millis() - last < timeoutMs) {
      int av = s->available();
      if (av > 0) {
        int n = s->read(buf + got, min((size_t)av, (size_t)size - got));
        if (n > 0) { got += n; last = millis(); }
      } else if (!s->connected()) break;
      else delay(2);
    }
    ok = got == (size_t)size;
  }
  String rxt = ok ? h.header("X-Time") : String(), rsig = ok ? h.header("X-Reply-Sign") : String();
  h.end();
  uint32_t rtt = millis() - t0;
  lastUseAt = millis();
  lastStatus = code;
  if (!ok) {
    if (own && buf) heap_caps_free(buf);
    failures++;
    setErr(code > 0 ? path.substring(0, 24) + ": answer not read (" + String(code) + ")"
                    : path.substring(0, 24) + ": " + HTTPClient::errorToString(code));
    closeConn();
    memset(key, 0, 32);
    if (code > 0) a.status = -5;
    return false;
  }
  a.got = got;
  if (sign) {
    a.signedOk = tr::replyGood(key, sig.c_str(), rxt.c_str(), code, buf, got, rsig.c_str());
    if (a.signedOk) {
      provedAt = millis() ? millis() : 1;
      directAt = millis();
      directConn = netConnId();
      tryWifiAfter = 0;
      a.timeTaken = testerTimeFromService(atoll(rxt.c_str()), rtt);
    }
  }
  memset(key, 0, 32);
  if (into) a.data = buf;
  else {
    a.text = "";
    a.text.concat((const char *)buf, (unsigned int)got);
    heap_caps_free(buf);
  }
  return true;
}

// The service's words for a refusal ({"error": "..."}), made plain and short for the stick's screen.
static String wordsFor(const Ans &a) {
  js::Value v;
  std::string e;
  if (a.text.length() && js::parse(a.text.c_str(), a.text.length(), v)) e = v.getStr("error");
  String s = e.c_str();
  if (s.indexOf("Unknown stick") >= 0) return "Not paired at the service: pair again";
  if (s.indexOf("no tester folder") >= 0) return "Not invited as a tester yet";
  if (s.indexOf("no longer in the test") >= 0) return "This account left the test";
  if (s.indexOf("Time off") >= 0) return "The stick's clock is off";
  if (a.status == 429) return "The service is busy: later";
  if (a.status == 503) return "The service is busy: later";
  if (s.length()) return s.substring(0, 80);
  return "The service answered " + String(a.status);
}

// A signed call; a "time off" refusal that brought the right time is tried again once. True: a signed answer was read
// (any status; a.signedOk). An answer not signed for this call is used only for its words, never its contents.
static bool scall(const char *method, const String &path, const uint8_t *body, size_t len, const char *ctype, Ans &a,
                  uint8_t *into = nullptr, size_t intoMax = 0, uint32_t timeoutMs = 20000) {
  for (int i = 0; i < 2; i++) {
    // Only idempotent lift and control exchanges can use the phone. A signed
    // refusal is final. A venue without internet gets a minute between probes.
    if (portalActive()) return false;
    bool canRelay = !into && relayReady() && (path.startsWith("/stick/lift/") || path == "/stick/control");
    a = Ans();   // a time-correction retry may use a different transport
    bool tryDirect = coach::tryDirect(canRelay, wifiUp(), millis(), tryWifiAfter);
    bool got = tryDirect && call(method, path, body, len, ctype, true, a, into, intoMax, timeoutMs);
    if (!a.signedOk && tryDirect) {
      directConn = 0;
      tryWifiAfter = millis() + 60000;
    }
    if (!a.signedOk && canRelay && relayReady()) {
      got = call(method, path, body, len, ctype, true, a, into, intoMax, timeoutMs, true);
    }
    if (!got) {
      serviceUnreachable = true;
      return false;
    }
    serviceUnreachable = !a.signedOk;
    if (a.status == 401 && a.signedOk && a.timeTaken && i == 0) continue;
    break;
  }
  if (a.signedOk && a.status >= 200 && a.status < 300) { clearRefusal(); return true; }
  if (!a.signedOk && a.status >= 200 && a.status < 300) {
    failures++;
    setErr(path.substring(0, 24) + ": answer not signed for this stick");
    closeConn();
    return false;
  }
  setRefusal(wordsFor(a));   // signed or not, a refusal is only shown
  return true;
}

// ------------------------------------------------------------------ Lift's asks (plan.cpp, liftprof.cpp)
int gsRequest(const char *method, const String &path, const char *ctype, const String &age, const uint8_t *body,
              size_t len, String &out, uint32_t timeoutMs) {
  out = "";
  if (!wifiUp() && !relayReady()) return -1;
  if (!paired()) return -3;
  String p;
  if (!strcmp(method, "GET") && (path == pln::requestPath(false) || path == pln::requestPath(true) ||
                                 path == pln::requestPath(false, true) || path == pln::requestPath(true, true)))
    p = "/stick" + path;
  else if (!strcmp(method, "GET") && path == "/lift/profiles") p = "/stick/lift/profiles";
  else return -4;   // nothing else of service's stick server exists for a tester's stick
  Ans a;
  if (!scall("GET", p, nullptr, 0, nullptr, a, nullptr, 0, timeoutMs)) return -2;
  if (a.signedOk) out = std::move(a.text);
  return a.status;
}
String doorLiftLines(int) { return String(); }   // the service sends no lines about a set
int doorLiftServiceReps(int) { return -1; }    // ... and no count of its own

// ------------------------------------------------------------------ recordings up
static uint32_t lastLiftTry = 0, liftRetryMs = LIFT_RETRY_MS;
static bool lastLiftFailed = false;
static unsigned relayFailures = 0;
static void liftWork() {
  if (!paired() || liftBusy()) return;
  if (lastLiftTry && millis() - lastLiftTry < (lastLiftFailed ? liftRetryMs : 3000)) return;
  int n = liftNextUnsent(gLiftAskingFor);
  if (!n) return;
  lastLiftTry = millis();
  String path;
  if (!liftFilePath(n, path)) { lastLiftFailed = true; return; }
  File f = FSX.open(path, "r");   // its own folder only (fsx.h): never anything of another program's
  if (!f) { lastLiftFailed = true; return; }
  size_t len = f.size();
  uint8_t *buf = len ? (uint8_t *)heap_caps_malloc(len, MALLOC_CAP_SPIRAM) : nullptr;
  bool readOk = buf && f.read(buf, len) == len;
  f.close();
  if (!readOk) { if (buf) heap_caps_free(buf); lastLiftFailed = true; SLock l; lastLiftResult = String(n) + ": not read"; return; }
  std::string mine = ds::sha256hex(buf, len);
  Ans a;
  bool ok = scall("POST", "/stick/lift/up?n=" + String(n), buf, len, "application/octet-stream", a, nullptr, 0, 60000);
  heap_caps_free(buf);
  liftRetryMs = a.status == 429 ? LIFT_WAIT_MS : LIFT_RETRY_MS;
  // Give a briefly interrupted phone transfer a quick retry. Never
  // shorten a signed refusal or the service's daily upload limit.
  if (a.status == -5 && !a.signedOk) liftRetryMs = relay::retryDelay(++relayFailures);
  else relayFailures = 0;
  if (!ok || !a.signedOk || a.status != 200) {
    lastLiftFailed = true;
    SLock l;
    lastLiftResult = String(n) + ": not stored (" + String(a.status) + ")";
    return;
  }
  js::Value v;
  if (!js::parse(a.text.c_str(), a.text.length(), v) || (size_t)v.getNum("bytes", -1) != len || v.getStr("sha256") != mine) {
    lastLiftFailed = true;
    SLock l;
    lastLiftResult = String(n) + ": the service's copy differs";
    return;
  }
  int freed = liftMarkSent(n);
  lastLiftFailed = false;
  if (n == liftLastNumber()) planAfterSent();   // (2026-12-13b) the set just done is in: ask for the plan now
  SLock l;
  lastLiftResult = String(n) + " stored" + (freed ? ", " + String(freed) + " freed" : "");
}
int serviceWaiting() {
  int k = liftFileCount() - liftSentCount();
  return k > 0 ? k : 0;
}

// ------------------------------------------------------------------ pairing
static volatile int pairWant = 0;    // 1 start, 2 end (main loop asks)
static String proof, code;
static int pairPhase = PAIR_IDLE;
static uint32_t pairUntil = 0, nextPoll = 0;
static void pvSet(int phase, const String &why = String(), const String &note = String()) {
  SLock l;
  pv.phase = phase;
  pv.why = why;
  pv.note = note;
  if (phase != PAIR_SHOWN) { pv.code = ""; pv.url = ""; }
  pairPhase = phase;
}
void pairBegin() { if (!sMx) return; pvSet(PAIR_WAIT_NET); pairWant = 1; }
void pairEnd() { pairWant = 2; }
PairView pairView() {
  SLock l;
  PairView v = pv;
  v.left = v.phase == PAIR_SHOWN && (int32_t)(pairUntil - millis()) > 0 ? (pairUntil - millis()) / 1000 : 0;
  return v;
}

static String randomHex(int bytes) {
  uint8_t b[32];
  esp_fill_random(b, bytes);   // the chip's true random numbers (the radio is on)
  String s = ds::hex(b, bytes).c_str();
  memset(b, 0, sizeof b);
  return s;
}
static bool okCode(const String &c) {
  if (c.length() != 8) return false;
  for (size_t i = 0; i < 8; i++) if (!strchr("ABCDEFGHJKMNPQRSTVWXYZ23456789", c[i])) return false;
  return true;
}
static bool okStickId(const std::string &s) {
  if (s.empty() || s.size() > 32) return false;
  for (char c : s) if (!isalnum((unsigned char)c) && c != '-' && c != '_') return false;
  return true;
}
static String jq(const String &s) {   // a JSON string (only plain letters are ever put in one here)
  String o = "\"";
  for (size_t i = 0; i < s.length(); i++) {
    char c = s[i];
    if (c == '"' || c == '\\') { o += '\\'; o += c; }
    else if ((unsigned char)c >= 0x20) o += c;
  }
  return o + "\"";
}
static String noAnswer(const Ans &a) {
  return a.status > 0 ? "the service answered " + String(a.status) : String("no answer from the service");
}

static void pairStart() {
  proof = randomHex(32);
  String z = testerZoneName();
  String body = "{\"stick\":" + jq(chipId) + ",\"proof\":" + jq(proof) +
                (z.length() && tr::zoneNameOk(z.c_str()) ? ",\"tz\":" + jq(z) : String()) + "}";
  Ans a;
  bool got = call("POST", "/pair/start", (const uint8_t *)body.c_str(), body.length(), "application/json", false, a);
  js::Value v;
  if (got && a.status == 200 && js::parse(a.text.c_str(), a.text.length(), v)) {
    String c = v.getStr("code").c_str(), u = v.getStr("url").c_str();
    if (!okCode(c) || u != String(SERVICE_URL) + "/pair?c=" + c || u.length() > 80) {
      pvSet(PAIR_FAILED, "The service's answer was not understood.");
      return;
    }
    uint32_t exp = (uint32_t)v.getNum("expires_in", 600);
    if (exp == 0 || exp > 600) exp = 600;
    code = c;
    pairUntil = millis() + exp * 1000;
    nextPoll = millis() + PAIR_POLL_MS;
    SLock l;
    pv.phase = PAIR_SHOWN;
    pairPhase = PAIR_SHOWN;
    pv.code = c;
    pv.url = u;
    pv.why = "";
    pv.note = "";
    return;
  }
  if (got && a.status == 429) pvSet(PAIR_FAILED, "The service is busy. Wait a minute and try again.");
  else if (!got || a.status <= 0) pvSet(PAIR_FAILED, "Could not reach the service. Check the Wi-Fi and try again.");
  else pvSet(PAIR_FAILED, "Could not get a code (" + wordsFor(a) + ").");
}

// Called only from the local first-install POST, after association. Reuse
// this proof in RAM when the phone leaves the temporary setup network.
String pairFromSetup() {
  if (paired() || !setupOn() || WiFi.status() != WL_CONNECTED) return "";
  pairWant = 0;
  pvSet(PAIR_ASKING);
  pairStart();
  PairView v = pairView();
  return v.phase == PAIR_SHOWN ? v.url : String();
}

static void pairPoll() {
  nextPoll = millis() + PAIR_POLL_MS;
  String body = "{\"code\":" + jq(code) + ",\"proof\":" + jq(proof) + "}";
  Ans a;
  bool got = call("POST", "/pair/poll", (const uint8_t *)body.c_str(), body.length(), "application/json", false, a);
  js::Value v;
  if (got && a.status == 200 && js::parse(a.text.c_str(), a.text.length(), v)) {
    std::string st = v.getStr("state");
    if (st == "waiting") {
      // a sign-in with an account that was not invited: said on the stick (the code still works for another one)
      SLock l;
      pv.note = v.getStr("note") == "not_invited" ? ssc::NOT_INVITED : "";
      return;
    }
    if (st == "paired") {
      std::string key = v.getStr("key"), id = v.getStr("stick_id"), who = v.getStr("who");
      String k = key.c_str();
      k.toLowerCase();
      if (!ds::isHex(k.c_str(), 64) || !okStickId(id)) { pvSet(PAIR_FAILED, "Paired, but the service's answer was not understood."); return; }
      keep(id.c_str(), k, String(who.substr(0, 60).c_str()));
      k = "";
      proof = "";
      code = "";
      clearRefusal();
      pvSet(PAIR_DONE);
      return;
    }
    if (st == "done") { pvSet(PAIR_FAILED, "This pairing was already used. Start again."); return; }
  }
  if (got && a.status == 404) { pvSet(PAIR_FAILED, "The code ran out or was ended. Start again."); return; }
  if (got && a.status == 403) { pvSet(PAIR_FAILED, "The service did not accept this stick's proof. Start again."); return; }
  SLock l;
  pv.note = noAnswer(a) + ": trying again";   // busy, no connection: again in 3 s
}

static void pairWork() {
  int w = pairWant;
  if (w) {
    pairWant = 0;
    proof = "";
    code = "";
    if (w == 2) { pvSet(PAIR_IDLE); return; }
    pvSet(PAIR_WAIT_NET);
  }
  switch (pairPhase) {
    case PAIR_WAIT_NET:
      if (wifiUp()) { pvSet(PAIR_ASKING); pairStart(); }
      break;
    case PAIR_SHOWN:
      if ((int32_t)(millis() - pairUntil) >= 0) { proof = ""; code = ""; pvSet(PAIR_FAILED, "Time ran out (10 minutes). Start again."); break; }
      if ((int32_t)(millis() - nextPoll) >= 0 && wifiUp()) pairPoll();
      break;
    default:
      break;
  }
}

// ------------------------------------------------------------------ what the stick is doing (main loop)
static volatile bool idleValid = false;
static ds::Idle idleSnap;
static portMUX_TYPE idleMux = portMUX_INITIALIZER_UNLOCKED;
// Main loop alone may switch screens. The network task waits for the handoff.
enum SetupRequest { SETUP_NONE, SETUP_ASK, SETUP_OPEN, SETUP_BUSY };
static SetupRequest setupRequest;
static uint32_t standbyUntil, betweenUntil;
static std::atomic<uint32_t> exchangeUntil{0};
static bool scheduleChanged, eco;
bool coachEco() { return eco; }
unsigned coachStandby() { return coach::left(millis(), standbyUntil); }
void coachToggleStandby() {
  if (eco) {
    eco = false;
    flash("Auto", "After each set");
  } else if (coachStandby()) {
    standbyUntil = betweenUntil = 0;
    eco = true;
    flash("Eco", "Normal sleep");
  } else if (onBattery() && gPower.percent <= 20) {
    flash("Low battery", "Plug in first");
    return;
  } else {
    standbyUntil = millis() + 1800000UL;
    if (!standbyUntil) standbyUntil = 1;
    flash("Standby 30 min", "Uses battery");
  }
  scheduleChanged = true;
}
static bool quickBattery() {
  return coachStandby() || (coach::left(millis(), betweenUntil) && wifiUp());
}
void doorMainLoop() {   // holding the lock
  // Keep the screen free to go dark. The extra awake time after a set is
  // bounded, including when Lift remains open. Low battery takes priority.
  static bool recording;
  if (!coach::left(millis(), exchangeUntil.load())) exchangeUntil = 0;
  if (eco || !paired() || (onBattery() && gPower.percent <= 20)) {
    betweenUntil = standbyUntil = 0;
    recording = false;
  } else {
    if (liftPhase() == L_RECORDING) recording = true;
    if (recording && !liftBusy()) {
      recording = false;
      betweenUntil = millis() + 180000UL;
      scheduleChanged = true;
    }
    if (!coach::left(millis(), betweenUntil)) betweenUntil = 0;
    if (!coachStandby()) standbyUntil = 0;
  }
  if (setupRequest == SETUP_ASK) {
    setupRequest = SETUP_BUSY;
    if (paired() && !liftBusy() && !alarmRinging() && !messageShowing() && !setupOn() &&
        (appCurrent() == appClock() || (appCurrent() == settingsApp() && coachSeconds()))) {
      screenPressed();
      openWifiSetup();
      setupRequest = SETUP_OPEN;
    }
  }
  ds::Idle i;
  i.away = true;        // no "home": updates come only from the service
  i.online = wifiUp();
  i.onClock = appCurrent() == appClock();
  i.dark = screenIsDark();
  i.quiet = !toneActive() && !soundState().playing && !liftBusy() && !messageShowing();
  i.guardOff = true;
  i.btOff = !relayEnabled();
  i.battery = gPower.plugged ? 100 : gPower.percent;
  i.asked = false;
  portENTER_CRITICAL(&idleMux);
  idleSnap = i;
  idleValid = true;
  portEXIT_CRITICAL(&idleMux);
}
static ds::Idle idleNow(bool asked) {
  ds::Idle i;
  portENTER_CRITICAL(&idleMux);
  i = idleSnap;
  portEXIT_CRITICAL(&idleMux);
  i.asked = asked;
  return i;
}

// ------------------------------------------------------------------ updates
static Preferences up;
static bool trialPulled = false;     // this program was pulled from the service and is not confirmed yet
static String trialFrom, wentBack, badSha;
static volatile bool checkAsked = false, checkDue = true, downloading = false, onTrial = false;
static uint32_t lastCheck = 0, dlGot = 0, dlSize = 0;
static String offerSeen;
static bool readOnTrial() {
  esp_ota_img_states_t st;
  return esp_ota_get_state_partition(esp_ota_get_running_partition(), &st) == ESP_OK && st == ESP_OTA_IMG_PENDING_VERIFY;
}
bool doorOnTrial() { return onTrial; }
bool doorDownloading() { return downloading; }
void doorCheckNow() {
  if (relayEnabled()) { setWords("Stop Phone relay first"); return; }
  setWords("Checking...");
  checkAsked = true;
}
String doorCheckWords() { SLock l; return checkWords; }

static String urlPart(const String &s) {   // a zone name in a query: letters, digits, _ - / and + (as %2B)
  String o;
  for (size_t i = 0; i < s.length(); i++) {
    char c = s[i];
    if (isalnum((unsigned char)c) || c == '_' || c == '-' || c == '/') o += c;
    else if (c == '+') o += "%2B";
  }
  return o;
}

// Downloads the offer into the spare program slot, checks it whole, and switches to it. Returns only when it did not.
static void pull(const tr::Offer &o, bool asked) {
  const esp_partition_t *part = esp_ota_get_next_update_partition(NULL);
  if (!part || o.size > part->size) { setErr("update: no room"); setWords("No room"); return; }
  uint8_t *buf = (uint8_t *)heap_caps_malloc(tr::PIECE_MAX, MALLOC_CAP_SPIRAM);
  if (!buf) { setErr("update: no memory"); return; }
  // (2026-12-13) the screen says how it is going (update_screen.cpp): lit, a bar, "Don't unplug". A pull the stick
  // started by itself may be stopped by a press; one asked for in Settings goes on to the end.
  updGetting(o.size, !asked);
  setWords("Updating");
  downloading = true;
  dlGot = 0;
  dlSize = o.size;
  esp_ota_handle_t h;
  if (esp_ota_begin(part, o.size, &h) != ESP_OK) { downloading = false; heap_caps_free(buf); updFailed("begin"); setErr("update: begin"); return; }
  ds::Sha256 sha;
  bool ok = true;
  String why;
  while (dlGot < o.size) {
    if (!asked) {   // picked up meanwhile (a press on the updating screen, a set started): stop, later
      if (updStopAsked()) { ok = false; why = "stopped"; break; }
      ds::Idle i = idleNow(true);
      if (*ds::mayPull(i) || !i.onClock) { ok = false; why = "busy"; break; }
    }
    uint32_t n = tr::pieceLen(dlGot, o.size);
    String target = "/stick/update/file?sha=" + String(o.sha.c_str()) + "&at=" + String(dlGot) + "&len=" + String(n);
    Ans a;
    // each piece's answer is signed for its own call before a byte of it is written
    if (!scall("GET", target, nullptr, 0, nullptr, a, buf, tr::PIECE_MAX, 30000) || !a.signedOk || a.status != 200 ||
        a.got != n) {
      ok = false;
      why = a.status == 410 ? "offer gone" : "cut off";
      break;
    }
    sha.add(a.data, n);
    if (esp_ota_write(h, a.data, n) != ESP_OK) { ok = false; why = "write"; break; }
    dlGot += n;
    updProgress(dlGot);
  }
  heap_caps_free(buf);
  uint8_t d[32];
  sha.finish(d);
  if (ok && (dlGot != o.size || ds::hex(d, 32) != o.sha)) { ok = false; why = "SHA-256 wrong"; badSha = o.sha.c_str(); }
  if (!ok) {   // the spare slot is left as it is; the running program goes on
    esp_ota_abort(h);
    downloading = false;
    updFailed(why.c_str());   // what went wrong, in plain words, for 6 s; then the screen as it was
    setErr("update: " + why + " at " + String(dlGot) + " of " + String(o.size));
    setWords(why == "busy" || why == "stopped" ? "Later: busy" : why == "SHA-256 wrong" ? "Refused: damaged" : "Cut off: later");
    if (asked) flash(doorCheckWords(), "", 2500);
    return;
  }
  if (esp_ota_end(h) != ESP_OK) {   // the core checks the program image is whole
    downloading = false;
    updFailed("image");
    badSha = o.sha.c_str();
    setErr("update: image refused");
    setWords("Refused: damaged");
    return;
  }
  up.putString("from", WB_VERSION);
  up.putString("to", o.version.c_str());
  up.putBool("pulled", true);   // the new program starts on trial
  if (esp_ota_set_boot_partition(part) != ESP_OK) {
    up.putBool("pulled", false);
    downloading = false;
    updFailed("switch");
    setErr("update: could not switch");
    return;
  }
  updRestarting(part->label);   // "Restarting" on the screen for a moment; "Updated to ..." once after the restart
  delay(300);
  esp_restart();
}

static void updateWork() {
  bool asked = checkAsked;
  if (asked) checkDue = true;
  if (!checkDue && millis() - lastCheck < CHECK_EVERY_MS) return;
  if (!idleValid) return;
  if (!paired()) {
    if (asked) { checkAsked = false; setWords("Pair the stick first"); }
    return;
  }
  checkAsked = false;
  checkDue = false;
  lastCheck = millis();
  String target = "/stick/update?v=" + String(WB_VERSION);
  String z = testerZoneName();
  if (z.length() && tr::zoneNameOk(z.c_str())) target += "&tz=" + urlPart(z);
  Ans a;
  if (!scall("GET", target, nullptr, 0, nullptr, a) || !a.signedOk || a.status != 200) {
    setWords(a.status > 0 ? wordsFor(a) : String("No answer from the service"));
    return;
  }
  js::Value v;
  if (!js::parse(a.text.c_str(), a.text.length(), v)) { setErr("check: unreadable"); setWords("Answer not understood"); return; }
  tr::Offer o;
  const js::Value *ov = v.get("offer");
  if (ov && ov->type == js::Value::OBJ) {
    o.version = ov->getStr("version");
    o.sha = ov->getStr("sha256");
    o.sig = ov->getStr("sig");
    o.size = (uint32_t)ov->getNum("size", 0);
  }
  offerSeen = o.version.c_str();
  uint8_t key[32];
  String id;
  if (!keyCopy(key, id)) return;
  const esp_partition_t *part = esp_ota_get_next_update_partition(NULL);
  tr::Verdict verdict = tr::judgeOffer(key, id.c_str(), o, WB_VERSION, part ? part->size : 0);
  memset(key, 0, sizeof key);
  if (verdict == tr::OFFER_NONE || verdict == tr::OFFER_SAME) { setWords("Up to date"); return; }
  if (verdict == tr::OFFER_BAD) { setErr("offer refused (signature or size)"); setWords("Offer refused"); return; }
  // A private USB rehearsal can be ahead of the shared release.
  if (!asked && o.version < WB_VERSION) { setWords("Newer build"); return; }
  if (!asked && (badSha == o.sha.c_str() || wentBack == o.version.c_str())) {   // failed before: only when asked
    setWords("Up to date");
    return;
  }
  ds::Idle i = idleNow(asked);
  const char *no = ds::mayPull(i);
  if (*no) {   // not now: the check comes again soon (in a minute), the pull when idle
    setWords(asked ? (i.battery >= 0 && i.battery <= 30 ? String("Battery too low") : String("Not now: busy"))
                   : String("New version: later"));
    checkDue = false;
    lastCheck = millis() - CHECK_EVERY_MS + 60000;
    return;
  }
  pull(o, asked);
}

// ------------------------------------------------------------------ a pulled program on trial (network task)
void testerTrialWork() {
  static uint32_t at = 0;
  if (millis() - at > 1000 || !at) { onTrial = readOnTrial(); at = millis() ? millis() : 1; }
  if (!onTrial) {
    if (trialPulled) { trialPulled = false; up.putBool("pulled", false); }
    return;
  }
  ds::Trial t = ds::trialDecide(true, millis(), wifiUp(), false, provedAt != 0, false, TRIAL_MS, TRIAL_MS);
  if (t == ds::T_KEEP) {
    esp_ota_mark_app_valid_cancel_rollback();
    onTrial = false;
    trialPulled = false;
    up.putBool("pulled", false);
  } else if (t == ds::T_GO_BACK) {
    esp_ota_mark_app_invalid_rollback_and_reboot();   // the previous program starts again
  } else if (paired() && wifiUp() && !provedAt) {
    checkDue = true;   // a signed answer at once (the update check is one)
  }
}

// ------------------------------------------------------------------ the network task's turn
// NTP can win the race with the first signed refusal, in which case
// timeTaken is false. A later signed profile/control reply counts too.
static void askPlan() { planNetWork(provedAt != 0 && gTimeKnown); }
// The UI owns consent. Only the network task owns the receipt and performs I/O.
static String controlGrant, confirmVersion, confirmedId, promptId;
static bool launchCalibration;
bool coachLaunchCalibration() {
  Lock l;
  if (!launchCalibration) return false;
  launchCalibration = false;
  return true;
}
static uint32_t openedAt;
void coachClose() {
  Lock l;
  // A Side press may arrive between starting the chip and the Settings
  // tick that hands calibration over to Lift.
  if (launchCalibration && liftPhase() == L_CALIBRATING) liftCalCancel();
  launchCalibration = false;
  controlGrant = confirmVersion = confirmedId = promptId = "";
}
void coachOpen() {
  Lock l;
  coachClose();
  openedAt = millis();
  controlGrant = randomHex(8);
}
unsigned coachSeconds() {
  Lock l;
  unsigned left = controlGrant.length() ? coach::remaining(millis(), openedAt) : 0;
  if (!left && controlGrant.length()) coachClose();
  return left;
}
String coachPrompt() { Lock l; return confirmVersion; }
void coachConfirm() { Lock l; if (coachSeconds()) confirmedId = promptId; }

bool planRefreshed();
static coach::Receipt receipt;
static uint32_t nextReport, nextPeek;
static bool peekEnabled;
static String sentGrant;
static bool wifiRestarting, syncing;
static int expectedBluetooth = -1, expectedWifi = -1;
static int visible = -1, matches = -1;

static void scanForCoach() {
  auto kept = netsKept();
  visible = WiFi.scanNetworks(false, false, false, 120);
  matches = visible < 0 ? -1 : 0;
  for (int i = 0; i < visible; ++i)
    for (auto &net : kept) if (WiFi.SSID(i) == net.name) { ++matches; break; }
  WiFi.scanDelete();
  receipt.result = visible < 0 ? "failed" : "done";
}
// This signed hint never authorizes work or carries a command. Only the
// normal two-step exchange can deliver a request. Never probe via a phone.
static bool workPending() {
  Ans answer;
  String path = "/stick/pending?n=" + randomHex(8);
  if (!call("GET", path, nullptr, 0, nullptr, true, answer, nullptr, 0, 3000) ||
      !answer.signedOk || answer.status != 200) {
    nextPeek = millis() + 30000;
    return false;
  }
  js::Value v;
  return js::parse(answer.text.c_str(), answer.text.length(), v) && v.getNum("pending") == 1;
}

// Probe the newly selected network, never a connection left over from the
// previous network or the phone relay. This endpoint cannot deliver commands.
bool setupServiceReachable() {
  if (!setupOn() || WiFi.status() != WL_CONNECTED || !paired()) return false;
  closeConn();
  Ans a;
  client().setHandshakeTimeout(6);
  bool reached = call("GET", "/stick/pending?n=" + randomHex(8), nullptr, 0, nullptr, true, a,
                      nullptr, 0, 3000) && a.signedOk;
  client().setHandshakeTimeout(15);
  closeConn();
  directConn = 0;  // require a new reply after the setup hotspot closes
  return reached;
}

static void controlWork() {
  if (liftBusy() || onTrial || downloading || !idleValid) return;
  String session;
  unsigned seconds;
  int battery, plugged, brightness, calibrated;
  uint32_t planId;
  unsigned standby, poll;
  bool timed, screenOn, peek = false;
  {
    Lock l;
    if (liftBusy()) return;
    seconds = coachSeconds();
    session = controlGrant;
    if (syncing && (!serviceWaiting() || lastLiftFailed)) nextReport = 0;
    if (scheduleChanged) { nextReport = 0; scheduleChanged = false; }
    plugged = gPower.plugged;
    timed = powerResting();
    standby = coachStandby();
    screenOn = !screenIsDark();
    bool fast = quickBattery() || (!eco && appCurrent() == liftApp() && gPower.percent > 20);
    bool viaPhone = relayReady() && !wifiVerified();
    poll = seconds ? 5 : coach::interval(plugged, fast, timed, viaPhone);
    static unsigned lastPoll;
    static bool wasLit;
    if (poll != lastPoll) nextReport = 0;
    if (screenOn && !wasLit) nextPeek = 0;
    wasLit = screenOn;
    lastPoll = poll;
    // Check local changes at most once a second between scheduled calls.
    // Remember each attempt so a failed POST still observes the normal retry interval.
    static uint32_t lastCheck, lastPlanId, lastCalTime;
    static int lastCalibrated;
    uint32_t now = millis(), calTime = 0;
    bool waiting = sentGrant == session && nextReport && (int32_t)(now - nextReport) < 0;
    bool peekDue = !seconds && peekEnabled && (!nextPeek || (int32_t)(now - nextPeek) >= 0) && wifiVerified();
    if (waiting && !peekDue && now - lastCheck < 1000) return;
    lastCheck = now;
    planId = planTodayId();
    calibrated = liftCalKept(&calTime);
    if (waiting && planId == lastPlanId && calibrated == lastCalibrated && calTime == lastCalTime) {
      if (!peekDue) return;
      peek = true;
      nextPeek = now + poll * 1000;
    }
    lastPlanId = planId;
    lastCalibrated = calibrated;
    lastCalTime = calTime;
    battery = gPower.percent;
    brightness = S.brightness;
  }
  if (peek && (!workPending() || liftBusy())) return;
  if (syncing && (!serviceWaiting() || lastLiftFailed)) {
    syncing = false;
    receipt.result = !serviceWaiting() ? "done" : "failed";
  }
  if (expectedBluetooth >= 0) {
    receipt.result = relayEnabled() == (expectedBluetooth != 0) ? "done" : "failed";
    expectedBluetooth = -1;
  }
  if (expectedWifi >= 0) {
    receipt.result = netRadioIsOff() == (expectedWifi == 0) ? "done" : "failed";
    expectedWifi = -1;
  }
  if (sentGrant != session) visible = matches = -1;
  if (wifiRestarting) {
    wifiRestarting = false;  // the network task is running again with Wi-Fi connected
    receipt.result = "done";
  }
  uint32_t started = millis();
  unsigned reportEvery = (seconds || coach::left(started, exchangeUntil.load())) ? 5 :
                         timed ? 10 : relayReady() && !wifiVerified() ? 15 : plugged ? 30 : 120;
  nextReport = started + reportEvery * 1000;
  nextPeek = started + poll * 1000;
  sentGrant = session;
  size_t freeBytes = storageFree();
  bool direct = wifiVerified();
  char planHex[9] = {};
  if (planId) snprintf(planHex, sizeof planHex, "%08lx", (unsigned long)planId);
  String body = "{\"version\":\"" WB_VERSION "\",\"build\":\"" WB_FLAVOUR "\",\"nonce\":\"" + randomHex(8) +
      "\",\"grant\":\"" + session + "\",\"seconds\":" + String(seconds) +
      ",\"battery_pct\":" + String(battery) + ",\"plugged\":" + String(plugged) +
      ",\"free_bytes\":" + String(freeBytes) + ",\"pending_sets\":" + String(serviceWaiting()) +
      ",\"rssi\":" + String(wifiSignal()) + ",\"brightness\":" + String(brightness) +
      ",\"standby_s\":" + String(standby) + ",\"timer_wake\":" + String(timed ? 1 : 0) +
      ",\"screen_on\":" + String(screenOn ? 1 : 0) + ",\"poll_s\":" + String(poll) +
      ",\"background\":1,\"direct\":" + String(direct ? 1 : 0) +
      ",\"wifi\":" + String(wifiUp() ? 1 : 0) + ",\"bluetooth\":" + String(relayEnabled() ? 1 : 0) +
      ",\"wifi_radio\":" + String(netRadioIsOff() ? 0 : 1) + ",\"relay\":" + String(relayReady() ? 1 : 0) +
      ",\"plan_id\":\"" + planHex + "\",\"plan_rows\":" + String(pln::MAX_ITEMS) +
      ",\"calibrated\":" + String(calibrated) + ",\"visible\":" + String(visible) + ",\"saved_matches\":" + String(matches) +
      ",\"ack\":\"" + receipt.id.c_str() + "\",\"result\":\"" + receipt.result.c_str() + "\"}";
  Ans a;
  if (!scall("POST", "/stick/control", (const uint8_t *)body.c_str(), body.length(), "application/json", a,
             nullptr, 0, 6000) || !a.signedOk || a.status != 200) return;
  js::Value v;
  if (!js::parse(a.text.c_str(), a.text.length(), v)) return;
  peekEnabled = v.getNum("peek") == 1;
  // Tell Today immediately if this exchange proved or lost direct connectivity.
  if (direct != wifiVerified()) nextReport = millis() + 1000;
  auto action = v.getStr("action");
  bool standing = v.getNum("background") == 1;
  if (action.empty()) exchangeUntil = 0;
  bool alert = coach::alert(action);
  if ((alert && !standing) || (standing && !alert && !coach::routine(action))) return;
  tr::Offer o;
  if (action == "set_bluetooth" && v.getNum("enabled", -1) == 0 && relayEnabled() &&
      v.getStr("state") == "received" && receipt.id == v.getStr("id") && receipt.result == "received") {
    // Do not drop the phone on a captive network. Verify the Wi-Fi path
    // with a signed, read-only check that never goes through the relay.
    Ans probe;
    if (!wifiUp() || !scall("GET", "/stick/update?v=" WB_VERSION, nullptr, 0, nullptr, probe) ||
        !probe.signedOk || probe.status != 200) {
      receipt.result = "busy";
      nextReport = 0;
      return;
    }
  }
  {
    Lock l;
    if (!paired() || (!standing && (!coachSeconds() || session != controlGrant))) return;
    if (syncing && v.getStr("id") == receipt.id) return;
    syncing = false;
    if (v.getStr("id") != promptId.c_str()) confirmVersion = confirmedId = promptId = "";
    auto step = receipt.accept(v, millis() - started);
    if (step == coach::NONE) {
      if (v.getStr("id") == promptId.c_str()) confirmVersion = confirmedId = promptId = "";
      return;
    }
    nextReport = 0;
    if (step == coach::RECEIVE) {
      // A request can arrive as a timer wake ends. Leave enough time to
      // acknowledge, run and return a receipt without keeping a broken link up.
      exchangeUntil = millis() + 35000UL;
      return;
    }
    if (liftBusy() || downloading || onTrial || setupOn()) { receipt.result = "busy"; return; }
    receipt.result = "failed";
    if (alert) {
      // Don't mask the start button on Lift or cover a local prompt.
      if (messageShowing() || alarmRinging() || toneActive() || coachSeconds() ||
          (appCurrent() == liftApp() && action != "wake_screen")) {
        receipt.result = "busy";
        return;
      }
      if (action == "show_message") {
        auto text = v.getStr("message");
        if (!coach::validMessage(text)) return;
        showMessage(text.c_str(), 12);
      } else {
        screenPressed();
        if (action == "find_device") cuePlay(sg::CUE_DOUBLE, sg::CUE_DOUBLE_MS, 4);
      }
      receipt.result = "done";
      return;
    }
    if (action == "configure_device") {
      double b = v.getNum("brightness");
      if (b >= 1 && b <= 5 && b == (int)b) {
        S.brightness = (int)b;
        saveSettings();
        receipt.result = "done";
      }
      return;
    }
    if (action == "set_bluetooth" || action == "set_wifi") {
      double enabled = v.getNum("enabled", -1);
      if (enabled != 0 && enabled != 1) return;
      if (action == "set_bluetooth") {
        if (!enabled && !wifiUp()) { receipt.result = "busy"; return; }
        expectedBluetooth = (int)enabled;
        relayEnable(enabled != 0);
      } else {
        if (!enabled && !relayReady()) { receipt.result = "busy"; return; }
        expectedWifi = (int)enabled;
        netCoachWifi(enabled != 0, standing);
      }
      return;
    }
    if (action == "start_calibration") {
      if (confirmedId != receipt.id.c_str()) {
        promptId = receipt.id.c_str();
        confirmVersion = "calibrate";
        receipt.result = "received";
        nextReport = millis() + 2500;
        return;
      }
      String why;
      if (liftCalStart(why)) { launchCalibration = true; receipt.result = "done"; }
      confirmVersion = confirmedId = promptId = "";
      return;
    }
    if (action == "restart_wifi") {
      if (relayReady() || serviceWaiting()) { receipt.result = "busy"; return; }
      closeConn();
      netRestartWifi(standing);
      wifiRestarting = true;
      return;
    }
    if (action == "update_firmware") {
      const js::Value *offer = v.get("offer");
      if (!offer || strcmp(WB_FLAVOUR, "release") != 0 || serviceWaiting()) return;
      o.version = offer->getStr("version");
      o.sha = offer->getStr("sha256");
      o.sig = offer->getStr("sig");
      o.size = (uint32_t)offer->getNum("size", 0);
      uint8_t key[32];
      String id;
      const esp_partition_t *part = esp_ota_get_next_update_partition(nullptr);
      if (!part || o.version <= WB_VERSION || o.version != v.getStr("version") || !keyCopy(key, id)) return;
      auto verdict = tr::judgeOffer(key, id.c_str(), o, WB_VERSION, part->size);
      memset(key, 0, sizeof key);
      if (verdict != tr::OFFER_TAKE || badSha == o.sha.c_str() || wentBack == o.version.c_str()) return;
      if (confirmedId != receipt.id.c_str()) {
        promptId = receipt.id.c_str();
        confirmVersion = o.version.c_str();
        receipt.result = "received";
        nextReport = millis() + 2500;
        return;
      }
      confirmVersion = confirmedId = promptId = "";
      if (*ds::mayPull(idleNow(true))) { receipt.result = "busy"; return; }
    } else if (action == "start_wifi_setup") {
      if (serviceWaiting() || netRadioIsOff() || netsCount() >= tr::NETS_MAX) {
        receipt.result = "busy";
        return;
      }
      setupRequest = SETUP_ASK;
    } else if (action == "sync_device") {
      planAskNow();
      if (!lastLiftFailed || liftRetryMs != LIFT_WAIT_MS) lastLiftTry = 0;
    } else if (action != "scan_networks" || !wifiUp()) return;
  }
  if (action == "start_wifi_setup") {
    // Wait without the main lock. The portal suspends network calls until
    // the phone finishes or Side cancels. The receipt means the screen opened.
    for (int i = 0; i < 50; ++i) {
      delay(10);
      Lock l;
      if (setupRequest == SETUP_ASK && i < 49) continue;
      receipt.result = setupRequest == SETUP_OPEN ? "done" : "busy";
      setupRequest = SETUP_NONE;
      break;
    }
  } else if (action == "scan_networks") {
    scanForCoach();
  } else if (action == "sync_device") {
    askPlan();
    liftWork();
    if (planRefreshed()) {
      if (!serviceWaiting()) receipt.result = "done";
      else if (!lastLiftFailed) { syncing = true; receipt.result = "received"; }
    }
  } else {
    pull(o, true);  // never returns on success. A new boot must report the requested version.
  }
}

void testerTransportChanged() {
  relayFailures = 0;
  tryWifiAfter = 0;
  directConn = 0;
  closeConn();
  nextReport = 0;
  if (liftRetryMs != LIFT_WAIT_MS) lastLiftTry = 0;
  planAskSoon();
}
void testerNetWork() {
  if (forgotten) {
    forgotten = false;
    receipt = {};
    peekEnabled = false;
    expectedBluetooth = expectedWifi = -1;
    wifiRestarting = syncing = false;
    sentGrant = "";
    nextReport = 0;
    closeConn();
    clearRefusal();
  }
  pairWork();
  if (pairPhase == PAIR_WAIT_NET || pairPhase == PAIR_ASKING || pairPhase == PAIR_SHOWN) return;   // one thing at a time
  if (!paired()) planAskCannot("not paired");   // (2026-12-13b) a press's ask cannot be made: say why
  if (paired()) {
    if (portalActive()) return;
    askPlan();   // the plan and the profiles (plan.cpp: when, and how often)
    if (portalActive()) return;
    if (!coachSeconds() && !relayEnabled() && wifiUp()) updateWork();
    if (portalActive()) return;
    liftWork();
    if (!portalActive()) controlWork();
  }
  if (lastUseAt && millis() - lastUseAt > IDLE_CLOSE_MS && tls && tls->connected()) closeConn();
}

// While there is work the stick should stay awake for (power.cpp): a download, the trial, a pairing, a recording to
// send, a check due that could happen now.
bool doorKeepsAwake() {
  if (downloading || onTrial || coachSeconds() || relayEnabled() || quickBattery() ||
      coach::left(millis(), exchangeUntil.load())) return true;
  if (pairPhase == PAIR_WAIT_NET || pairPhase == PAIR_ASKING || pairPhase == PAIR_SHOWN) return true;
  if (!wifiUp() || !paired()) return false;
  if (checkAsked || (checkDue && idleValid)) return true;
  return liftNextUnsent(gLiftAskingFor) != 0 && !lastLiftFailed;
}

// One short line for the clock ("" = nothing to say).
String serviceLine() {
  if (!paired()) return "Not paired yet";
  if (serviceUnreachable && wifiUp() && !relayReady()) return "No sync. Try Gym sign-in or Phone relay.";
  {
    SLock l;
    if (refusal.length() && millis() - refusalAt < 6UL * 3600 * 1000) return refusal;
  }
  int w = serviceWaiting();
  if (w > 0) return w == 1 ? String("1 set to send") : String(w) + " sets to send";
  return "";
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

// GET /state "service" (the test flavour): never a key, a proof, a code or a signature.
String serviceStateJson() {
  PairView v = pairView();
  SLock l;
  String s = "{\"version\":\"" WB_VERSION "\",\"flavour\":\"" WB_FLAVOUR "\",\"paired\":" + String(pkeyOk ? "true" : "false") +
             ",\"who\":\"" + jsonEsc(pwho) + "\",\"pair_phase\":" + String(v.phase) + ",\"pair_why\":\"" + jsonEsc(v.why) +
             "\",\"refusal\":\"" + jsonEsc(refusal) + "\",\"calls\":" + String(calls) + ",\"failures\":" + String(failures) +
             ",\"last_status\":" + String(lastStatus) + ",\"proved\":" + (provedAt ? "true" : "false") + ",\"error\":\"" +
             jsonEsc(lastError) + "\",\"lift\":{\"waiting\":" + String(serviceWaiting()) + ",\"last\":\"" +
             jsonEsc(lastLiftResult) + "\",\"failed\":" + (lastLiftFailed ? "true" : "false") + "},\"update\":{\"words\":\"" +
             jsonEsc(checkWords) + "\",\"offer\":\"" + jsonEsc(offerSeen) + "\",\"downloading\":" +
             (downloading ? "true" : "false") + ",\"got\":" + String(dlGot) + ",\"size\":" + String(dlSize) + ",\"on_trial\":" +
             (onTrial ? "true" : "false") + ",\"went_back\":\"" + jsonEsc(wentBack) + "\"}}";
  return s;
}

// ------------------------------------------------------------------ start (stick.ino, after liftBegin)
void testerScreensBegin();   // app_tester.cpp: the first screen
void testerBegin() {
  kMx = xSemaphoreCreateMutex();
  sMx = xSemaphoreCreateMutex();
  wbMarkRef = WB_TESTER_MARK;   
  uint8_t mac[6] = {0};
  esp_read_mac(mac, ESP_MAC_WIFI_STA);
  char b[16];
  snprintf(b, sizeof b, "%02x%02x%02x%02x%02x%02x", mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
  chipId = b;
  pp.begin(NVS_PAIR, false);
  autoRelay = pp.getBool("autoRelay", true);
  {
    String id = pp.getString("id", ""), k = pp.getString("key", "");
    KLock l;
    pid = id;
    pwho = pp.getString("who", "");
    pkeyOk = id.length() && tr::keyBytes(k.c_str(), pkey);
    k = "";
  }
  up.begin(NVS_UPDATE, false);
  trialPulled = up.getBool("pulled", false);
  trialFrom = up.getString("from", "");
  wentBack = up.getString("wentback", "");
  onTrial = readOnTrial();
  if (trialPulled && !onTrial) {
    // started as the program a pull came FROM: the pulled one failed its trial and the stick went back to this one
    if (trialFrom == WB_VERSION) {
      wentBack = up.getString("to", "");
      up.putString("wentback", wentBack);
      lastError = "went back from " + wentBack + " (its trial failed)";
    }
    up.putBool("pulled", false);
    trialPulled = false;
  }
  setWords("");
  testerScreensBegin();
}
