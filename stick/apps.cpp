// apps.cpp: the list of apps, moving between them, and the two screens every other app hangs from: the
// clock (home screen) and the menu.
//
// To add an app: write app_<name>.cpp with a class derived from App (ui.h) and a function returning its
// one instance (see app_sounds.cpp), declare that function in ui.h, and add it to MENU_APPS below.
#include "ui.h"

#include "tester.h"
const AppMaker MENU_APPS[] = {liftApp, settingsApp};   // the testers' program: Lift and Settings only
const int MENU_COUNT = sizeof(MENU_APPS) / sizeof(MENU_APPS[0]);
// TEST ONLY (POST /open): an app of the menu by its title, or nullptr.
App *appByTitle(const String &t) {
  for (int i = 0; i < MENU_COUNT; i++) if (t.equalsIgnoreCase(MENU_APPS[i]()->title)) return MENU_APPS[i]();
  return nullptr;
}

static App *current = nullptr;

App *appCurrent() { return current; }
const char *appName() { return current ? current->title : ""; }

bool gOpenedByPerson = false;
void appGo(App *a) {
  if (a == current) return;
  if (current) current->close();
  current = a;
  current->open();
}

void appBack() {
  if (current == appClock()) return;
  appGo(current == appMenu() ? appClock() : appMenu());
}

// ------------------------------------------------------------------ the clock
static const char *const WEEKDAYS[] = {"Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"};
static const char *const MONTHS[] = {"January", "February", "March",     "April",   "May",      "June",
                                     "July",    "August",   "September", "October", "November", "December"};

// The testers' clock: the time and date, then what needs doing (no Wi-Fi kept, no time zone, not paired, sets
// waiting to go up). Nothing about alarms, sounds or notes: the testers' program has none.
struct ClockApp : App {
  ClockApp() : App("Clock") {}
  void draw() override {
    const int W = lay::W;
    gCanvas.fillScreen(col::BG);
    drawStatus();
    if (!gTimeKnown) {
      txt("--:--", W / 2, 72, 40, true, col::TEXT, CENTER);
      txt("Time not set", W / 2, 98, 16, true, col::WARN, CENTER);
      txt("(needs Wi-Fi)", W / 2, 117, 14, false, col::WARN, CENTER);
    } else {
      time_t t = nowT();
      struct tm lt;
      localtime_r(&t, &lt);
      String s = fmtTime12(lt.tm_hour, lt.tm_min);
      String hm = s.substring(0, s.length() - 3), ap = s.substring(s.length() - 2);
      int a = textW(hm, 40, true), b = textW(ap, 14, true), x0 = (W - a - b - 3 + 1) / 2;
      txt(hm, x0, 72, 40, true, col::TEXT, LEFT, W - 4 - b - 3);
      txt(ap, x0 + a + 3, 72, 14, true, col::TEXT, LEFT, W - x0 - a - 4);
      txt(WEEKDAYS[lt.tm_wday], W / 2, 96, 16, false, col::TEXT, CENTER);
      txt(String(MONTHS[lt.tm_mon]) + " " + lt.tm_mday, W / 2, 115, 16, false, col::TEXT, CENTER);
    }
    int y = 138;
    auto line = [&](const String &l, uint16_t c) {
      for (auto &w : wrapText(l, 14, false, W - 8)) { if (y > 190) return; txt(w, W / 2, y, 14, false, c, CENTER); y += 17; }
      y += 2;
    };
    if (!S.tz[0]) line(gTimeKnown ? "UTC: time zone not set" : "Time zone not set", col::WARN);
    if (!netsCount()) line("No Wi-Fi kept", col::WARN);
    else if (!wifiUp()) line("Wi-Fi: not joined", col::DIM);
    String sv = serviceLine();
    if (sv.length()) line(sv, paired() ? col::TEXT : col::WARN);
    drawHints("Front: menu", nullptr, "Side: screen off");
  }
  void front() override;
  void side() override { screenSleepNow(); }   // dark by hand (a press on a dark screen lights it again)
};

App *appClock() { static ClockApp a; return &a; }

// ------------------------------------------------------------------ the menu
struct MenuApp : App {
  MenuApp() : App("Menu") {}
  ListView list;
  void open() override { list.set(MENU_COUNT); }   // back from an app: still on that app's row
  void draw() override {
    Row rows[12];
    for (int i = 0; i < MENU_COUNT && i < 12; i++) rows[i] = Row(MENU_APPS[i]()->title);
    drawListScreen("Menu", list, rows, MENU_COUNT, "Front: open", "Side: next", "Hold Side: clock");
  }
  void front() override {   // opened by the person (gOpenedByPerson: Lift asks about calibration only then)
    gOpenedByPerson = true;
    appGo(MENU_APPS[list.chosen]());
    gOpenedByPerson = false;
  }
  void side() override { list.next(); }
};

static MenuApp &menuInstance() { static MenuApp a; return a; }
App *appMenu() { return &menuInstance(); }

void ClockApp::front() {   // from the clock the menu starts at its first row
  menuInstance().list.reset(MENU_COUNT);
  appGo(appMenu());
}
