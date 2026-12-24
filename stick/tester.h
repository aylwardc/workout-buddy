

//
//   tester_net.cpp      Wi-Fi from the networks kept (several, each added through the setup page), the setup network
//                       and its page (tester_portal.cpp), internet time, Wi-Fi off and on for resting, the network task
//   tester_service.cpp  the service (SERVICE_URL): pairing, every call signed with the stick's own key, Lift's calls
//                       (the plan, the profiles, recordings up), the time from its signed answers, updates pulled
//   app_tester.cpp      the screens: Settings, Wi-Fi setup, Pair, Time zone (and the clock, in apps.cpp)
//   tester_stubs.cpp    what the shared code asks of the parts left out (Sounds, Alarm, the door alarm, the keyboard, asks)
//   tester_web.cpp      the test flavour only (WB_TESTER_DEBUG): the local test page
//   tester_fs.cpp       the file area, its own folder only (fsx.h)
// Plain rules, host-tested: tester_rules.h.
#pragma once
#include <Arduino.h>
#include <vector>
#include "config.h"

#ifndef WB_VERSION
#define WB_VERSION "00000000-0000"   
#endif
#ifndef WB_FLAVOUR
#define WB_FLAVOUR "release"
#endif

// ------------------------------------------------------------------ start (stick.ino)
void testerBegin();                // after liftBegin: the pairing kept, an update on trial
void testerFirstScreen();          // after netBegin: setup (no Wi-Fi kept), Pair (not paired) or the clock
bool testerPreview(const String &what);   // test flavour: a screen with made-up words (POST /preview), true = drawn

// ------------------------------------------------------------------ Wi-Fi (tester_net.cpp)
struct KeptNet { String name; };
std::vector<KeptNet> netsKept();   // names only, newest first (a password never leaves tester_net.cpp)
int netsCount();
bool netForgetKept(const String &name);
// The setup network "Workout Buddy XXXX" and its page (tester_portal.cpp): a phone joins it, picks a network, types
// its password; the stick tries it and keeps it. `first`: the first start (nothing kept): it stays on until a network
// is kept, then pairing starts; else 10 minutes, and the stick stays as it is.
void setupStart(bool first, bool gym = false);
void openWifiSetup();
void setupStop();
bool setupOn();
bool portalActive();  // includes a request waiting for the network task
struct SetupView {
  int state = 0;                   // 0 starting, 1 on, 2 could not start, 3 trying a network, 4 kept, 5 on (the last
                                   // try did not join), 6 ended, 7 checking direct service access
  String name, pass;               // the setup network's (shown on the screen, in words and as a QR)
  String tried, why;               // the network being tried or just tried; why it did not join / start
  bool gym = false;
  bool probeFailed = false;        // the selected network joined but no signed reply came back
  int phones = 0;
  uint32_t left = 0;               // seconds left (0 = no limit: the first start)
};
SetupView setupView();
uint32_t netConnId();
void netRadio(bool on);            // power.cpp: Wi-Fi off to rest, on again
bool netRadioIsOff();
String netStateJson();             // test flavour: GET /state "net" (names only)
String testerZoneName();           // the zone the service is told: the phone's browser's name, or one chosen here
void testerSetZone(const char *tableName, const char *serviceName);   // one of tester_rules.h zones (and the name the service is told)
bool testerZoneKnown();

// ------------------------------------------------------------------ the service (tester_service.cpp)
bool paired();
String pairedWho();                // the masked address the service gave ("a***@example.org"), "" = not paired
void pairForget();                 // Settings > Forget pairing: the id and key gone from the stick
enum PairPhase : uint8_t { PAIR_IDLE, PAIR_WAIT_NET, PAIR_ASKING, PAIR_SHOWN, PAIR_DONE, PAIR_FAILED };
struct PairView {
  int phase = PAIR_IDLE;
  String code, url;                // PAIR_SHOWN: the code in words and the link for the QR
  uint32_t left = 0;               // seconds left
  String why;                      // PAIR_FAILED: plain words
  String note;                     // PAIR_SHOWN: a passing problem ("no answer, trying again")
};
void pairBegin();                  // the Pair screen opened: a new pairing (a code from the service)
void pairEnd();                    // the Pair screen left: the pairing in memory is forgotten
PairView pairView();
String pairFromSetup();
int serviceWaiting();              // recordings kept that the service does not have yet
String serviceLine();              // one short line for the clock ("3 sets to send", "Not paired") or ""
String serviceStateJson();         // test flavour: GET /state "service" (never a key, a code or a signature)
void testerNetWork();              // the network task's turn (tester_net.cpp calls it)
bool testerTimeFromService(int64_t serverSeconds, uint32_t rttMs);   // tester_net.cpp sets the clock

// A temporary control window is independent of account permissions.
unsigned coachStandby();
bool coachEco();
void coachToggleStandby();
void coachOpen();
void coachClose();
unsigned coachSeconds();
String coachPrompt();
void coachConfirm();
void netRestartWifi(bool standing);
void netCoachWifi(bool on, bool standing);
bool coachLaunchCalibration();
void testerTransportChanged();
bool wifiVerified();
bool setupServiceReachable();     // network task only, just joined a network from the local setup form
