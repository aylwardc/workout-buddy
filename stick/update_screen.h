
// programs. The layouts are sys_screens.h; this is when they show, what they are told and what the buttons do.
//
// Who calls what:
//   setup()          updStartScreen() as soon as the screen can be drawn; updAfterStart() at its end
//   the main loop    updScreenUp() (it then draws updDraw() in place of the app, keeps the screen lit and gives every
//                    press to updPressed()); updFirstFrame() each time it pushes a picture

//                    it comes, updStopAsked() between pieces (only an update that may be stopped), then one of
//                    updRestarting(slot) (written and checked: the screen says so for a moment; the caller restarts)
//                    or updFailed(code) (what went wrong in plain words, sys_screens.h failWords: shown 6 s, then
//                    back to what was on the screen)

//   door.cpp); the testers' program from the service (tester_service.cpp).
#pragma once
#include <Arduino.h>

void updStartScreen();     // setup(), right after M5.begin(): the start screen, drawn and pushed at once
void updAfterStart();      // end of setup(): "Updated to ..." on the first screen if an update just brought this program
void updFirstFrame();      // main loop, after each push: the first app's picture replaces the start screen (timed)
String programVersion();   

void updGetting(uint32_t size, bool canStop);
void updProgress(uint32_t got);
bool updStopAsked();
void updRestarting(const char *slot);   // keeps the "updated" note for that program slot, waits a moment for the screen
void updFailed(const char *code);       // "stopped", "busy", "cut off", "password", ... (sys_screens.h failWords)

bool updScreenUp();        // main loop: an update screen (or "Updated to") is up
void updPressed();         // main loop: a press while it is up (stop / close / nothing)
void updDraw();            // main loop: draws it into gCanvas
bool updPreview(const String &what);   // POST /preview screen=start|update0|update60|restarting|updatefailed|updated
String updStateJson();     // GET /state "update_screen": the phase, and how long the start screen was up
