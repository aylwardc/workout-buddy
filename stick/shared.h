// shared.h: what every part of the program can see: the settings, the lock that keeps the screen loop
// and the web page from changing things at the same moment, the clock, the battery, and the small set of
// calls each service offers.
//
// Who runs what (so long jobs never freeze the screen and buttons):
//   - the main loop (loop(), core 1): buttons, apps, drawing, and nearly every call into M5Unified
//     (screen, speaker and microphone on/off, power chip, clock chip). Those calls share the board's
//     internal wires, so they are made only while holding gLock (below): the main loop holds it for each
//     turn, and a web call that must reach a chip (sending infrared powers the 5 V output) holds it too.
//   - the sound task: makes the sound samples and hands them to M5Unified's speaker queue.
//   - the network task: Wi-Fi, program updates, sending notes, asking for their words.
//   - the web task: the stick's page and the calls of SPEC section 6.
#pragma once
#include <Arduino.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <time.h>
#include <vector>
#include "config.h"
#include "alarm_math.h"
#include "sound_gen.h"
#include "ir_codec.h"
#include "remote_store.h"
#include "card_store.h"
#include "lift_fifo.h"

// ---------------------------------------------------------------- one lock for the program's state
// The main loop holds it while it reacts to buttons and draws; the web and network tasks hold it while
// they read or change something. Each holds it only for a few milliseconds.
extern SemaphoreHandle_t gLock;
struct Lock {
  Lock() { xSemaphoreTakeRecursive(gLock, portMAX_DELAY); }
  ~Lock() { xSemaphoreGiveRecursive(gLock); }
};

// ---------------------------------------------------------------- settings (kept across a restart)
struct Settings {
  uint8_t sound = sg::BROWN;
  uint8_t volume = 5;          // 1..10
  uint8_t timerIdx = 3;        // index into TIMER_MINUTES
  am::Alarm alarm;
  uint8_t tone = sg::CHIME;
  bool wakeLight = false;
  uint8_t brightness = 3;      // 1..5
  uint8_t clockLit = 0;        // 0 = No, 1 = Dim (plugged in, on the clock)
  char tz[48] = "UTC";
  bool swapButtons = false;    // if the front and side buttons turn out the other way round
  uint8_t rotation = 0;        // 0 or 2 (upside down)
  uint8_t speakerGain = 4;     // 1..16: how hard the speaker is driven (M5Unified's own default for this stick is 1,
                               // a sixteenth of full output, which was too quiet on a nightstand: 2026-11-30)
};
extern Settings S;
static const uint16_t TIMER_MINUTES[] = {0, 15, 30, 60, 90};
const int TIMER_COUNT = 5;

// ---------------------------------------------------------------- the clock
extern volatile bool gTimeKnown;   // learned from the internet, a phone or the clock chip since switched on
// Where the time last came from, and when (millis()), so a phone's time is only used when the stick has
// none or its own is more than a day old (net.cpp; POST /time).
enum TimeSource : uint8_t { TIME_NONE = 0, TIME_INTERNET = 1, TIME_PHONE = 2, TIME_CHIP = 3, TIME_BT = 4, TIME_DOOR = 5 };
// (TIME_PHONE: a phone's browser on the stick's page; TIME_BT: a paired phone over Bluetooth, bt.cpp)
extern volatile uint8_t gTimeSource;
extern volatile uint32_t gTimeSetMs;
// A time from a phone or service (seconds since 1970, UTC). Returns true when it was used, false when
// the stick's own time is fresh (then nothing changes). `why` says which.
bool timeFromOutside(int64_t epoch, uint8_t source, const char **why);
void timeForget();   // test only (POST /time forget=1): as if just switched on with no time
inline time_t nowT() { return time(nullptr); }

// ---------------------------------------------------------------- the battery (read every few seconds)
struct PowerState {
  int percent = -1;
  bool charging = false;
  bool plugged = true;   // USB power present; assumed until the first reading
  int vbusMv = -1, vbatMv = -1;   // the power chip's own readings, for checking
  int source = -1;                // its power-source bits: 1 USB (VIN), 2 VINOUT, 4 battery
  bool chargePin = false;         // the charger's status line as last read (flickers when nearly full)
};
extern PowerState gPower;
inline bool onBattery() { return !gPower.plugged; }

extern const char *BUILD;   // when this program was built, e.g. "Nov 30 2026 16:20:11"

// ================================================================ services
// storage.cpp: the file area and the settings
void storageBegin();
void saveSettings();
size_t storageFree();              // bytes free in the file area

// net.cpp: Wi-Fi, program updates, internet time
void netBegin();
void applyTimeZone();
bool wifiUp();
String wifiName();
int wifiSignal();                  // dBm, 0 when not on Wi-Fi
String stickAddress();             // "192.0.2.x" or ""
String stickName();                // "stick-ab12"
void timeLoop();                   // main loop: clock chip <-> internet time
bool onHomeWifi();                 // joined to the home Wi-Fi itself
bool serverProven();               // network task only: sending to service is allowed now (the proof rule)
void setProofAlways(bool on);      // test only: ask for the proof even on the home Wi-Fi (not kept)
bool getProofAlways();
String proofJson();
void setPreferTravel(bool on);     // test only (POST /settings net=travel|home), not kept
bool getPreferTravel();
bool haveTravel();                 // this build knows the travel router's network
const char *travelName();
const char *travelPass();          // for the QR code only; never printed or sent
bool onTravelWifi();
String netLogText();
// Wi-Fi networks added on the page (SPEC section 10, day-c.md): up to 5, kept on the stick; names only ever
// leave it, never a password. Web task.
bool netAdd(const String &name, const String &pass, String &why);
bool netForget(const String &name);
void netScanForPage();             // a fresh list of the networks in range for the page
String netWifiJson();              // GET /wifi
String netStateJson();             // GET /state "net"
void setAddedOnly(bool on, int forS);   // test only (POST /settings net=added for_s=): home not chosen, for a while
bool getAddedOnly();
void setTravelHidden(bool on);     // test only (builtin_travel=0): the built-in travel router left out (and addable)
// The setup network (Settings > Wi-Fi setup): "Stick-setup" with a password made each time, for 5 minutes.
void netSetup(bool on);
bool netSetupOn();
bool netSetupStarting();
String netSetupPass();
String netSetupWhy();              // why it did not start ("" = it did)
int netSetupPhones();              // phones joined to it
// The place snapshot with each recording: the access points heard (addresses and signals, no names).
uint32_t placeRequest();           // main loop, as a recording ends: returns its number
String placeFor(uint32_t tok, uint32_t waitMs);   // network task: that recording's snapshot JSON, "" = none
String placeStateJson();           // GET /state "place"
void setPlaceScan(bool on);        // test only (POST /settings placescan=0|1), not kept
bool rb_report_test(const char *kind, const String &json);   // net.cpp: a report to the collector
void travelTestStart();            // travel_test.cpp (test only)
String travelTestJson();

// audio.cpp: speaker, microphone, the sound player, alarm tones
void audioBegin();
void audioLoop();                  // main loop: switches speaker / microphone / neither
extern volatile bool gNeedQuiet;   // infrared receiving: speaker amplifier off, sound paused
struct SoundState { bool playing; uint8_t sound; uint8_t volume; uint16_t minutes; int32_t leftS; };
SoundState soundState();
void soundPlay();                  // start (or restart the timer of) the sound in S
void soundStop();
void soundChanged();               // S.sound / S.volume changed: follow at once
void tonePlay(uint8_t tone, uint32_t ms, bool ramp);   // alarm tone (ms = 0: until toneStop)
// Short Lift and Timer cues at volume 1..10 (capped on battery as always).
void cuePlay(uint8_t cue, uint32_t ms, int volume);
bool timerCueSoon();               // warm the speaker only before an enabled interval cue
uint32_t toneHeardMs();            // millis() when the current tone first reached the speaker (0 = not yet)
void toneStop();
bool toneActive();
void micWant(bool on);             // a recording wants the microphone (sound pauses meanwhile)
bool micReady();                   // the microphone is running
uint32_t micOnMs();                // how long it has been running (0 = off)
// The microphone's gain settings (config.h MIC_*); changed from afar for tests only (not kept). They take
// effect the next time the microphone is switched on.
struct MicTune { uint8_t pga, vol, mag, os; };
extern MicTune gMicTune;
String micJson();                  // the settings and how long the last switch-on took (GET /state "mic")

// note.cpp: voice notes (recording, keeping, sending)
void notesBegin();
void notesLoop();                  // main loop
void notePrewarm(bool on);         // Front went down where a hold records: switch the microphone on early
bool noteStart();                  // false = can't (it has put the reason on screen)
void noteStop();                   // let go: keep or throw away
bool noteRecording();
bool noteStarting();
uint32_t noteAskSeq();             // the number of the last recording handed off (0 = none yet)
bool noteAskOutcome(uint32_t seq, String &id);   // that recording was sent (id) or kept (id ""); false = not yet               // held, but the microphone is still settling (not recording yet)
uint32_t noteRecordedMs();
int noteLevel();                   // 0..100
int notesWaiting();
// What the screen shows after letting go: 0 nothing, 1 "Sending...", 2 "Sent", 3 "Saved" (kept on the stick).
int noteSendPhase();
// One recent note: when (e.g. "7:18 PM"), its length, its words, and where it is.
enum NoteState : uint8_t { NOTE_KEPT = 0, NOTE_SENT = 1, NOTE_DONE = 2, NOTE_FAILED = 3 };
struct NoteRow {
  char when[12]; uint16_t seconds; String text; String answer; NoteState state;
  // Ask Claude
  String id, stage, say;   // stage: service's last word ("writing", "thinking", "done", "failed", "")
  bool replied, live;      // a reply came; it was sent at once (not kept and sent later)
  uint8_t kind, ran, dropped;
  uint32_t sinceSentMs;    // 0 = not sent yet
};
int recentNotes(NoteRow *out, int max);   // newest first
String notesJson();
int notesForgetSent();             // drop sent notes from the stick's list (waiting ones stay); returns how many
int notesRestore(const String &body);   // POST /notes/restore: the list put back from a backup
extern float lastFxGain;
String noteServer();               // where asks go (service, or a test stand-in)
bool setNoteServer(const String &url);   // test only (POST /settings server=), not kept
String askContextJson(const String &wifi = String());           // what POST /context sends
// actions.cpp: Claude's actions carried out (ask_reply.h has the list and the checks)
namespace ar { struct Reply; }
void askRunActions(const ar::Reply &r, uint8_t &ran, uint8_t &dropped);
String askActionLog();             // the last reply's actions, for GET /state
// app_ask.cpp: a reply came for this ask (the screen shows it if it is waiting for it); `oldAnswer` is the
// fixed-rules answer when Claude could not be reached (shown large as before)
void askReplyArrived(const String &id, bool live, const String &oldAnswer);           // the level raise given to the last recording (dB)
String micTestRecord(int16_t *buf, size_t samples, uint32_t warmMs);   // test only (POST /mic/test)

// ir.cpp: infrared
void irLoop();
void irPowerOff();
bool irSend(const ir::Raw &raw);   // sends once (waits for the previous send to finish)
void irRxStart();
void irRxStop();
bool irRxGet(ir::Raw &out);        // a catch arrived
String irStatus();                 // JSON for GET /state
bool irReceiving();                // the receiver is listening (learning, or the echo test)

// remotes.cpp: stored remotes
extern std::vector<rs::Remote> gRemotes;
void remotesLoad();
bool remoteSave(const rs::Remote &r);
bool remoteDelete(const std::string &name);
int remoteFind(const std::string &name);
int buttonFind(const rs::Remote &r, const std::string &name);
String remotesJson();              // {"remotes":{"TV":{"Power":{...}}}}
bool remotesRestore(const String &body, String &err);

// cards.cpp: the Cards app's list (card_store.h)
extern std::vector<cs::Card> gCards;
void cardsLoad();
int cardPut(const std::string &title, const std::string &text, bool *cut);   // a cs::Result, or -1 = could not save
bool cardDelete(const std::string &title);
String cardsJson();

// alarm.cpp
void alarmLoop();
bool alarmRinging();
void alarmSnooze();
void alarmStopToday();
time_t alarmNext();                // next time it sounds (snooze included), 0 = none
float alarmWakeLight();            // 0..1
void alarmChanged();               // S.alarm changed (from the stick, the page or Claude)
int alarmRound();                  // while ringing: rounds already rung with nobody pressing (0 = the first)
time_t alarmSnoozedUntil();        // 0 = not snoozed

// screen.cpp
void screenBegin();
void showMessage(const String &text, uint32_t seconds);
void showAnswer(const String &answer, uint32_t seconds);   // a spoken conversion's answer, large
// A short note over the app: one line, or two (the second bold), e.g. ("Sent", "Power").
void flash(const String &a, const String &b = String(), uint32_t ms = 1300);

// stick.ino: buttons pressed from afar (web.cpp). kind: 0 press, 1 hold (0.7 s), 2 down (stays down until
// an "up" or 30 s), 3 up.
void pressFromAfar(bool front, int kind);
extern volatile bool gRtcFound;    // net.cpp: the clock chip answered at start
extern volatile bool gRtcTimeUsed; // net.cpp: the time was taken from the clock chip at start

// door.cpp: the door (SPEC section 12), service reached from anywhere
void doorBegin();                  // setup(), before netBegin()
void doorMainLoop();               // main loop (holding the lock): what the stick is doing, for "idle"
// One call to the stick server: at home straight to it (SERVER_URL), away through the door. Network task. `path` is
// the stick server's own ("/note", "/note/<id>", "/context", "/event"). Returns the HTTP status (<= 0: not sent).
int gsRequest(const char *method, const String &path, const char *ctype, const String &age, const uint8_t *body,
              size_t len, String &out, uint32_t timeoutMs);
String gsRoute();                  // "home", "door", "proof", "none" (for GET /state)
String doorStateJson();
bool doorSetUrl(const String &url);   // test only (door=), not kept
void doorSetAwayTest(bool on);     // test only (door_away=1): behave as if away, at home
bool doorAwayTest();
void doorSetTestName(bool on);   // test only (door_testname=1): asks sent as "stick-test-<name>"
void doorSetPsram(bool on);        // test only (door_psram=0): the secure connection's memory from internal RAM
void doorCheckNow();               // Settings > Check for update (and door_check=1)
String doorCheckWords();           // what the last check found, for the Settings row
bool doorDownloading();
bool doorKeepsAwake();             // power.cpp: work through the door the stick should stay awake for
bool doorOnTrial();                // a fresh program, not yet confirmed
String doorLiftLines(int n);       // up to three short lines service sent about recording n ("" none)
// service's own count of full reps for recording n, from the upload through the door (-1: not known)
int doorLiftServiceReps(int n);
extern volatile int gLiftAskingFor;   // the recording the door must not send yet (0 = none; the app no longer asks
                                      // for reps since 2026-12-02 evening, so it stays 0)
// app_lift.cpp, test only (POST /lift/show): the Lift app showing a given result (every wording without lifting),
// or the Counting screen; clear = back to the real one.
struct LiftShow { bool clear = false, counting = false; lf::LiftResult r; int service = -1; int target = 0; bool named = false; };
void liftAppShow(const LiftShow &s);

// web.cpp
void webBegin();

// apps.cpp: things asked for from afar, and what is on screen
void learnFromAfar(const std::string &remote, const std::string &button);
const char *appName();
