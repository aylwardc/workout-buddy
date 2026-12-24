// stick_painter.h: the Painter of lift_screens.h on the stick's own screen (txt / textW / fillRound / drawHints). The
// Lift screens (app_lift.cpp) and the program's start and update screens (update_screen.cpp, sys_screens.h) draw
// through it; the host tests draw the very same layouts into pictures (hosttest/lift_paint.h).
#pragma once
#include <string>
#include "ui.h"
#include "lift_screens.h"

struct StickPainter : lsc::Painter {
  static uint16_t colOf(lsc::Ink c) {
    switch (c) {
      case lsc::DIM: return col::DIM;
      case lsc::WARN: return col::WARN;
      case lsc::OK: return col::OK;
      case lsc::REC: return col::REC;
      case lsc::WHITE: return col::WHITE;
      case lsc::SEL: return col::SEL;
      case lsc::BAD: return col::BAD;
      case lsc::SUB_ON: return col::SUB_ON;
      case lsc::LINE: return col::LINE;
      case lsc::HINT: return col::HINT;
      default: return col::TEXT;
    }
  }
  int w(const std::string &s, int px, bool bold) override { return textW(String(s.c_str()), px, bold); }
  void text(const std::string &s, int x, int y, int px, bool bold, lsc::Ink c, lsc::Al a, int maxW) override {
    txt(String(s.c_str()), x, y, px, bold, colOf(c), a == lsc::L ? LEFT : a == lsc::C ? CENTER : RIGHT, maxW);
  }
  void box(int x, int y, int bw, int bh, int r, lsc::Ink c) override { fillRound(x, y, bw, bh, r, colOf(c)); }
  void hints(const char *a, const char *b, const char *c) override { drawHints(a, b, c); }
  void hintsLow(const char *a, const char *b) override { drawHintsLow(a, b); }
  void hline(int y) override { gCanvas.fillRect(0, y, lay::W, 1, col::LINE); }
};
