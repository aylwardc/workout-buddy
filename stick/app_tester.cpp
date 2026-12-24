
// Lift and the clock: Settings, the Wi-Fi list, the setup network's screen, Pair, the time zone list.
//
// Settings: Wi-Fi (the networks kept; each added through the setup page), Pair / Paired as..., Forget pairing, Check
// for update, Lift files, Time zone, Version, Battery. Plain words; nothing here names a person or a server of anyone's.
//
// The first screen at a start (testerFirstScreen): no network kept: the setup network (it stays on until one is
// kept, then the stick restarts); a network kept but not paired: Pair; else the clock.
#include "config.h"
#include "ui.h"
#include "screen.h"
#include "lift.h"
#include "tester.h"
#include "tester_relay.h"
#include "tester_rules.h"
#include "tz_table.h"
#include "settings_rows.h"
#include "stick_painter.h"
#include "sys_screens.h"

static void lines(const String &s, int x, int y, int px, bool bold, uint16_t c, int maxLines, int step) {
  auto l = wrapText(s, px, bold, lay::W - 8);
  for (size_t i = 0; i < l.size() && (int)i < maxLines; i++) txt(l[i], x, y + i * step, px, bold, c);
}
static String qrEsc(const String &s) {
  String o;
  for (size_t i = 0; i < s.length(); i++) { if (strchr("\\;,:\"", s[i])) o += '\\'; o += s[i]; }
  return o;
}
static void qrBox(const String &text) {   // a QR code on white (a code needs a light border all round)
  gCanvas.fillRect(0, 21, lay::W, 141, col::WHITE);
  gCanvas.qrcode(text.c_str(), 0, 24, lay::W, 1, false);
}

// ------------------------------------------------------------------ the setup network's screen
static void drawSetup(const SetupView &v, bool first) {
  gCanvas.fillScreen(col::BG);
  drawStatus();
  if (v.state == 7) {
    StickPainter p;
    ssc::drawWifiCheck(p, ssc::WifiStep::Checking);
    return;
  }
  if (v.state == 1 || v.state == 5) {
    StickPainter p;
    if (v.phones) ssc::drawWifiPhone(p, v.gym, first, v.state == 5, v.left);
    else {
      qrBox("WIFI:T:WPA;S:" + qrEsc(v.name) + ";P:" + qrEsc(v.pass) + ";;");
      ssc::drawWifiCode(p, v.name.c_str(), v.pass.c_str(), v.gym, first, v.left);
    }
    return;
  }
  drawTitle(v.gym ? "Gym sign-in" : "Wi-Fi setup");
  if (v.state == 0) lines("Preparing Wi-Fi. QR code next.", 4, 70, 15, false, col::DIM, 4, 20);
  else if (v.state == 2) lines("Could not start: " + v.why, 4, 70, 14, false, col::WARN, 4, 19);
  else if (v.state == 3) {
    txt("Connecting...", 4, 70, 15, false, col::DIM);
    lines(v.tried, 4, 92, 16, true, col::TEXT, 3, 20);
  } else if (v.state == 4) {
    txt("Wi-Fi saved", 4, 70, 15, false, col::OK);
    lines(v.tried, 4, 92, 16, true, col::TEXT, 3, 20);
    if (first) txt(pairView().phase == PAIR_SHOWN ? "Pair on phone" : "Restarting...", 4, 160, 15, false, col::DIM);
    else if (paired()) txt("Checking next...", 4, 160, 14, false, col::DIM);
  } else txt("Ended", 4, 70, 15, false, col::DIM);
  drawHints(nullptr, nullptr, first ? (v.state == 4 ? "" : "Hold Side: later") : "Side: back");
}

static App *pairApp();
struct SetupApp : App {
  SetupApp() : App("Wi-Fi setup") {}
  bool first = false, gym = false, checking = false, probeFailed = false;
  String target;
  uint32_t previousConn = 0, checkAt = 0;
  void open() override {
    checking = false;
    previousConn = netConnId();
    target = gym ? wifiName() : String();
    setupStart(first, gym);
  }
  void close() override { setupStop(); first = false; }
  void check(bool failed = false) {
    // End the hotspot before expecting a direct signed service reply.
    setupStop();
    checkAt = millis();
    probeFailed = failed;
    checking = true;
  }
  ssc::WifiStep step() const {
    bool same = !setupOn() && netConnId() != previousConn && wifiUp() && target.length() && wifiName() == target;
    return ssc::wifiStep(same, wifiVerified(), millis() - checkAt, probeFailed);
  }
  void draw() override {
    if (!checking) { drawSetup(setupView(), first); return; }
    gCanvas.fillScreen(col::BG);
    drawStatus();
    StickPainter p;
    ssc::drawWifiCheck(p, step());
  }
  void tick() override {
    if (checking) {
      if (millis() - checkAt >= 90000) appGo(settingsApp());
      return;
    }
    SetupView v = setupView();
    if (first && v.state == 4 && !setupOn() && pairView().phase == PAIR_SHOWN) { appGo(pairApp()); return; }
    if (!first && v.state == 4) {
      if (setupOn()) return;  // let the phone receive the Save response before the hotspot closes
      target = v.tried;
      if (paired()) check(v.probeFailed);
      else { appGo(settingsApp()); flash("Wi-Fi", "kept"); }
    } else if (v.state == 6) {
      if (gym && paired()) check();
      else appGo(settingsApp());
    }
  }
  void front() override {
    if (!checking || step() != ssc::WifiStep::OfferLogin) return;
    // A slow or blocked service is only a hint. Share the link on explicit request.
    gym = true;
    open();
  }
  void side() override {
    if (first) return;
    if (!checking && gym && paired() && setupView().state == 1) check();
    else appGo(settingsApp());
  }
  bool sideHold() override { appGo(first ? appClock() : settingsApp()); return true; }
  bool busy() override { return true; }   // lit and awake while the page may be used
};
static SetupApp &setupInstance() { static SetupApp a; return a; }
static App *setupApp(bool first, bool gym = false) {
  setupInstance().first = first;
  setupInstance().gym = gym;
  return &setupInstance();
}
void openWifiSetup() { appGo(setupApp(false)); }

// ------------------------------------------------------------------ Pair
static void drawPair(const PairView &v) {
  gCanvas.fillScreen(col::BG);
  drawStatus();
  if (v.phase == PAIR_SHOWN) {
    qrBox(v.url);
    StickPainter sp;
    ssc::drawPairCode(sp, v.code.c_str(), v.note.c_str(), v.left);
    return;
  }
  drawTitle("Pair");
  switch (v.phase) {
    case PAIR_WAIT_NET:
      if (!netsCount()) lines("No Wi-Fi kept. Add one in Settings > Wi-Fi first.", 4, 66, 15, false, col::WARN, 5, 19);
      else lines("Waiting for Wi-Fi...", 4, 66, 15, false, col::DIM, 3, 19);
      drawHints(nullptr, nullptr, "Side: back");
      break;
    case PAIR_ASKING:
      lines("Getting a pairing code...", 4, 66, 15, false, col::DIM, 4, 19);
      drawHints(nullptr, nullptr, "Side: back");
      break;
    case PAIR_DONE:
      txt("Paired as", 4, 66, 15, false, col::OK);
      lines(pairedWho(), 4, 88, 15, true, col::TEXT, 3, 19);
      lines("Same account as your coach?", 4, 150, 14, false, col::DIM, 2, 17);
      drawHints("Front: done", nullptr, "Side: back");
      break;
    case PAIR_FAILED:
      txt("Not paired", 4, 66, 16, true, col::WARN);
      lines(v.why, 4, 88, 14, false, col::TEXT, 5, 18);
      drawHints("Front: try again", nullptr, "Side: back");
      break;
    default:
      txt("...", 4, 66, 15, false, col::DIM);
      drawHints(nullptr, nullptr, "Side: back");
  }
}

struct PairApp : App {
  PairApp() : App("Pair") {}
  void open() override { if (pairView().phase != PAIR_SHOWN) pairBegin(); }
  void close() override { pairEnd(); }
  void draw() override { drawPair(pairView()); }
  void front() override {
    int p = pairView().phase;
    if (p == PAIR_DONE) appGo(appClock());
    else if (p == PAIR_FAILED) pairBegin();
  }
  void side() override { appGo(settingsApp()); }
  bool busy() override { int p = pairView().phase; return p == PAIR_ASKING || p == PAIR_SHOWN || p == PAIR_WAIT_NET; }
};
static App *pairApp() { static PairApp a; return &a; }

// ------------------------------------------------------------------ the Wi-Fi list
struct WifiApp : App {
  WifiApp() : App("Wi-Fi") {}
  ListView list;
  std::vector<KeptNet> kept;
  bool ask = false;   // "Forget <name>?": Front again forgets
  void open() override { kept = netsKept(); list.reset(kept.size() + 1); ask = false; }
  void draw() override {
    Row rows[8];
    int n = kept.size();
    String on = wifiUp() ? wifiName() : String();
    for (int i = 0; i < n && i < 7; i++) {
      rows[i] = Row(kept[i].name.c_str(), kept[i].name == on ? "On it" : "");
      if (ask && list.chosen == i) rows[i] = Row("Forget " + kept[i].name + "?", "", col::BAD);
    }
    rows[n] = Row("Add a network", "", col::OK);
    if (ask) drawListScreen("Wi-Fi", list, rows, n + 1, "Front: yes, forget", "Side: no", nullptr);
    else drawListScreen("Wi-Fi", list, rows, n + 1, list.chosen == n ? "Front: setup page" : "Front: forget",
                        "Side: next row", "Hold Side: back");
  }
  void front() override {
    int n = kept.size();
    if (list.chosen == n) {
      if (n >= tr::NETS_MAX) { flash("5 kept", "forget one first"); return; }
      appGo(setupApp(false));
      return;
    }
    if (!ask) { ask = true; return; }
    ask = false;
    netForgetKept(kept[list.chosen].name);
    flash("Forgotten", kept[list.chosen].name);
    open();
  }
  void side() override { if (ask) { ask = false; return; } list.next(); }
  bool sideHold() override { ask = false; appGo(settingsApp()); return true; }
};
static App *wifiApp() { static WifiApp a; return &a; }

// ------------------------------------------------------------------ the time zone list (tester_rules.h: tz_table.h's, corrected)
struct ZoneApp : App {
  ZoneApp() : App("Time zone") {}
  ListView list;
  void open() override {
    list.reset(tr::zoneCount());
    for (int i = 0; i < tr::zoneCount(); i++) if (!strcmp(S.tz, tr::zoneNameAt(i))) list.chosen = i;
  }
  void draw() override {
    static Row rows[tr::ZONES_MAX];
    for (int i = 0; i < tr::zoneCount(); i++) {
      String z = tr::zoneNameAt(i);
      int sl = z.lastIndexOf('/');
      rows[i] = Row(sl >= 0 ? z.substring(sl + 1) : z);
      rows[i].name.replace("_", " ");
      rows[i].mark = !strcmp(S.tz, tr::zoneNameAt(i));
    }
    drawListScreen("Time zone", list, rows, tr::zoneCount(), "Front: use this", "Side: next row", "Hold Side: back");
  }
  void front() override {
    const char *z = tr::zoneNameAt(list.chosen);
    if (!z) return;
    testerSetZone(z, z);
    flash("Time zone", z);
    appGo(settingsApp());
  }
  void side() override { list.next(); }
  bool sideHold() override { appGo(settingsApp()); return true; }
};
static App *zoneApp() { static ZoneApp a; return &a; }

// ------------------------------------------------------------------ Settings
struct SettingsApp : App {
  SettingsApp() : App("Settings") {}
  enum { WIFI, PAIR, FORGET, UPDATE, FILES, TZ, VERSION, BATT, CONTROL, PHONE, GYM, STANDBY, AUTO_RELAY,
         COUNT };
  ListView list;
  int info = -1;            // a details page (PAIR when paired, UPDATE, VERSION, BATT)
  bool askForget = false, askFiles = false;
  int openAt = -1;
  void open() override {
    list.set(COUNT);
    if (openAt >= 0) list.chosen = openAt;
    openAt = -1;
    info = -1;
    askForget = askFiles = false;
  }
  void tick() override {
    if (info == CONTROL && coachLaunchCalibration()) appGo(liftApp());
  }
  bool busy() override {
    return (info == CONTROL && coachSeconds()) ||
           (info < 0 && list.chosen == PHONE && relayEnabled() && !relayReady());
  }
  void close() override { coachClose(); info = -1; askForget = askFiles = false; }
  static String signalWord() {
    if (!netsCount()) return "None kept";
    if (!wifiUp()) return "Off";
    int r = wifiSignal();
    return r > -60 ? "Good" : r > -70 ? "Fair" : "Weak";
  }
  static String zoneShort() {
    if (!S.tz[0]) return "Not set";
    String t = S.tz;
    int slash = t.lastIndexOf('/');
    if (slash >= 0) t = t.substring(slash + 1);
    t.replace("_", " ");
    return t;
  }
  static String battery() { return gPower.percent >= 0 ? String(gPower.percent) + "%" : String("?"); }

  void drawInfo() {
    gCanvas.fillScreen(col::BG);
    drawStatus();
    if (info == CONTROL) {
      drawTitle("Coach control");
      unsigned left = coachSeconds();
      String prompt = coachPrompt();
      if (!left) lines("Control ended", 4, 64, 15, true, col::DIM, 2, 19);
      else {
        txt(fmtMinSec(left), 4, 58, 16, true, col::OK);
        lines(prompt == "calibrate" ? String("Start guided calibration?") :
              prompt.length() ? "Install " + prompt + " and restart?" :
              String("Coaches can sync, scan, change radios and brightness."),
              4, 86, 14, false, col::TEXT, 6, 17);
      }
      if (left && !prompt.length() && relayEnabled())
        txt("Phone: " + relayStatus(), 4, 186, 14, true, col::TEXT);
      drawHints(left && prompt.length() ? "Front: confirm" : "Front: back", "Side: stop");
      return;
    }
    if (info == UPDATE) {
      drawTitle("Update");
      String w = doorCheckWords();
      if (!w.length()) w = "Checking...";
      lines(w, 4, 66, 16, true, col::TEXT, 4, 21);
      txt("Running version", 4, 160, 14, false, col::DIM);
      txt(WB_VERSION, 4, 178, 14, false, col::TEXT);
    } else if (info == PAIR) {
      drawTitle("Paired");
      txt("Paired as", 4, 60, 15, false, col::DIM);
      lines(pairedWho(), 4, 80, 15, true, col::TEXT, 3, 19);
      lines("To pair with another account, Forget pairing first.", 4, 142, 13, false, col::DIM, 3, 16);
    } else if (info == VERSION) {
      drawTitle("Version");
      txt("Program", 4, 60, 15, false, col::DIM);
      txt(WB_VERSION, 4, 79, 15, false, col::TEXT);
      txt("Name", 4, 104, 15, false, col::DIM);
      txt(stickName(), 4, 123, 15, false, col::TEXT);
      if (strcmp(WB_FLAVOUR, "release")) txt("Test build", 4, 148, 15, false, col::WARN);
    } else {
      drawTitle("Battery");
      txt(battery(), 4, 60, 15, false, col::TEXT);
      txt(gPower.charging ? "Charging" : gPower.plugged ? "Plugged in" : "On battery", 4, 79, 15, false, col::DIM);
    }
    drawHints("Front: back", "Side: back");
  }
  void draw() override {
    if (info >= 0) { drawInfo(); return; }
    Row rows[COUNT];
    rows[WIFI] = Row("Wi-Fi", signalWord());
    if (paired()) {
      rows[PAIR] = Row("Paired as");
      rows[PAIR].sub = pairedWho();
      rows[PAIR].h = 44;
    } else rows[PAIR] = Row("Pair", "", col::WARN);
    rows[FORGET] = askForget ? Row("Forget pairing?", "", col::BAD) : Row("Forget pairing", "", paired() ? 0 : col::DIM);
    rows[UPDATE] = Row("Check for update");
    int files = liftFileCount();
    rows[FILES] = askFiles ? Row(srow::filesAsk(files).c_str(), "", col::BAD) : Row("Lift files", String(files));
    rows[TZ] = Row("Time zone", zoneShort(), 0);
    if (!S.tz[0]) rows[TZ].valueColor = col::WARN;
    rows[VERSION] = Row("Version", WB_VERSION + 4);   // "1212-1548" (the year is in Version's page)
    rows[BATT] = Row("Battery", battery());
    rows[PHONE] = Row("Phone relay", relayStatus());
    rows[AUTO_RELAY] = Row("Auto relay", relayAuto() ? "On" : "Off");
    rows[GYM] = Row("Gym sign-in", wifiVerified() ? "Online" : "", wifiUp() ? 0 : col::DIM);
    unsigned standby = coachStandby();
    rows[STANDBY] = Row("Coach standby", standby ? fmtMinSec(standby) : String(coachEco() ? "Eco" : "Auto"));
    rows[CONTROL] = Row("Coach control", "", paired() ? 0 : col::DIM);
    static const char *const HINT[COUNT] = {"Front: open", "Front: pair", "Front: forget", "Front: check",
                                            "Front: delete all", "Front: change", "Front: details", "Front: details", "Front: allow 5 min", "Front: start", "Front: share 3 min", "Front: on 30 min", "Front: change"};
    const char *h = HINT[list.chosen];
    if (list.chosen == STANDBY && standby) h = "Front: use Eco";
    if (list.chosen == STANDBY && coachEco()) h = "Front: use Auto";
    if (list.chosen == PHONE && relayEnabled()) h = "Front: stop";
    if (list.chosen == PAIR && paired()) h = "Front: details";
    if (askForget && list.chosen == FORGET) drawListScreen(title, list, rows, COUNT, "Front: yes, forget", "Side: no",
                                                           "Sets stay on your sheet");
    else if (askFiles && list.chosen == FILES)
      drawListScreen(title, list, rows, COUNT, srow::FILES_ASK_HINTS[0], srow::FILES_ASK_HINTS[1], "Sent sets stay on your sheet");
    else drawListScreen(title, list, rows, COUNT, h, "Side: next row", "Hold Side: menu");
  }
  void front() override {
    if (info == CONTROL && coachSeconds() && coachPrompt().length()) { coachConfirm(); return; }
    if (info >= 0) { coachClose(); info = -1; return; }
    if (list.chosen != FORGET) askForget = false;
    if (list.chosen != FILES) askFiles = false;
    switch (list.chosen) {
      case WIFI: appGo(wifiApp()); break;
      case PAIR: if (paired()) info = PAIR; else appGo(pairApp()); break;
      case FORGET:
        if (!paired()) { flash("Not paired", ""); break; }
        if (!askForget) { askForget = true; break; }
        askForget = false;
        pairForget();
        flash("Pairing", "forgotten");
        break;
      case STANDBY:
        if (!paired()) { flash("Pair first", ""); break; }
        coachToggleStandby();
        break;
      case GYM:
        if (!wifiUp()) { flash("Join Wi-Fi", "first"); break; }
        appGo(setupApp(false, true));
        break;
      case AUTO_RELAY:
        if (!relaySetAuto(!relayAuto())) flash("Not saved", "try again");
        else flash("Auto relay", relayAuto() ? "On in Lift" : "Manual only");
        break;
      case PHONE:
        if (!paired()) { flash("Pair first", ""); break; }
        relayEnable(!relayEnabled());
        break;
      case CONTROL:
        if (!paired()) { flash("Pair first", ""); break; }
        coachOpen(); info = CONTROL; break;
      case UPDATE: doorCheckNow(); info = UPDATE; break;
      case FILES: {
        int files = liftFileCount();
        if (!askFiles) {
          if (files > 0) askFiles = true;
          else flash("Lift files", "none on the stick");
          break;
        }
        askFiles = false;
        int k = liftDelete(-1);
        if (k < 0) flash("Busy", "try again");
        else flash(srow::filesDone(k).c_str(), srow::FILES_DONE_2);
        break;
      }
      case TZ: appGo(zoneApp()); break;
      case VERSION: case BATT: info = list.chosen; break;
    }
  }
  void side() override {
    if (askForget || askFiles) { askForget = askFiles = false; return; }
    if (info >= 0) { coachClose(); info = -1; } else list.next();
  }
  bool sideHold() override {
    if (askForget || askFiles) { askForget = askFiles = false; return true; }
    if (info >= 0) { coachClose(); info = -1; return true; }
    return false;
  }
};
static SettingsApp &settingsInstance() { static SettingsApp a; return a; }
App *settingsApp() { return &settingsInstance(); }
App *settingsAppAt(int row) { settingsInstance().openAt = row; return &settingsInstance(); }

// ------------------------------------------------------------------ the first screen
void testerScreensBegin() {}   // (tester_service.cpp's start: nothing to show before Wi-Fi is read)
void testerFirstScreen() {
  if (!netsCount()) appGo(setupApp(true));
  else if (!paired()) appGo(pairApp());
}

// ------------------------------------------------------------------ the test page's previews (POST /preview)
// The testers' screens with made-up words: nothing is started, nothing asked of the service.
bool testerPreview(const String &what) {
  uint32_t left = (gPreviewUntil - millis()) / 1000 + 290;
  if (what == "setup" || what == "setupfirst" || what == "setupfail") {
    SetupView v;
    v.state = what == "setupfail" ? 5 : 1;
    v.name = "Workout Buddy AB12";
    v.pass = "abcd2345";
    v.left = what == "setupfirst" ? 0 : left;
    drawSetup(v, what == "setupfirst");
    return true;
  }
  if (what.startsWith("pair")) {
    PairView v;
    v.phase = what == "pairasking" ? PAIR_ASKING : what == "pairfailed" ? PAIR_FAILED : what == "pairwait" ? PAIR_WAIT_NET
            : PAIR_SHOWN;
    v.code = "K7Q2M4XD";
    v.url = String(SERVICE_URL) + "/pair?c=K7Q2M4XD";
    v.left = left;
    if (what == "pairnote") v.note = ssc::NOT_INVITED;
    if (v.phase == PAIR_FAILED) v.why = "Time ran out (10 minutes). Start again.";
    drawPair(v);
    return true;
  }
  return false;
}
