// power.h: low power and the battery log (power.cpp), as the main loop and the page see them.
#pragma once
#include <Arduino.h>

void powerLoop();          // main loop, NOT holding the lock: logs the battery, and rests when it may
bool powerResting();       // in a timed wake from resting (the screen dark, Wi-Fi on for a short while)
String powerJson();        // GET /state "power"
String batteryJson();      // GET /battery.json: hours per state, the clock's drift, the last records
// GET /battery.csv: the header, then one line per record (the last `lastN`, or all when 0), each handed to emit
void batteryCsvEach(int lastN, void (*emit)(const char *line, void *ctx), void *ctx);
// TEST ONLY (POST /power), nothing kept across a restart: rest = 1 rests even when plugged in (ends by itself
// after 2 hours), 0 back to normal, -1 unchanged; wakeS = a shorter timed wake (30..900 s; 0 = normal, -1
// unchanged); motionLsb = the motion chip's threshold in its steps of 0.49 mg (-1 = the sensitivity's own,
// -2 unchanged); now = rest at the next chance, without waiting for the screen's dark minute.
// TEST ONLY (POST /power/chain): sets up the door alarm's sleeping chain while awake (motion chip threshold `lsb`)
// and samples each link for `ms` (default 3000): the motion chip's status, its INT1 as the power chip sees it,
// the power chip's alert status and the G13 line; then puts everything back. Holds the program for that long.
String powerChainTest(int lsb, int ms, int acc, int psave, int off, int map, bool doSleep, int latch);
String powerTest(int rest, int wakeS, int motionLsb, bool now);
void powerLedTest(int mode, int seconds);   // test only: hold the green light off/on/flashing for a while
