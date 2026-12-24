

// through a Painter (stick_painter.h); the host test test_sysscreen.cpp draws the very same code into pictures with the
// stick's own fonts and checks each text fits. Plain words, the stick's own fonts and colours, no picture files.
//
//   the start screen      from power-on until the first app is drawn: "Workout Buddy", the version, "Starting"
//   updating              while a new program comes down: "Updating", a bar and a percentage, how much, "Don't unplug"
//   restarting            the new program is written and checked: "Restarting", "Don't unplug"
//   failed or refused     what went wrong in plain words, "Nothing changed"; then back to what was on the screen
//   updated               once, after the restart into the new program: "Updated to <version>"
//
// Screen: 135 x 240 upright; every text's y is its baseline. The status line (above y 18) is drawn by the caller on
// every screen here but the start screen (at the start the time and the battery are not known yet).
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <string>
#include <vector>
#include "lift_screens.h"   // lsc::Painter, the inks and the hint lines (the same drawing pieces as the Lift screens)

namespace ssc {

using lsc::Painter;
const int W = 135;

// whole percent of an update that has come (100 only when all of it has)
inline int percent(uint32_t got, uint32_t size) {
  if (!size) return 0;
  if (got >= size) return 100;
  int p = (int)((uint64_t)got * 100 / size);
  return p > 99 ? 99 : p;
}
// "1.2 of 2.7 MB" (megabytes of 1,000,000 bytes, one decimal)
inline std::string amount(uint32_t got, uint32_t size) {
  char b[40];
  if (got > size) got = size;
  snprintf(b, sizeof b, "%.1f of %.1f MB", got / 1e6, size / 1e6);
  return b;
}

// words broken into lines no wider than maxW at that size
inline std::vector<std::string> wrap(Painter &p, const std::string &s, int px, bool bold, int maxW) {
  std::vector<std::string> out;
  std::string cur;
  size_t i = 0;
  while (i <= s.size()) {
    size_t sp = s.find(' ', i);
    if (sp == std::string::npos) sp = s.size();
    std::string w = s.substr(i, sp - i);
    i = sp + 1;
    if (w.empty()) { if (sp >= s.size()) break; continue; }
    std::string t = cur.empty() ? w : cur + " " + w;
    if (cur.empty() || p.w(t, px, bold) <= maxW) cur = t;
    else { out.push_back(cur); cur = w; }
    if (sp >= s.size()) break;
  }
  if (!cur.empty()) out.push_back(cur);
  return out;
}
// the largest regular size from 16 down to 13 at which s fits in maxW
inline int fit(Painter &p, const std::string &s, int maxW) {
  for (int px : {16, 15, 14})
    if (p.w(s, px, false) <= maxW) return px;
  return 13;
}

// ---------------------------------------------------------------- the start screen
// No status line, no hint lines (no button does anything yet). `version`: what Settings calls this program.
inline void drawStart(Painter &p, const std::string &version) {
  p.text("Workout", W / 2, 92, 26, true, lsc::TEXT, lsc::C, W - 4);
  p.text("Buddy", W / 2, 124, 26, true, lsc::TEXT, lsc::C, W - 4);
  p.text(version, W / 2, 154, fit(p, version, W - 6) >= 14 ? 14 : 13, false, lsc::DIM, lsc::C, W - 4);
  p.text("Starting", W / 2, 206, 16, false, lsc::DIM, lsc::C, W - 4);
}

// ---------------------------------------------------------------- an update coming down
const int BAR_X = 8, BAR_Y = 110, BAR_W = W - 16, BAR_H = 12;
// `canStop`: a press stops it (an update the stick started pulling by itself while nobody was using it: today the
// person picking the stick up stops it, so a press does); else the buttons do nothing until it is over.
inline void drawUpdating(Painter &p, uint32_t got, uint32_t size, bool canStop) {
  int pc = percent(got, size);
  p.text("Updating", W / 2, 58, 22, true, lsc::TEXT, lsc::C, W - 4);
  p.text(std::to_string(pc) + "%", W / 2, 100, 26, true, lsc::WHITE, lsc::C, W - 4);
  p.box(BAR_X, BAR_Y, BAR_W, BAR_H, 4, lsc::LINE);
  int fill = size ? (int)((uint64_t)BAR_W * (got > size ? size : got) / size) : 0;
  if (fill > 0) p.box(BAR_X, BAR_Y, fill < 8 ? 8 : fill, BAR_H, 4, lsc::SEL);
  std::string a = amount(got, size);
  p.text(a, W / 2, 142, fit(p, a, W - 6) >= 14 ? 14 : 13, false, lsc::DIM, lsc::C, W - 4);
  p.text("Don't unplug", W / 2, 170, 18, true, lsc::WARN, lsc::C, W - 4);
  p.hints(canStop ? "Any press: stop" : nullptr);
}

inline void drawRestarting(Painter &p) {
  p.text("Restarting", W / 2, 90, 22, true, lsc::TEXT, lsc::C, W - 4);
  p.text("Don't unplug", W / 2, 124, 18, true, lsc::WARN, lsc::C, W - 4);
  p.text("Back in a moment", W / 2, 152, 14, false, lsc::DIM, lsc::C, W - 4);
  p.hints(nullptr);
}

// `head`: "Update failed", "Update refused" or "Update stopped"; `why`: one plain sentence (wrapped, up to 4 lines)
inline void drawUpdateFailed(Painter &p, const std::string &head, const std::string &why) {
  int hp = p.w(head, 18, true) <= W - 4 ? 18 : 16;   // "Update stopped" is 5 px too wide at 18
  p.text(head, W / 2, 60, hp, true, lsc::WARN, lsc::C, W - 4);
  auto l = wrap(p, why, 15, false, W - 8);
  for (size_t i = 0; i < l.size() && i < 4; i++) p.text(l[i], 4, 90 + (int)i * 19, 15, false, lsc::TEXT, lsc::L, W - 6);
  p.text("Nothing changed", W / 2, 170, 14, false, lsc::DIM, lsc::C, W - 4);
  p.hints("Any press: close");
}


struct FailWords { const char *head, *why; };
inline FailWords failWords(const std::string &code) {
  if (code == "stopped") return {"Update stopped", "Stopped by a press. It will try again later."};
  if (code == "busy") return {"Update stopped", "The stick was in use. It will try again later."};
  if (code == "cut off") return {"Update failed", "The connection was lost. It will try again later."};
  if (code == "offer gone") return {"Update failed", "It is no longer offered."};
  if (code == "short") return {"Update failed", "Not all of it came."};
  if (code == "SHA-256 wrong" || code == "image") return {"Update refused", "What came was damaged, so it was not used."};
  if (code == "password") return {"Update refused", "It was not sent with the right password."};
  if (code == "size") return {"Update refused", "It is too big for the stick."};
  if (code == "write" || code == "begin") return {"Update failed", "The stick could not write it."};
  if (code == "switch") return {"Update failed", "The stick could not switch to it."};
  return {"Update failed", "Something went wrong."};
}

// once, after the restart into the new program
inline void drawUpdated(Painter &p, const std::string &version) {
  p.text("Updated to", W / 2, 84, 20, true, lsc::OK, lsc::C, W - 4);
  p.text(version, W / 2, 114, fit(p, version, W - 6), false, lsc::TEXT, lsc::C, W - 4);
  p.hints("Any press: close");
}

// The QR occupies y 21..161. Explain the wait before the phone joins,
// then use the screen for instructions that survive a closed phone page.
inline void drawWifiCode(Painter &p, const std::string &name, const std::string &pass,
                         bool gym, bool first, uint32_t left) {
  p.text(name, W / 2, 176, 13, true, lsc::TEXT, lsc::C, W - 4);
  p.text(pass, W / 2, 192, 15, true, lsc::WARN, lsc::C, W - 4);
  p.text(gym ? "Scan for sign-in" : "Scan to pick Wi-Fi", W / 2, 208, 14, false, lsc::TEXT, lsc::C, W - 4);
  p.text("Join can take 10s", W / 2, 224, 14, false, lsc::OK, lsc::C, W - 4);
  p.text(first ? "Hold Side: later" : "Side: stop   " + lsc::minSec(left),
         W / 2, 239, 13, false, lsc::HINT, lsc::C, W - 4);
}

inline void drawWifiPhone(Painter &p, bool gym, bool first, bool failed, uint32_t left) {
  p.text(failed ? "Try again" : "Phone joined", W / 2, 46, 18, true, failed ? lsc::WARN : lsc::OK, lsc::C, W - 4);
  p.text(gym ? "Sign in on your" : "Pick Wi-Fi on", W / 2, 77, 16, false, lsc::TEXT, lsc::C, W - 4);
  p.text(gym ? "phone, then" : "your phone.", W / 2, 97, 16, false, lsc::TEXT, lsc::C, W - 4);
  if (gym) p.text("press Side.", W / 2, 117, 16, true, lsc::TEXT, lsc::C, W - 4);
  p.text("No page? Open", W / 2, 150, 14, false, lsc::DIM, lsc::C, W - 4);
  p.text(gym ? "http://example.com" : "http://192.168.4.1", W / 2, 168, 13, false, lsc::TEXT, lsc::C, W - 4);
  if (!first) p.text(lsc::minSec(left) + " left", W / 2, 192, 14, false, lsc::DIM, lsc::C, W - 4);
  p.hintsLow(first ? "Hold Side: later" : gym ? "Side: done" : "Side: cancel", nullptr);
}

enum class WifiStep { Waiting, Lost, Checking, OfferLogin, Online };
inline WifiStep wifiStep(bool joinedTarget, bool verified, uint32_t elapsed, bool probeFailed = false) {
  if (!joinedTarget) return elapsed < 15000 ? WifiStep::Waiting : WifiStep::Lost;
  if (verified) return WifiStep::Online;
  return !probeFailed && elapsed < 10000 ? WifiStep::Checking : WifiStep::OfferLogin;
}

inline void drawWifiCheck(Painter &p, WifiStep step) {
  const bool online = step == WifiStep::Online, lost = step == WifiStep::Lost;
  const bool offer = step == WifiStep::OfferLogin;
  p.text(online ? "Online" : lost ? "Wi-Fi lost" : offer ? "No sync yet" : "Checking...",
         W / 2, 58, 19, true, online ? lsc::OK : lost || offer ? lsc::WARN : lsc::TEXT, lsc::C, W - 4);
  const char *words = online ? "Workout Buddy reached over Wi-Fi." :
                      lost ? "Check the network in Settings." :
                      offer ? "This network may need a sign-in. Press Front for a new QR code." :
                      "Checking Wi-Fi access to Workout Buddy.";
  int y = 92;
  for (auto &line : wrap(p, words, 15, false, W - 10)) {
    p.text(line, W / 2, y, 15, false, lsc::TEXT, lsc::C, W - 4);
    y += 19;
  }
  if (offer) p.hints("Front: sign in", "Side: skip");
  else p.hints(online ? "Side: done" : "Side: back");
}

// ---------------------------------------------------------------- the testers' pairing code (app_tester.cpp)
// Under the QR code (y 21..161) there is room for a code, two lines and the footer.
// what the pairing screen says when someone signed in with a Google account that was not invited (the code still
// works for another one). Two lines at most fit under the code; the words before 2026-12-13 took four and the stick
// showed only the first two.
static const char *const NOT_INVITED = "Account not invited. Scan with another.";

inline void drawPairCode(Painter &p, const std::string &code, const std::string &note, uint32_t left) {
  p.text(code, W / 2, 182, 20, true, lsc::WARN, lsc::C, W - 4);
  if (!note.empty()) {
    auto l = wrap(p, note, 13, false, W - 8);
    for (size_t i = 0; i < l.size() && i < 2; i++) p.text(l[i], 4, 202 + (int)i * 15, 13, false, lsc::WARN, lsc::L, W - 6);
  } else {
    p.text("Once online,", W / 2, 202, 14, false, lsc::TEXT, lsc::C, W - 4);
    p.text("scan to pair", W / 2, 219, 15, true, lsc::TEXT, lsc::C, W - 4);
  }
  p.text("Side: stop   " + lsc::minSec(left), W / 2, 239, 13, false, lsc::HINT, lsc::C, W - 4);
}

}  // namespace ssc
