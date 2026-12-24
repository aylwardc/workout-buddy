// bt.h: the Bluetooth remote service (bt.cpp), as the Bluetooth app and the page see it.
#pragma once
#include <Arduino.h>

// The keys the stick can send, in the Media remote's order, then the slide keys.
enum BtKey : uint8_t { BK_PLAY, BK_VOLUP, BK_VOLDOWN, BK_NEXT, BK_PREV, BK_FORWARD, BK_BACK, BK_RIGHT, BK_LEFT, BK_COUNT };
const int BT_MEDIA_KEYS = 7;   // the first seven are the Media remote's list

bool btrStart();                // Wi-Fi must be off first (net.cpp netRadio)
void btrStop();
void btLoop();                 // main loop
bool btrOn();
bool btConnected();            // a paired device is connected and the link is encrypted
bool btListening(int key);     // connected AND the phone has switched this kind of key on (it must, to get any)
bool btSendKey(int key);       // false when nothing is connected
int btForget();                // deletes every pairing; -1 when Bluetooth is not on
void btPairNew();              // lets go of the device connected now, so another can pair
int btBondCount();
String btPeer();
String btStatus();             // "off", "waiting", "pairing", "connected", "could not start: ..."
String btJson();               // for GET /state
uint32_t btSentCount();        // keys sent since Bluetooth started
String btLastKey();
bool btTestStart(const String &steps);   // bt_test.cpp, TEST ONLY (POST /bt/test)
String btTestJson();
void btTestLoop();             // main loop
int btZoneOffer();             // the phone's zone differs: minutes it is ahead of the stick (0 = nothing to offer)
bool btUsePhoneZone();         // the stick's zone becomes a fixed offset equal to the phone's (kept)
void btZoneDismiss();
const char *btKeyName(int key);
const char *btKeyKey(int key);
int btKeyFind(const String &key);

// The radio hand-over, one copy for the Bluetooth app and Phone link (2026-12-03, kept 2026-12-04; app_phonelink.cpp):
// open() asks the network task to switch Wi-Fi off; tick() starts Bluetooth (start()) once Wi-Fi is off, with the chip
// at 80 MHz and the screen's picture in PSRAM (Bluetooth needs about 100 KB of the fast memory), or gives up after 8 s;
// close() stops it (stop()), puts the picture and the chip's speed back and brings Wi-Fi back. The same steps the
// Bluetooth app always took, moved here unchanged.
struct BtHandover {
  bool starting = false, failed = false;
  uint32_t openedAt = 0;
  void open();
  void tick(bool (*start)());
  void close(void (*stop)());
};

// ---- Phone link (phonelink.cpp, phone_link.h; SPEC section 11): a TEST of a web page reading the Lift recordings over
// Bluetooth (Chrome; on an iPhone the Bluefy app). A data service of its own, under its own name ("Stick link") and its
// own fixed address (never the keyboard's), no pairing; on only while the Phone link screen is open (Settings > Phone link
// (test) since 2026-12-09, app_phonelink.cpp; before that a row of Lift's Ready).
// btrOn() is true while it is on (the stick does not rest; the keyboard cannot start over it).
bool plStart();                // Wi-Fi must be off first (BtHandover)
void plStop();
void plLoop();                 // main loop (holding gLock): commands, and the answer's pieces
bool plOn();
bool plConnected();
bool plByeAsked();             // the page said "bye": the Phone link screen ends it (Bluetooth off, Wi-Fi back)
String plStatusLine();         // the screen's middle line: "waiting for a phone", "connected", "sending set 12: 45%"
uint32_t plSetsSent();         // whole recordings sent since it started
uint32_t plLastLinkMs();       // when the last phone let go (millis; 0 = none yet this time)
String plJson();               // GET /state "phone_link": the last session's numbers (kept after it ends)
int plLimitSetTo();            // the last limit the page set (-1 none) since it was last shown on the screen
bool plTestStart();            // TEST ONLY (bt_test.cpp step K): the Phone link screen opened (app_phonelink.cpp)
