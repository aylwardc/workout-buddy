// tester_portal.cpp: the setup network of the testers' program (WB_TESTER), as proof 4's stick-pair/portal.cpp: the
// stick makes its own small network "Workout Buddy XXXX" (WPA2, a random 8-letter password made each time, shown on
// the screen in words and as a Wi-Fi QR code), answers every name asked of its DNS with itself (so a phone opens the
// page by itself), and serves ONE page on that network only: the networks it can see, a box for a name it cannot see,
// a password box, Save. The page also sends the phone's time zone (its browser's name for it), which the stick keeps
// (tester_rules.h zoneForBrowser: a zone of its own table; an unknown one is asked for in Settings > Time zone).
//
// On Save the stick tries the network for 15 s: joined, it keeps it (tester_net.cpp, several may be kept) and says so
// on the page and the screen; on first use it tries pairing before closing the page. Not joined: "could not join, check the password",
// and setup goes on. The first start (nothing kept): the setup network stays on until a network is kept; from
// Settings > Wi-Fi: 10 minutes, or until the screen is left.
//
// This page is the only web page of the released program, and it answers only on the setup network's own address.
// Network task only (tester_net.cpp calls portalNetWork).
#include "config.h"
#include "shared.h"
#include "tester.h"
#include "coach_control.h"
#include "tester_rules.h"
#include "wifi_pick.h"
#include <WiFi.h>
#include <DNSServer.h>
#include <WebServer.h>
#include <esp_random.h>
#include <esp_mac.h>
#include <algorithm>
#include <atomic>

String netsKeep(const String &name, const String &pass);   // tester_net.cpp

static const uint32_t SETUP_MS = 600000;   // from Settings: 10 minutes

static DNSServer dns;
static WebServer *web = nullptr;
static SemaphoreHandle_t vMx = nullptr;    // the view, read by the main loop
static SetupView view;
static std::atomic<int> want{0};              // 1 start, 2 stop (main loop asks; the network task does it)
static volatile bool wantFirst = false;
static std::atomic<uint32_t> requestedAt{0};
static bool routing = false;
static std::atomic<bool> on{false};
static bool first = false, scanning = false;
static uint32_t scanAt;
static uint32_t startedAt = 0, endAt = 0, restartAt = 0;

struct Seen { String name; int rssi; tr::Access access; };
static std::vector<Seen> seen;

static tr::Access security(wifi_auth_mode_t auth) {
  switch (auth) {
    case WIFI_AUTH_OPEN: return tr::Access::Open;
    case WIFI_AUTH_WPA_PSK:
    case WIFI_AUTH_WPA2_PSK:
    case WIFI_AUTH_WPA_WPA2_PSK:
    case WIFI_AUTH_WPA3_PSK:
    case WIFI_AUTH_WPA2_WPA3_PSK: return tr::Access::Password;
    default: return tr::Access::Unsupported;
  }
}

static void viewSet(int state, const String &tried = String(), const String &why = String()) {
  xSemaphoreTake(vMx, portMAX_DELAY);
  view.state = state;
  if (tried.length() || state == 1) view.tried = tried;
  view.why = why;
  xSemaphoreGive(vMx);
}

void setupStart(bool isFirst, bool gym) {
  if (!vMx) vMx = xSemaphoreCreateMutex();
  requestedAt = millis();
  wantFirst = isFirst;
  xSemaphoreTake(vMx, portMAX_DELAY);
  view = SetupView();
  view.gym = gym;
  want = 1;
  xSemaphoreGive(vMx);
}
void setupStop() { want = 2; }
bool setupOn() { return on; }
bool portalActive() { return on || want == 1; }

SetupView setupView() {
  if (!vMx) vMx = xSemaphoreCreateMutex();
  xSemaphoreTake(vMx, portMAX_DELAY);
  SetupView v = view;
  xSemaphoreGive(vMx);
  v.phones = on ? WiFi.softAPgetStationNum() : 0;
  v.left = on && !first && endAt ? ((int32_t)(endAt - millis()) > 0 ? (endAt - millis()) / 1000 : 0) : 0;
  return v;
}

// The networks in range: each name once with its strongest signal, strongest first, hidden ones left out.
// Serve the QR and DNS immediately. A scan already started by the join
// loop can supply the same results. Do not wait on the driver's long timeout.
static void scan() {
  seen.clear();
  scanAt = millis();
  scanning = WiFi.scanNetworks(true, false, false, 120) == WIFI_SCAN_RUNNING;
}
static void collectScan() {
  if (!scanning) return;
  int n = WiFi.scanComplete();
  if (n == WIFI_SCAN_RUNNING && millis() - scanAt < 6000) return;
  scanning = false;
  if (Serial) Serial.printf("Setup scan ms=%lu result=%d\n", (unsigned long)(millis() - scanAt), n);
  seen.clear();
  for (int i = 0; i < n; i++) {
    String s = WiFi.SSID(i);
    int r = WiFi.RSSI(i);
    if (!s.length()) continue;
    auto access = security(WiFi.encryptionType(i));
    auto it = std::find_if(seen.begin(), seen.end(), [&](const Seen &x) { return x.name == s; });
    if (it == seen.end()) seen.push_back({s, r, access});
    else {
      it->access = tr::mergeAccess(it->access, access);
      if (r > it->rssi) it->rssi = r;
    }
  }
  WiFi.scanDelete();
  std::sort(seen.begin(), seen.end(), [](const Seen &a, const Seen &b) { return a.rssi > b.rssi; });
  if (seen.size() > 25) seen.resize(25);
}

static String esc(const String &s) {
  String o;
  for (size_t i = 0; i < s.length(); i++) {
    char c = s[i];
    if (c == '&') o += "&amp;";
    else if (c == '<') o += "&lt;";
    else if (c == '>') o += "&gt;";
    else if (c == '"') o += "&quot;";
    else if (c == '\'') o += "&#39;";
    else o += c;
  }
  return o;
}

// Match Today (today_page.py and testers/dashboard.py) without any network assets.
// Stream the fixed markup straight from flash. Even 25 fully escaped SSIDs
// should never require a contiguous page-sized allocation on the stick.
static const char HEAD[] PROGMEM = R"HTML(<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Workout Buddy setup</title>
<style>
:root{color-scheme:light;--page:#f3f3f1;--bg:#fff;--ink:#191919;--dim:#5f5f5f;--line:#858585;
--bad:#b3261e;--acc:#2370cd;--on:#fff;--soft:#eef4fc;--good:#08734c}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--page:#101010;--bg:#1b1b1b;--ink:#efefef;
--dim:#a3a3a3;--bad:#ff8a80;--acc:#338ced;--on:#0b0b0b;--soft:#16243a;--good:#73e4b4}}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:auto;max-width:30rem;padding:12px 14px 32px;background:var(--page);color:var(--ink);
font:1rem/1.45 system-ui,-apple-system,sans-serif;overflow-wrap:anywhere;accent-color:var(--acc)}
header,.show,.link{display:flex;align-items:center;gap:8px}
header{font-size:1.2rem;font-weight:750;letter-spacing:-.03em;margin-bottom:12px}
main{background:var(--bg);border-radius:18px;padding:18px}
.tag{color:var(--dim);font-size:.875rem;font-weight:600}
h1{font-size:1.5rem;letter-spacing:-.025em;line-height:1.2;margin:6px 0 12px}
p{margin:10px 0}.note{font-size:.9375rem;color:var(--dim)}.ok{color:var(--good)}
#problem{color:var(--bad);font-weight:600}
label{display:block;font-weight:650;margin:16px 0 6px}
select,input:not([type=checkbox]),button,.action{display:block;width:100%;min-height:48px;
font:inherit;background:var(--bg);color:inherit;border:1px solid var(--line);border-radius:10px;padding:10px}
.show{margin:0;min-height:48px;font-weight:400}.show input{height:20px;width:20px;margin:0}
button,.action{font-weight:700;margin-top:14px;border:0;color:var(--on);background:var(--acc);
text-align:center;text-decoration:none;cursor:pointer}
.link{min-height:48px;justify-content:center;color:var(--acc);font-weight:600}
:focus-visible{outline:3px solid var(--acc);outline-offset:3px}
#progress:not(:empty){padding:14px;border-radius:12px;background:var(--soft)}
p:last-child{margin-bottom:0}
</style></head><body><header>
<svg aria-hidden="true" width="40" height="36" viewBox="0 0 44 40">
<path stroke="currentColor" stroke-width="4" stroke-linecap="round" d="M2 20h40M4 14v12M9 11v18M35 11v18M40 14v12"/>
<rect x="13" y="2" width="18" height="36" rx="3" fill="var(--acc)"/>
<rect x="15.5" y="5" width="13" height="20" rx="2" fill="#101b2c"/>
<path d="M19 12v2m6-2v2m-6 4q3 3 6 0M17 30h10" fill="none" stroke="white" stroke-width="2" stroke-linecap="round"/>
</svg>Buddy</header><main><div class=tag>)HTML";

// Only the setup network's own address is answered, including while joining another network.
static bool fromSetupNet() {
  web->sendHeader("Cache-Control", "no-store");
  web->sendHeader("Referrer-Policy", "no-referrer");
  if (web->client().localIP() == WiFi.softAPIP()) return true;
  web->send(403, "text/plain", "");
  return false;
}

static void beginPage() {
  xSemaphoreTake(vMx, portMAX_DELAY);
  String apName = view.name;
  xSemaphoreGive(vMx);
  web->setContentLength(CONTENT_LENGTH_UNKNOWN);
  web->send(200, "text/html; charset=utf-8", "");
  web->sendContent(HEAD, sizeof HEAD - 1);
  web->sendContent(esc(apName) + "</div>");
}

static void endPage() {
  web->sendContent("</main></body></html>");
  web->sendContent("");
}

static void sendSaved(const String &ssid, const String &pairLink, bool reached) {
  beginPage();
  web->sendContent("<p class=ok>Joined <bdi>" + esc(ssid) + "</bdi></p>");
  if (pairLink.length()) {
    web->sendContent("<h1>Pair your stick</h1><p>Wait for your phone to return to your usual Wi-Fi or mobile data.</p>"
                     "<p>Choose the same Google account you use with your coach.</p>"
                     "<a class=action rel=noreferrer href='" + esc(pairLink) + "'>Pair this stick</a>"
                     "<p class=note>Pair within 10 minutes. If this page closes, scan the new QR code on the stick.</p>");
  } else if (first && paired()) {
    // Booting with no saved networks doesn't necessarily mean a new account.
    web->sendContent("<h1>Wi-Fi saved</h1><p>Your paired stick will restart. "
                     "Return your phone to your usual Wi-Fi or mobile data.</p>");
  } else if (first) {
    web->sendContent("<h1>Watch for a pairing code</h1><p>The stick will restart and try again. "
                     "Once your phone is back online, scan the new code.</p>"
                     "<p>Choose the same Google account you use with your coach.</p>"
                     "<p class=note>If this network needs a sign-in page, try another Wi-Fi network.</p>");
  } else if (reached) {
    web->sendContent("<h1>Stick online</h1><p>Your stick reached Workout Buddy. "
                     "Close this page and return to your usual Wi-Fi or mobile data.</p>");
  } else if (paired()) {
    web->sendContent("<h1>Sign-in may be needed</h1><p>The stick couldn’t reach Workout Buddy.</p>"
                     "<p>If the venue needs a login, press <b>Front</b> when the stick offers sign-in.</p>"
                     "<p class=note>Scan the new QR code and tap <b>Join</b>. Allow 10 seconds. "
                     "After signing in on your phone, press <b>Side</b> to check Wi-Fi.</p>");
  } else {
    web->sendContent("<h1>Wi-Fi saved</h1><p>Once your phone is back online, open <b>Settings → Pair</b> "
                     "on the stick.</p><p>Choose the same Google account you use with your coach.</p>");
  }
  endPage();
}

static const char FORM[] PROGMEM = R"HTML(<form id=join method=post action=/save autocomplete=off>
<div id=controls>
<h1 id=title>Choose Wi-Fi for your stick</h1>
<p id=guide>Pick a 2.4 GHz network. Open networks need no password.</p>
<label for=pick>Wi-Fi network</label>
<select id=pick name=pick aria-describedby=guide>)HTML";

static const char FIELDS[] PROGMEM = R"HTML(<option data-kind=manual value="">Other network</option></select>
<div id=manual><label for=other>Other network name</label>
<input id=other type=text name=other maxlength=32 autocapitalize=none autocorrect=off spellcheck=false></div>
<div id=credentials><label for=pass id=prompt>Password (leave blank for open Wi-Fi)</label>
<input type=password id=pass name=pass minlength=8 maxlength=63 autocomplete=new-password
 autocapitalize=none autocorrect=off spellcheck=false aria-describedby=local>
<label class=show id=reveal hidden><input type=checkbox id=show> Show password</label>
<p class=note id=local>Your password goes only to this stick.</p></div>
<input type=hidden id=tz name=tz value="">
<button type=submit id=save>Connect and save</button>
<noscript><p>For a listed network, leave the other name blank. After connecting, check the stick if this page closes.</p></noscript>
<a class=link id=scan href=/scan>Scan again</a>
<p class=note>The stick saves your time zone when available.</p>
</div></form>
<h1 id=connecting hidden>Connecting…</h1><div role=status id=progress></div>
<script>
const el=id=>document.getElementById(id);
const form=el('join'), pick=el('pick'), other=el('other'), pass=el('pass');
try{el('tz').value=Intl.DateTimeFormat().resolvedOptions().timeZone||''}catch(e){}
const optional=el('prompt').textContent, title=el('title').textContent;
let busy=false;
function progress(){
  busy=true;
  pass.type='password';
  el('save').disabled=true;
  el('controls').hidden=true;
  el('problem').hidden=true;
  el('connecting').hidden=false;
  el('progress').textContent='Keep this page open while the stick connects. If it closes, check the stick for the next step.';
}
function choose(user){
  const option=pick.options[pick.selectedIndex], kind=option&&option.dataset.kind;
  const manual=kind==='manual', locked=kind==='locked';
  other.value=pass.value='';
  pass.type='password';
  el('show').checked=false;
  el('manual').hidden=other.disabled=!manual;
  other.required=manual;
  el('credentials').hidden=pass.disabled=!(manual||locked);
  pass.required=locked;
  el('prompt').textContent=locked?'Wi-Fi password':optional;
  el('title').textContent=locked?'Enter the password':manual?'Add a network':title;
  el('guide').hidden=manual||locked;
  el('save').hidden=!kind;
  busy=false;
  el('save').disabled=false;
  el('controls').hidden=false;
  el('connecting').hidden=true;
  el('progress').textContent='';
  if(user)el('problem').hidden=true;
  if(user && kind==='open'){
    if(form.requestSubmit)form.requestSubmit();
    else {progress();form.submit();}
  }else if(user && locked)pass.focus();
  else if(user && manual)other.focus();
}
form.onsubmit=e=>{if(busy)e.preventDefault();else progress();};
pick.onchange=()=>{if(!busy)choose(true);};
el('show').onchange=()=>{pass.type=el('show').checked?'text':'password';};
el('guide').textContent='Pick a 2.4 GHz network. Open networks connect and save immediately.';
for(let i=0;i<pick.options.length;i++){
  const option=pick.options[i];
  if(option.dataset.kind==='open')option.textContent+=' — joins now';
}
el('reveal').hidden=false;
window.onpageshow=()=>choose(false);
choose(false);
</script>)HTML";

static void sendPicker(const String &problem = "", const String &retryLocked = "") {
  beginPage();
  web->sendContent("<div role=alert id=problem>" + esc(problem) + "</div>");
  web->sendContent(FORM, sizeof FORM - 1);
  // Keep the failed protected network selected, never its password. An open
  // network needs a fresh, explicit choice to retry.
  String options = retryLocked.length() ? "<option value=\"\" disabled>Choose a network</option>" :
                                          "<option value=\"\" disabled selected>Choose a network</option>";
  for (const auto &x : seen) {
    const char *info = x.access == tr::Access::Open ? "data-kind=open" :
                       x.access == tr::Access::Password ? "data-kind=locked" : "disabled";
    const char *label = x.access == tr::Access::Open ? "Open" :
                        x.access == tr::Access::Password ? "Password" :
                        x.access == tr::Access::Mixed ? "Conflicting security" : "Unsupported security";
    String name = esc(x.name);
    const char *selected = x.access == tr::Access::Password && x.name == retryLocked ? " selected" : "";
    options += "<option " + String(info) + selected + " value=\"" + name + "\">" + name + " (" + label + ")</option>";
    if (options.length() >= 1024) { web->sendContent(options); options = ""; }
  }
  if (options.length()) web->sendContent(options);
  web->sendContent(FIELDS, sizeof FIELDS - 1);
  endPage();
}

// During the brief delay before shutdown a phone can reopen its captive
// window. Don't offer another save or repeat the one-time pairing URL.
static bool canPick() {
  if (!fromSetupNet()) return false;
  if (!restartAt && setupView().state != 4) return true;
  beginPage();
  web->sendContent("<h1>Wi-Fi saved</h1><p>Check the stick for the next step.</p>");
  endPage();
  return false;
}

static void sendScanning() {
  beginPage();
  web->sendContent("<h1>Looking for Wi-Fi…</h1><p role=status>The network list will appear here.</p>"
                   "<a class=link href=/>Check again</a><script>setTimeout(()=>location.replace('/'),1000)</script>");
  endPage();
}

static void handleRoot() {
  if (!canPick()) return;
  if (scanning) sendScanning();
  else sendPicker();
}

static void handleScan() {
  if (!canPick()) return;
  if (!scanning) scan();
  web->sendHeader("Location", "/");
  web->send(302, "text/plain", "");
}

static void handleOther() {   // a phone checking for a sign-in page, or anything typed: to the page
  if (!fromSetupNet()) return;
  web->sendHeader("Location", String("http://") + WiFi.softAPIP().toString() + "/");
  web->send(302, "text/plain", "");
}

static void takeZone(const String &z) {
  if (!z.length() || !tr::zoneNameOk(z.c_str())) return;
  const char *mine = tr::zoneForBrowser(z.c_str());
  testerSetZone(mine, tr::serviceZone(z.c_str()));   // unknown here: the clock has no zone yet (Settings > Time zone asks)
}

static void handleSave() {
  if (!fromSetupNet()) return;
  if (scanning) { sendScanning(); return; }
  if (restartAt || setupView().state == 4) { web->send(409, "text/plain", "Already saved."); return; }
  String ssid = web->arg("other");
  ssid.trim();
  if (!ssid.length()) ssid = web->arg("pick");
  String pass = web->arg("pass");
  auto access = tr::Access::Manual;
  for (const auto &x : seen) if (x.name == ssid) access = x.access;
  std::string reason = tr::checkAccess(access, pass.length() != 0);
  if (!reason.empty()) { sendPicker(reason.c_str()); return; }
  std::string bad = tr::checkNet(ssid.c_str(), pass.c_str());
  if (!bad.empty()) { sendPicker(bad.c_str()); return; }
  takeZone(web->arg("tz"));
  viewSet(3, ssid);
  WiFi.begin(ssid.c_str(), pass.length() ? pass.c_str() : nullptr);
  uint32_t t0 = millis();
  auto joined = [&]() { return WiFi.status() == WL_CONNECTED && WiFi.SSID() == ssid; };
  while (!joined() && millis() - t0 < 15000) delay(100);
  bool ok = joined();
  if (ok) {
    String why = netsKeep(ssid, pass);
    if (why.length()) { WiFi.disconnect(); viewSet(5, ssid, why); sendPicker(why); return; }
    String link = first ? pairFromSetup() : String();
    if (link.length()) {
      sendSaved(ssid, link, false);
      viewSet(4, ssid);
      endAt = millis() + 3000;
      if (!endAt) endAt = 1;
      return;
    }
    bool reached = false;
    if (!first && paired()) {
      viewSet(7, ssid);
      reached = setupServiceReachable() && joined();
      xSemaphoreTake(vMx, portMAX_DELAY);
      view.probeFailed = !reached;
      xSemaphoreGive(vMx);
    }
    viewSet(4, ssid);
    sendSaved(ssid, "", reached);
    if (first) { restartAt = millis() + 3000; if (!restartAt) restartAt = 1; }
    else { endAt = millis() + 4000; if (!endAt) endAt = 1; }
    return;
  }
  WiFi.disconnect();   // the station stops trying; the setup network stays
  String retry = pass.length() ? "Check the Wi-Fi password and try again." : "Check the network and try again.";
  viewSet(5, ssid, retry);
  sendPicker("Could not join " + ssid + ". " + retry, access == tr::Access::Password ? ssid : String());
}

static String randomPass() {
  String p = wp::setupPassword([]() { return esp_random(); }).c_str();
  return p;
}

static void stopNow() {
  scanning = false;
  if (routing) {
    WiFi.AP.enableNAPT(false);
    routing = false;
  }
  if (web) { web->stop(); delete web; web = nullptr; }
  dns.stop();
  WiFi.softAPdisconnect(true);
  WiFi.mode(WIFI_STA);
  on = false;
  first = false;
  endAt = 0;
}

static void startLocalPage();
static void startNow(bool isFirst) {
  if (on) stopNow();
  first = isFirst;
  bool gym = !isFirst && setupView().gym;
  IPAddress resolver = WiFi.dnsIP();
  if (gym && (!wifiUp() || !uint32_t(resolver))) {
    viewSet(2, "", "Join Wi-Fi with DNS first.");
    return;
  }
  uint8_t mac[6] = {0};
  esp_read_mac(mac, ESP_MAC_WIFI_STA);
  char nm[32];
  snprintf(nm, sizeof nm, "Workout Buddy %02X%02X", mac[4], mac[5]);
  if (WiFi.status() != WL_CONNECTED) {   // not joined: stop trying meanwhile (the page's Save joins)
    WiFi.disconnect();
    delay(50);
  }
  WiFi.mode(WIFI_STA);
  String pass = randomPass();            // the radio is on, so esp_random() is the chip's true random numbers
  WiFi.mode(WIFI_AP_STA);
  if (!WiFi.softAP(nm, pass.c_str(), gym ? WiFi.channel() : 1, 0, 1)) {
    WiFi.mode(WIFI_STA);
    xSemaphoreTake(vMx, portMAX_DELAY);
    view.state = 2;
    view.why = "the setup network did not start";
    xSemaphoreGive(vMx);
    return;
  }
  delay(100);
  if (gym) {
    // Give the one phone the venue's resolver. Never serve our setup page or wildcard
    // DNS on this network. The browser negotiates TLS directly with the venue.
    int block = coach::hotspotBlock(WiFi.localIP()[0], resolver[0]);
    IPAddress ip(block, block == 192 ? 168 : 28, 71, 1);
    IPAddress lease = ip;
    lease[3] = 2;
    if (!wifiUp() || !WiFi.AP.config(ip, ip, IPAddress(255,255,255,0), lease, resolver) ||
        !WiFi.AP.enableNAPT(true)) {
      stopNow();
      viewSet(2, "", "Try Phone relay.");
      return;
    }
    routing = true;
  } else {
    // Explicitly restore the setup address after a previous routed session.
    IPAddress ip(192, 168, 4, 1);
    if (!WiFi.AP.config(ip, ip, IPAddress(255,255,255,0), IPAddress(192,168,4,2), ip)) {
      stopNow();
      viewSet(2, "", "Try Wi-Fi setup again.");
      return;
    }
    startLocalPage();
  }
  on = true;
  startedAt = millis();
  endAt = isFirst ? 0 : startedAt + (gym ? 180000 : SETUP_MS);
  if (!endAt && !isFirst) endAt = 1;
  xSemaphoreTake(vMx, portMAX_DELAY);
  view.state = 1;
  view.name = nm;
  view.pass = pass;
  view.tried = "";
  view.why = "";
  xSemaphoreGive(vMx);
  if (Serial) Serial.printf("Setup QR ready ms=%lu\n", (unsigned long)(millis() - requestedAt.load()));
  if (!gym) scan();
}

static void startLocalPage() {
  dns.setErrorReplyCode(DNSReplyCode::NoError);
  dns.start(53, "*", WiFi.softAPIP());
  web = new WebServer(80);
  web->on("/", HTTP_GET, handleRoot);
  web->on("/save", HTTP_POST, handleSave);
  web->on("/scan", HTTP_GET, handleScan);
  web->onNotFound(handleOther);
  web->begin();
}

void portalNetWork() {
  if (!vMx) vMx = xSemaphoreCreateMutex();
  int w = want.exchange(0);
  if (w) {
    if (w == 1) startNow(wantFirst);
    else if (on) { stopNow(); viewSet(6); }
  }
  if (!on) return;
  if (routing) {
    if (!wifiUp()) { stopNow(); viewSet(2, "", "Wi-Fi lost. Rejoin first."); return; }
  } else {
    collectScan();
    dns.processNextRequest();
    web->handleClient();
  }
  if (restartAt && (int32_t)(millis() - restartAt) >= 0) { delay(200); ESP.restart(); }
  if (endAt && (int32_t)(millis() - endAt) >= 0) {
    bool kept;
    xSemaphoreTake(vMx, portMAX_DELAY);
    kept = view.state == 4;
    xSemaphoreGive(vMx);
    stopNow();
    viewSet(kept ? 4 : 6);   // the screen says "kept" or "ended" (app_tester.cpp)
  }
}
