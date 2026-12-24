// screen.h: the parts of screen.cpp only the main loop (stick.ino) and the page (web.cpp) use.
#pragma once
#include <Arduino.h>

void screenPressed();                 // a press: light the screen, restart the dim/dark countdown
bool screenIsDark();
bool screenBackToClockDue();          // dark 15 minutes without a break (or lit by a press after that): taken once
uint32_t screenDarkForMs();           // how long it has been dark without a break (0 = not dark)
uint32_t sinceLastPress();
void screenBacklight(bool onClock, bool awake, float wake);
const char *screenLight();            // "lit", "dim", "dark" or "wake" (for GET /state)
bool messageShowing();
void messageClear();
String messageText();
String flashText();                   // the flash showing now, "" if none (for GET /state)
void drawMessage();
void drawFlash();
void drawRing(int round);             // the ringing alarm's screen (round 0 = the first)
void screenPush();
