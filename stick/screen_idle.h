
// section). Pure rules, no Arduino: screen.cpp and stick.ino use them, the host test test_screenidle.cpp checks them.
//

// to the main menu instead of back to where I was in the Lift app ... only kick you back ... after the screen has been
// off for 15 minutes." Before: any app but the clock went back to the clock 60 s after the last press (not while
// keepOnScreen: recording, learning a remote, a Lift result, the door alarm armed, Bluetooth; not while ringing).
// Now: only once the screen has been dark for BACK_TO_CLOCK_DARK_MS without a break. The rest (light sleep, power.cpp)
// keeps the program and its memory, and millis() runs on through it, so the dark time counts while resting; a press
// that wakes the stick after the 15 minutes still goes back to the clock (it is seen before the press lights it).
#pragma once
#include <stdint.h>

namespace sidle {

static const uint32_t BACK_TO_CLOCK_DARK_MS = 15UL * 60UL * 1000UL;   // dark this long without a break: to the clock

struct DarkClock {
  uint32_t since = 0;        // when the screen went dark (0 = not dark)
  bool wokeLate = false;     // a press lit it after BACK_TO_CLOCK_DARK_MS or more of dark: not yet acted on

  // every backlight decision (and wherever `dark` is set)
  void dark(bool isDark, uint32_t now) {
    if (!isDark) since = 0;
    else if (!since) since = now ? now : 1;
  }
  // a press (or anything that lights the screen as a press does), before the screen is lit again
  void pressed(bool wasDark, uint32_t now) {
    if (wasDark && since && now - since >= BACK_TO_CLOCK_DARK_MS) wokeLate = true;
    since = 0;
  }
  uint32_t darkFor(uint32_t now) const { return since ? now - since : 0; }
  // dark long enough now, or lit by a press after long enough (taken once)
  bool due(uint32_t now) {
    bool d = (since && now - since >= BACK_TO_CLOCK_DARK_MS) || wokeLate;
    wokeLate = false;
    return d;
  }
};

// the main loop's rule: back to the clock when due, for an app that may be sent back (not the clock, not keepOnScreen,
// not while an alarm rings). `due` is taken every loop either way.
inline bool backToClock(bool onClock, bool keepOnScreen, bool ringing, bool due) {
  return due && !onClock && !keepOnScreen && !ringing;
}

}  // namespace sidle
