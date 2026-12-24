// screen.cpp: the off-screen picture, the lettering, the drawing pieces every app uses (the simulator's
// look: status line, title, rows, hint lines), the backlight (dim, dark, the wake light), the message from
// the page (/show), short flashes ("Sent / Power") and the ringing alarm's screen.
#include "ui.h"
#include "screen.h"
#include "screen_idle.h"
#include "fonts_data.h"
#include "text_plain.h"

M5Canvas gCanvas(&M5.Display);
uint16_t gInk = 0;
String gPreview;
uint32_t gPreviewUntil = 0;

// ------------------------------------------------------------------ fonts
// Smooth fonts at the simulator's sizes, loaded the first time each is used (small tables each; the
// letters themselves stay in the program's flash).
struct VFont {
  int px;
  bool bold;
  const uint8_t *data;
  size_t len;
  bool loaded = false;
  lgfx::PointerWrapper wrap;
  lgfx::VLWfont font;
  VFont(int p, bool b, const uint8_t *d, size_t l) : px(p), bold(b), data(d), len(l) {}
};
#define F(n, p, b) VFont(p, b, VLW_##n, sizeof(VLW_##n))
static VFont FONTS[] = {F(R13, 13, false), F(R14, 14, false), F(R15, 15, false), F(R16, 16, false),
                        F(B13, 13, true),  F(B14, 14, true),  F(B15, 15, true),  F(B16, 16, true),
                        F(B18, 18, true),  F(B20, 20, true),  F(B22, 22, true),  F(B36, 36, true),
                        F(B40, 40, true),  F(B56, 56, true)};
#undef F

static void useFont(int px, bool bold) {
  VFont *best = nullptr;
  for (auto &f : FONTS) {   // the exact size and weight, else the nearest size of that weight
    if (f.bold != bold) continue;
    if (!best || abs(f.px - px) < abs(best->px - px)) best = &f;
  }
  if (!best->loaded) {
    best->wrap.set(best->data, best->len);
    best->loaded = best->font.loadFont(&best->wrap);
  }
  if (best->loaded) gCanvas.setFont(&best->font);
  else gCanvas.setFont(&fonts::Font2);
}

// ------------------------------------------------------------------ texts that did not fit
static std::vector<String> overflows;
static void noteOverflow(const String &s, int w, int room) {
  if (overflows.size() >= 12) return;
  String e = s + " (" + w + " > " + room + ")";
  for (auto &o : overflows) if (o == e) return;
  overflows.push_back(e);
}
String overflowJson() {
  String j = "[";
  for (size_t i = 0; i < overflows.size(); i++) {
    String e = overflows[i];
    e.replace("\\", "\\\\");
    e.replace("\"", "\\\"");
    j += (i ? ",\"" : "\"") + e + "\"";
  }
  return j + "]";
}

// The text with any letter the fonts lack replaced by its plain form (text_plain.h): never dropped.
static String drawable(const String &s) {
  if (tp::allDrawable(std::string(s.c_str()))) return s;
  return String(tp::plain(std::string(s.c_str())).c_str());
}

int textW(const String &s0, int px, bool bold) {
  String s = drawable(s0);
  useFont(px, bold);
  return gCanvas.textWidth(s);
}

String ellipsize(const String &s, int px, bool bold, int maxW) {
  String t = s;
  // a long text: start from a piece that can't be narrower than the room (a letter is at least 2 pixels
  // wide), so a 2,000-letter text is not measured letter by letter (that froze the screen and the page)
  if ((int)t.length() > maxW) {
    t = t.substring(0, maxW);
    while (t.length() > 1 && ((uint8_t)t[t.length() - 1] & 0xC0) == 0x80) t.remove(t.length() - 1);
    if (t.length() && ((uint8_t)t[t.length() - 1] & 0xC0) == 0xC0) t.remove(t.length() - 1);
  } else if (textW(s, px, bold) <= maxW) return s;
  while (t.length() > 1 && textW(t + "\xE2\x80\xA6", px, bold) > maxW) {
    t.remove(t.length() - 1);
    while (t.length() > 1 && ((uint8_t)t[t.length() - 1] & 0xC0) == 0x80) t.remove(t.length() - 1);   // a whole letter
    if (t.length() && ((uint8_t)t[t.length() - 1] & 0xC0) == 0xC0) t.remove(t.length() - 1);
  }
  t.trim();
  return t + "\xE2\x80\xA6";
}

int txt(const String &s0, int x, int y, int px, bool bold, uint16_t color, Align align, int maxW) {
  if (!s0.length()) return 0;
  String s = drawable(s0);
  useFont(px, bold);
  int w = gCanvas.textWidth(s);
  int room = maxW >= 0 ? maxW : (align == LEFT ? lay::W - x - 2 : align == RIGHT ? x - 2 : lay::W - 4);
  String t = s;
  if (w > room + 1) {
    noteOverflow(s, w, room);
    t = ellipsize(s, px, bold, room);
    useFont(px, bold);
    w = gCanvas.textWidth(t);
  }
  gCanvas.setTextColor(gInk ? gInk : color);
  gCanvas.setTextDatum(align == LEFT ? baseline_left : align == RIGHT ? baseline_right : baseline_center);
  gCanvas.drawString(t, x, y);
  gCanvas.setTextDatum(top_left);
  return w;
}

std::vector<String> wrapText(const String &s, int px, bool bold, int maxW) {
  std::vector<String> lines;
  int start = 0, n = s.length();
  for (;;) {   // each paragraph (split at line breaks), then its words
    int nl = s.indexOf('\n', start);
    int end = nl < 0 ? n : nl;
    String cur;
    int i = start;
    while (i < end) {
      int sp = s.indexOf(' ', i);
      if (sp < 0 || sp > end) sp = end;
      String word = s.substring(i, sp);
      i = sp + 1;
      if (!word.length()) continue;
      String t = cur.length() ? cur + " " + word : word;
      if (!cur.length() || textW(t, px, bold) <= maxW) cur = t;
      else { lines.push_back(cur); cur = word; }
    }
    lines.push_back(cur);
    if (nl < 0) break;
    start = nl + 1;
  }
  while (!lines.empty() && !lines.back().length()) lines.pop_back();
  return lines;
}

// ------------------------------------------------------------------ backlight
static uint32_t lastPress = 0;
static uint8_t litLevel = 255;   // what the backlight is set to now
static bool dark = false;
static sidle::DarkClock darkClock;   // how long the screen has been dark without a break (screen_idle.h)
static const char *lightName = "lit";

static uint8_t fullLevel() {
  static const uint8_t L[6] = {0, 30, 70, 120, 180, 255};
  return L[S.brightness > 5 ? 5 : (S.brightness < 1 ? 1 : S.brightness)];
}

// Called twice at a start (2026-12-13): first for the start screen, with the rotation and brightness read early
// (update_screen.cpp), then by setup() once every setting is read. The picture is made the first time only.
void screenBegin() {
  M5.Display.setRotation(S.rotation);
  if (!gCanvas.getBuffer()) {
    gCanvas.setColorDepth(16);
    // Workout Buddy can start Bluetooth while Wi-Fi is live. Keep the 64 KiB
    // canvas out of the internal heap from boot, before it fragments.
    const bool external = WB_TESTER && psramFound();
    gCanvas.setPsram(external);
    if (!gCanvas.createSprite(M5.Display.width(), M5.Display.height())) {
      gCanvas.setPsram(!external);
      gCanvas.createSprite(M5.Display.width(), M5.Display.height());
    }
  }
  gCanvas.setTextWrap(false);
  lastPress = millis();
  M5.Display.setBrightness(fullLevel());
}

// The Bluetooth app needs about 100 KB of the chip's fast memory (measured 2026-12-01: free working memory
// 109,936 -> 10,780 bytes when it started), so while it is open the screen's picture (64 KB) moves to the
// slower 8 MB memory (PSRAM), and back afterwards. Main loop, holding the lock.
void screenCanvasInPsram(bool psram) {
  gCanvas.deleteSprite();
  gCanvas.setPsram(psram);
  if (!gCanvas.createSprite(M5.Display.width(), M5.Display.height())) {
    gCanvas.setPsram(true);
    gCanvas.createSprite(M5.Display.width(), M5.Display.height());
  }
  gCanvas.setTextWrap(false);
}

void screenPressed() { darkClock.pressed(dark, millis()); lastPress = millis(); dark = false; }
bool screenBackToClockDue() { return darkClock.due(millis()); }
uint32_t screenDarkForMs() { return darkClock.darkFor(millis()); }
void screenSleepNow() { lastPress = millis() - 3600000UL; }
void screenSetIdle(uint32_t ms) { lastPress = millis() - ms; }
bool screenIsDark() { return dark; }
static uint32_t glanceUntil = 0;
void screenGlance(uint32_t ms) { glanceUntil = millis() + ms; if (!glanceUntil) glanceUntil = 1; }
uint32_t sinceLastPress() { return millis() - lastPress; }
const char *screenLight() { return lightName; }

// Called every loop: how bright the backlight should be now.
//  `onClock`: the clock app is showing; `awake`: something must stay lit (ringing, recording, message).
void screenBacklight(bool onClock, bool awake, float wake) {
  uint32_t idle = millis() - lastPress;
  uint32_t dimAt = onBattery() ? DIM_MS_BATTERY : DIM_MS, darkAt = onBattery() ? DARK_MS_BATTERY : DARK_MS;
  uint8_t full = fullLevel(), want;
  lightName = "lit";
  if (awake || idle < dimAt) want = full, dark = false;
  else if (idle < darkAt) want = full / 4 + 1, dark = false, lightName = "dim";
  else if (onClock && S.clockLit && !onBattery()) want = full / 4 + 1, dark = false, lightName = "dim";   // "Clock lit: Dim"
  else want = 0, dark = true, lightName = "dark";
  if (dark && glanceUntil) {   // a press in the dark: shown dimly for a moment, still counted as dark
    if ((int32_t)(millis() - glanceUntil) < 0) want = 24, lightName = "glance";
    else glanceUntil = 0;
  }
  if (wake > 0) {   // wake light: the screen at full brightness while it warms up
    want = 255;
    dark = false;
    lightName = "wake";
  }
  darkClock.dark(dark, millis());
  if (want != litLevel) {
    litLevel = want;
    M5.Display.setBrightness(want);
  }
}

// ------------------------------------------------------------------ messages and flashes
static String msgText;
static uint32_t msgUntil = 0;
static bool msgAnswer = false;   // the message is a spoken conversion's answer (drawn large)
static String flashA, flashB;
static uint32_t flashUntil = 0;

void showAnswer(const String &answer, uint32_t seconds) {
  showMessage(answer, seconds);
  Lock l;
  msgAnswer = true;
}

void showMessage(const String &text, uint32_t seconds) {
  Lock l;
  msgText = text;
  msgAnswer = false;
  if (seconds < 1) seconds = 1;
  if (seconds > 86400) seconds = 86400;
  msgUntil = millis() + seconds * 1000;
  if (!msgUntil) msgUntil = 1;
  lastPress = millis();   // light the screen for it
  dark = false;
  darkClock.dark(false, millis());   // a break in the dark: the 15 minutes start again
}
bool messageShowing() {
  if (msgUntil && (int32_t)(millis() - msgUntil) >= 0) msgUntil = 0;
  return msgUntil != 0;
}
void messageClear() { msgUntil = 0; }
String messageText() { return messageShowing() ? msgText : String(); }

void flash(const String &a, const String &b, uint32_t ms) {
  Lock l;
  flashA = a;
  flashB = b;
  flashUntil = millis() + ms;
  if (!flashUntil) flashUntil = 1;
}
String flashText() {
  if (!flashUntil || (int32_t)(millis() - flashUntil) >= 0) return String();
  return flashB.length() ? flashA + " / " + flashB : flashA;
}

// "1,000 MXN = 50.78 USD (rate of Nov 28)": each side on its own line, as large as fits.
static void drawAnswer() {
  const int W = lay::W;
  gCanvas.fillScreen(col::BG);
  drawStatus();
  drawTitle("Answer");
  String a = msgText, b, note;
  int k = a.indexOf(" (");
  if (k > 0) { note = a.substring(k + 1); a = a.substring(0, k); }
  k = a.indexOf(" = ");
  if (k > 0) { b = a.substring(k + 3); a = a.substring(0, k); }
  if (!b.length()) {   // not the usual shape: wrapped, large
    auto l = wrapText(msgText, 18, true, W - 8);
    for (size_t i = 0; i < l.size() && i < 6; i++) txt(l[i], W / 2, 70 + i * 23, 18, true, col::TEXT, CENTER);
  } else {
    static const int SIZES[] = {26, 22, 20, 18, 16, 15, 14};
    int px = 14;
    for (int p : SIZES) if (textW(a, p, true) <= W - 6 && textW(b, p, true) <= W - 6) { px = p; break; }
    txt(a, W / 2, 80, px, true, col::DIM, CENTER);
    txt("=", W / 2, 80 + px + 6, px, true, col::DIM, CENTER);
    txt(b, W / 2, 80 + 2 * (px + 6) + 4, px, true, col::WHITE, CENTER);
    if (note.length()) txt(note, W / 2, 168, 14, false, col::WARN, CENTER);
  }
  drawHints("Any press: close");
}

void drawMessage() {
  if (msgAnswer) { drawAnswer(); return; }
  gCanvas.fillScreen(col::BG);
  drawStatus();
  drawTitle("Message");
  int px = 16, lineH = 20;
  bool bold = true;
  std::vector<String> lines = wrapText(msgText, px, bold, lay::W - 8);
  if (lines.size() > 6) { px = 14; lineH = 17; bold = false; lines = wrapText(msgText, px, bold, lay::W - 8); }
  for (int i = 0; i < (int)lines.size() && 60 + i * lineH <= lay::BOTTOM; i++) txt(lines[i], 4, 60 + i * lineH, px, bold, col::TEXT);
  drawHints("Any press: close");
}

void drawFlash() {
  if (!flashUntil) return;
  if ((int32_t)(millis() - flashUntil) >= 0) { flashUntil = 0; return; }
  int n = flashB.length() ? 2 : 1;
  int h = 20 + n * 22;
  int y = (int)((lay::TOP + lay::BOTTOM) / 2.0f - h / 2.0f + 0.5f);
  fillRound(6, y, lay::W - 12, h, 8, col::FLASH_BG);
  uint16_t ink = gInk;
  gInk = 0;
  // each line at 16 px, or the largest of 15, 14, 13 that fits its box (2026-12-09: "get them off first" was cut)
  auto fit = [](const String &t, bool bold) {
    for (int px = 16; px > 13; px--)
      if (textW(t, px, bold) <= lay::W - 20) return px;
    return 13;
  };
  txt(flashA, lay::W / 2, y + 27, fit(flashA, n == 1), n == 1, col::INK, CENTER, lay::W - 20);
  if (n == 2) txt(flashB, lay::W / 2, y + 49, fit(flashB, true), true, col::INK, CENTER, lay::W - 20);
  gInk = ink;
}

// The ringing alarm: a warm yellow screen that pulses, the time, and what the buttons do.
void drawRing(int round) {
  float p = (sinf(millis() / 250.0f) + 1) / 2;
  gCanvas.fillScreen(gCanvas.color565(255, 170 + 50 * p, 40 + 40 * p));
  const int W = lay::W;
  txt("Alarm", W / 2, 40, 22, true, col::INK, CENTER);
  time_t t = nowT();
  struct tm lt;
  localtime_r(&t, &lt);
  String s = fmtTime12(lt.tm_hour, lt.tm_min);
  String hm = s.substring(0, s.length() - 3), ap = s.substring(s.length() - 2);
  int a = textW(hm, 40, true), b = textW(ap, 14, true), x0 = (W - a - b - 3) / 2;
  txt(hm, x0, 100, 40, true, col::INK, LEFT, W - 4 - b - 3);
  txt(ap, x0 + a + 3, 100, 14, true, col::INK, LEFT, W - x0 - a - 4);
  gCanvas.fillRect(10, 140, W - 20, 2, col::INK);
  txt("Press = snooze", W / 2, 172, 16, true, col::INK, CENTER);
  txt("Hold = stop", W / 2, 196, 16, true, col::INK, CENTER);
  if (round > 0) txt("Round " + String(round + 1) + " of 3", W / 2, 226, 14, false, rgb(0x33, 0x33, 0x33), CENTER);
}

// The screen, as it is, to the display.
void screenPush() { gCanvas.pushSprite(0, 0); }

// ------------------------------------------------------------------ drawing pieces
void fillRound(int x, int y, int w, int h, int r, uint16_t c) { gCanvas.fillSmoothRoundRect(x, y, w, h, r, c); }

static void bolt(int x, int y, uint16_t c) {
  gCanvas.fillTriangle(x + 4, y, x, y + 7, x + 3, y + 7, c);
  gCanvas.fillTriangle(x + 4, y, x + 3, y + 7, x + 3, y + 5, c);
  gCanvas.fillTriangle(x + 3, y + 5, x + 6, y + 5, x + 2, y + 12, c);
  gCanvas.fillTriangle(x + 3, y + 5, x + 3, y + 7, x + 2, y + 12, c);
}
static void wifiBars(int x, int y, uint16_t c) {
  int rssi = wifiSignal();
  int bars = !wifiUp() ? 0 : rssi > -60 ? 4 : rssi > -67 ? 3 : rssi > -75 ? 2 : 1;
  for (int i = 0; i < 4; i++) gCanvas.fillRect(x + i * 3, y + 9 - i * 3, 2, 3 + i * 3, i < bars ? c : col::LINE);
}
static void envelope(int x, int y, uint16_t c) {
  gCanvas.drawRect(x, y, 12, 9, c);
  gCanvas.drawLine(x + 1, y + 1, x + 6, y + 5, c);
  gCanvas.drawLine(x + 6, y + 5, x + 11, y + 1, c);
}
static void bell(int x, int y, uint16_t c) {
  gCanvas.fillSmoothCircle(x + 5, y + 5, 4, c);
  gCanvas.fillRect(x + 1, y + 5, 9, 4, c);
  gCanvas.fillRect(x, y + 9, 11, 2, c);
  gCanvas.fillRect(x + 4, y + 11, 3, 2, c);
}
static void noteSign(int x, int y, uint16_t c) {
  gCanvas.fillEllipse(x + 3, y + 10, 3, 2, c);
  gCanvas.fillRect(x + 5, y, 2, 10, c);
  gCanvas.fillRect(x + 5, y, 4, 2, c);
  gCanvas.fillRect(x + 7, y, 2, 4, c);
}

// The status line: the time at the left; from the right: battery %, plugged in, Wi-Fi, notes waiting,
// alarm set, sound playing.
void drawStatus() {
  const int W = lay::W;
  uint16_t fg = gInk ? gInk : col::TEXT;
  String left = "--:--";
  if (gTimeKnown) {
    time_t t = nowT();
    struct tm lt;
    localtime_r(&t, &lt);
    int h = lt.tm_hour % 12;
    char b[8];
    snprintf(b, sizeof b, "%d:%02d", h ? h : 12, lt.tm_min);
    left = b;
  }
  int lw = txt(left, 3, 14, 14, true, fg);
  int x = W - 2;
  String bat = gPower.percent >= 0 ? String(gPower.percent) + "%" : String("--");
  uint16_t bc = (gPower.percent >= 0 && gPower.percent < 15 && !gPower.plugged) ? col::WARN : fg;
  x -= txt(bat, x, 14, 13, true, bc, RIGHT) + 1;
  if (gPower.plugged) { x -= 6; bolt(x, 3, fg); x -= 3; }
  x -= 11;
  wifiBars(x, 3, fg);
  x -= 4;
  int q = notesWaiting();
  if (q) {
    x -= txt(String(q), x, 14, 13, true, fg, RIGHT) + 1;
    x -= 12;
    envelope(x, 4, fg);
    x -= 4;
  }
  if (alarmNext()) { x -= 10; bell(x, 2, fg); x -= 4; }
  if (soundState().playing) { x -= 9; noteSign(x, 2, fg); x -= 3; }
  if (x < 3 + lw + 3) noteOverflow("status line", 3 + lw + 3 + (W - x), W);
  gCanvas.fillRect(0, 18, W, 1, col::LINE);
}

void drawTitle(const String &t, int room) {
  for (int px = 16; px >= 14; px--)
    if (textW(t, px, true) <= room) { txt(t, 4, lay::TITLE_Y, px, true, col::TEXT, LEFT, room); return; }
  txt(ellipsize(t, 14, true, room), 4, lay::TITLE_Y, 14, true, col::TEXT, LEFT, room);
}

void drawHints(const char *a, const char *b, const char *c) {
  gCanvas.fillRect(0, 181, lay::W, 1, col::LINE);
  const char *l[3] = {a, b, c};
  for (int i = 0; i < 3; i++) {
    if (!l[i] || !*l[i]) continue;
    String s = l[i];
    int y = 197 + i * 19;
    int k = s.indexOf(':');
    if (k > 0) {
      String key = s.substring(0, k + 1), rest = s.substring(k + 1);
      int kw = txt(key, 4, y, 14, false, col::HINT_KEY, LEFT, lay::W - 6);
      txt(rest, 4 + kw, y, 14, false, col::HINT, LEFT, lay::W - 6 - kw);
    } else txt(s, 4, y, 14, false, col::HINT);
  }
}

// (2026-12-09, version C of the Lift result screen) one or two hint lines with the divider 19 px lower (y 200), the same
// spacing as drawHints: the third line's room goes to the content above.
void drawHintsLow(const char *a, const char *b) {
  gCanvas.fillRect(0, 200, lay::W, 1, col::LINE);
  const char *l[2] = {a, b};
  for (int i = 0; i < 2; i++) {
    if (!l[i] || !*l[i]) continue;
    String s = l[i];
    int y = 216 + i * 19;
    int k = s.indexOf(':');
    if (k > 0) {
      String key = s.substring(0, k + 1), rest = s.substring(k + 1);
      int kw = txt(key, 4, y, 14, false, col::HINT_KEY, LEFT, lay::W - 6);
      txt(rest, 4 + kw, y, 14, false, col::HINT, LEFT, lay::W - 6 - kw);
    } else txt(s, 4, y, 14, false, col::HINT);
  }
}

static void tick(int x, int y, uint16_t c) {   // a check mark
  gCanvas.drawWideLine(x, y + 5, x + 3, y + 8, 1.0f, c);
  gCanvas.drawWideLine(x + 3, y + 8, x + 9, y + 1, 1.0f, c);
}

static void fitScroll(ListView &lv, const Row *rows, int n, int bottom) {
  if (lv.chosen >= n) lv.chosen = 0;
  if (lv.top > lv.chosen) lv.top = lv.chosen;
  for (;;) {
    int s = 0;
    for (int i = lv.top; i <= lv.chosen; i++) s += rows[i].h;
    if (s <= bottom - lay::TOP || lv.top >= lv.chosen) break;
    lv.top++;
  }
}

int rowY(const ListView &lv, const Row *rows, int n, int idx, int bottom) {
  int y = lay::TOP;
  for (int i = lv.top; i < n; i++) {
    if (y + rows[i].h > bottom) return -1;
    if (i == idx) return y;
    y += rows[i].h;
  }
  return -1;
}

bool drawList(ListView &lv, const Row *rows, int n, int bottom) {
  const int W = lay::W;
  lv.count = n;
  if (n == 0) return false;
  fitScroll(lv, rows, n, bottom);
  int total = 0;
  for (int i = 0; i < n; i++) total += rows[i].h;
  bool scrolling = total > bottom - lay::TOP;
  int right = scrolling ? W - 6 : W - 2;
  int y = lay::TOP;
  for (int i = lv.top; i < n; i++) {
    const Row &r = rows[i];
    int h = r.h;
    if (y + h > bottom) break;
    bool on = i == lv.chosen;
    if (on) fillRound(2, y + 1, right - 2, h - 2, 4, col::SEL);
    int base = r.sub.length() ? y + 18 : y + (h + 1) / 2 + 5;
    int vw = r.value.length() ? textW(r.value, 14, false) : r.mark ? 10 : 0;
    int nameRoom = right - 6 - (vw ? vw + 6 : 0) - 4;
    txt(r.name, 6, base, 14, false, on ? col::WHITE : (r.color ? r.color : col::TEXT), LEFT, nameRoom);
    if (r.value.length())
      txt(r.value, right - 4, base, 14, false, on ? col::WHITE : (r.valueColor ? r.valueColor : col::DIM), RIGHT, right - 10);
    if (r.mark) tick(right - 13, base - 9, on ? col::WHITE : col::OK);
    if (r.sub.length()) txt(r.sub, 7, y + 36, 14, false, on ? col::SUB_ON : col::DIM, LEFT, right - 12);
    y += h;
  }
  if (scrolling) {   // the thin scroll mark: where the chosen row is in the whole list
    int trackH = bottom - lay::TOP - 4;
    int markH = trackH * 2 / n;
    if (markH < 10) markH = 10;
    float pos = n > 1 ? (float)lv.chosen / (n - 1) : 0;
    gCanvas.fillRect(W - 3, lay::TOP + 2, 2, trackH, col::LINE);
    gCanvas.fillRect(W - 4, lay::TOP + 2 + (int)((trackH - markH) * pos), 4, markH, col::HINT);
  }
  return scrolling;
}

bool drawListScreen(const String &title, ListView &lv, const Row *rows, int n, const char *h1, const char *h2,
                    const char *h3, int bottom, bool showCount) {
  gCanvas.fillScreen(col::BG);
  drawStatus();
  bool scrolling = drawList(lv, rows, n, bottom);
  int room = lay::W - 8;
  if (scrolling && showCount) {   // "3/26" beside the title
    int cw = txt(String(lv.chosen + 1) + "/" + String(n), lay::W - 4, lay::TITLE_Y, 13, false, col::DIM, RIGHT, 40);
    room = lay::W - 4 - cw - 6 - 4;
  }
  drawTitle(title, room);
  drawHints(h1, h2, h3);
  return scrolling;
}

String fmtTime12(int hour, int minute) {
  char b[12];
  int h = hour % 12;
  snprintf(b, sizeof b, "%d:%02d %s", h ? h : 12, minute, hour < 12 ? "AM" : "PM");
  return b;
}

String fmtMinSec(uint32_t s) {
  char b[12];
  snprintf(b, sizeof b, "%lu:%02lu", (unsigned long)(s / 60), (unsigned long)(s % 60));
  return b;
}
