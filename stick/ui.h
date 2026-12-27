// ui.h: the screen picture and the pieces every app draws with (status line, title, rows, hint lines),
// and the shape of an app.
//
// Everything is drawn into one off-screen picture the size of the screen (gCanvas) and pushed whole, so
// nothing flickers and the page can serve a copy of it (/screen.bmp).
//

// tried: the same positions, colours and text sizes. Text is drawn with smooth fonts made from Liberation
// Sans at the simulator's exact pixel sizes (fonts_data.h, made by tools/make_fonts.py). Positions are
// given like the simulator's: x, and y = the line the letters sit on (their baseline).
#pragma once
#include <M5Unified.h>
#include "shared.h"

extern M5Canvas gCanvas;

// Colours (RGB565), the simulator's.
constexpr uint16_t rgb(uint8_t r, uint8_t g, uint8_t b) { return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3); }
namespace col {
const uint16_t BG = rgb(0, 0, 0);
const uint16_t TEXT = rgb(0xec, 0xec, 0xec);
const uint16_t DIM = rgb(0x9a, 0xa0, 0xa6);
const uint16_t LINE = rgb(0x3a, 0x3f, 0x47);
const uint16_t SEL = rgb(0x1f, 0x5f, 0xd1);       // the chosen row
const uint16_t HINT_KEY = rgb(0x8f, 0xba, 0xff);  // "Front:" in a hint line
const uint16_t HINT = rgb(0xc9, 0xcc, 0xd1);      // the rest of a hint line
const uint16_t WARN = rgb(0xff, 0xb6, 0x48);      // orange
const uint16_t OK = rgb(0x7f, 0xd8, 0x8f);        // green
const uint16_t BAD = rgb(0xff, 0x8a, 0x80);       // "Delete this remote"
const uint16_t REC = rgb(0xff, 0x6b, 0x6b);       // "Recording"
const uint16_t WHITE = rgb(0xff, 0xff, 0xff);
const uint16_t SUB_ON = rgb(0xdb, 0xe6, 0xff);    // a second line inside the chosen row
const uint16_t FLASH_BG = rgb(0xf2, 0xf2, 0xf2);
const uint16_t INK = rgb(0x11, 0x11, 0x11);       // dark text on a light background
}  // namespace col

// Layout (pixels), upright 135 x 240, the simulator's numbers.
namespace lay {
const int W = 135, H = 240;
const int TOP = 42;        // first row
const int BOTTOM = 177;    // rows end here; the hint lines start below
const int ROW_H = 27;
const int TITLE_Y = 36;    // the title's baseline
}  // namespace lay

enum Align : uint8_t { LEFT, CENTER, RIGHT };

// --------------------------------------------------------------- text
// Draws `s` at size `px` (13, 14, 15, 16 any text, regular or bold; 18, 20, 22, 26 bold only; 36, 40, 56 bold,
// only digits, ' ', ':' and '-'), its
// baseline at y. `maxW` = room in pixels (-1: up to the screen's edge); text that would not fit is cut
// with "..." and noted (GET /state "overflow"). Returns the width drawn.
int txt(const String &s, int x, int y, int px, bool bold, uint16_t color, Align align = LEFT, int maxW = -1);
int textW(const String &s, int px, bool bold);
// Words broken into lines no wider than maxW at that size.
std::vector<String> wrapText(const String &s, int px, bool bold, int maxW);
String ellipsize(const String &s, int px, bool bold, int maxW);
extern uint16_t gInk;   // when not 0, every text is drawn in this colour (the wake light's dark ink)
String overflowJson();  // texts that did not fit since the start, for GET /state

// --------------------------------------------------------------- drawing pieces
void screenSleepNow();   // the clock's Side press: screen dark at once
void screenSetIdle(uint32_t ms);   // as if the last press was `ms` ago (dims / goes dark from there)
void screenCanvasInPsram(bool psram);   // the screen's picture in the slower memory (Bluetooth needs the fast)
void screenGlance(uint32_t ms);    // a dark screen shown dimly for a moment (what a press in the dark did); stays "dark"
void drawStatus();
void drawTitle(const String &t, int room = lay::W - 8);
// Up to three hint lines; the part up to ":" in blue ("Front:"), the rest grey. nullptr / "" = none.
void drawHints(const char *a, const char *b = nullptr, const char *c = nullptr);
// One or two hint lines with the divider at y 200 (the Lift result screen, version C): content may reach y 196.
void drawHintsLow(const char *a, const char *b = nullptr);
void fillRound(int x, int y, int w, int h, int r, uint16_t c);
String fmtTime12(int hour, int minute);        // "6:30 AM"
String fmtMinSec(uint32_t seconds);            // "1:07"

// --------------------------------------------------------------- lists of rows
struct Row {
  String name, value, sub;   // sub: a second line (give the row h = 44 then)
  uint16_t color = 0;        // the name's colour (0 = normal)
  uint16_t valueColor = 0;
  uint8_t h = lay::ROW_H;
  bool mark = false;         // a tick at the right ("already learned")
  Row() {}
  Row(const String &n, const String &v = String(), uint16_t c = 0) : name(n), value(v), color(c) {}
};

struct ListView {
  int count = 0;
  int chosen = 0;
  int top = 0;     // first row on screen (worked out by drawList)
  void next() { if (count) chosen = (chosen + 1) % count; }
  void set(int n) { count = n; if (chosen >= n) chosen = 0; }
  void reset(int n) { count = n; chosen = 0; top = 0; }
};

// Draws the rows from lay::TOP down to `bottom`, the chosen one highlighted, scrolled so it shows; a thin
// scroll mark at the right when they don't all fit. Returns true when they don't all fit.
bool drawList(ListView &lv, const Row *rows, int n, int bottom = lay::BOTTOM);
// The y of row `idx` as drawn by drawList (or -1 if not on screen).
int rowY(const ListView &lv, const Row *rows, int n, int idx, int bottom = lay::BOTTOM);
// A whole list screen: status line, title (with "3/26" at its right when the list scrolls), rows, hints.
// Returns true when the list scrolls.
bool drawListScreen(const String &title, ListView &lv, const Row *rows, int n, const char *h1, const char *h2,
                    const char *h3, int bottom = lay::BOTTOM, bool showCount = true);

// --------------------------------------------------------------- an app
// One file each. The program calls these; an app never waits for anything (no delays, no network).
struct App {
  const char *title;
  explicit App(const char *t) : title(t) {}
  virtual ~App() {}
  virtual void open() {}            // shown
  virtual void close() {}           // left
  virtual void tick() {}            // once every loop while shown
  virtual void draw() = 0;          // draw into gCanvas (status line, title, rows, hints)
  virtual void front() {}           // Front pressed
  virtual void frontHold() {}       // Front held 0.7 s (the app's big action)
  virtual void frontRelease() {}    // Front let go after a hold
  virtual void side() {}            // Side pressed (normally: next row)
  // Side held 0.7 s. Return false to let the program go back (to the menu, or from the menu to the clock).
  virtual bool sideHold() { return false; }
  virtual void sideRepeat() {}      // Side still held: called every SIDE_RUN_MS after the hold (time setting)
  // True while the app must not be left for the clock after a minute without a press (recording, learning).
  virtual bool busy() { return false; }
  // True while the app must not be left for the clock even though the screen may go dark (an armed door
  // alarm). Normally the same as busy().
  virtual bool keepOnScreen() { return busy(); }
  // True where holding Front records (the clock, Ask Claude): the microphone is switched on as soon as
  // Front goes down, so it has settled by the time the hold starts the recording (note.cpp).
  virtual bool talks() { return false; }
  // True where a press on a dark screen does its job at once instead of only lighting the screen (the
  // Bluetooth app's media remote: Front, while watching a film in the dark).
  virtual bool actsInDark(bool front) { return false; }
};

// The program's list of apps (apps.cpp), and moving between them.
App *appClock();
App *appMenu();
void appGo(App *a);      // open another app
extern bool gOpenedByPerson;   // true only while the menu opens the app the person chose (apps.cpp)
App *appByTitle(const String &t);   // test only (POST /open): a menu app by its title
void appBack();          // hold Side: app -> menu, menu -> clock
App *appCurrent();
// The apps on the menu, in order. A new app: make its file (with a function returning its one instance,
// like soundsApp()), then add that function to MENU_APPS in apps.cpp.
typedef App *(*AppMaker)();
extern const AppMaker MENU_APPS[];
extern const int MENU_COUNT;
App *soundsApp();
App *alarmApp();
App *remoteApp();
App *askApp();
// After a recording was let go on the clock or in Ask Claude: Ask Claude follows it (Sending, Thinking,
// the reply). Does nothing for a recording thrown away (too short).
void askAfterRecording(bool fromClock);
App *settingsApp();
App *settingsAppAt(int row);   // Settings, opened with that row chosen (settings_rows.h; coming back from Phone link)
// Phone link (app_phonelink.cpp; Settings > "Phone link (test)" since 2026-12-09): opens its screen, or says why not
// (a flash) and returns false
bool phoneLinkOpen();
App *cardsApp();
App *guardApp();
App *btApp();
App *liftApp();     // app_lift.cpp: Lift (trial), the motion recorder
App *timerApp();
void guardShowApp();
// The recording screen the clock shows too (app_ask.cpp).
bool noteScreenShowing();
void drawNoteScreen();
// A look at a screen that normally comes with sound, without the sound (POST /preview, for checking the
// screens from service): "ring", "ring2", "recording", "sending", "sent", "saved", "wake" or "" (none).
extern String gPreview;
extern uint32_t gPreviewUntil;
// app_settings.cpp: the setup network's screen (state 0 starting, 1 on, 2 could not start)
void drawSetupScreen(const String &pass, uint32_t left, int phones, bool help, int state, const String &why);


// connecting a coach app. The code lives only in memory while its screen shows.
enum CoachPhase : uint8_t { COACH_NONE, COACH_ASKING, COACH_SHOWN, COACH_ENDED, COACH_FAILED };
struct CoachView {
  int phase = COACH_NONE;
  String shown, link;   // only while COACH_SHOWN
  uint32_t left = 0;    // seconds left
  String why;           // COACH_FAILED: the reason, a few words
};
void coachCodeAsk();          // main loop: ask service for a (new) code
void coachCodeForget();       // main loop: the screen left; the code overwritten
CoachView coachCodeView();    // main loop
bool coachCodeShowing();      // a real code is on the screen now (GET /screen.bmp refuses then)
void coachCodeNetWork();      // network task
void drawCoachScreen(const CoachView &v);   // coachcode.cpp; also POST /preview screen=coach...

// app_cards.cpp: asked for from afar (web.cpp)
bool cardOpenFromAfar(const std::string &title);
String cardViewJson();
