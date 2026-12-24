// settings_rows.h: the rows of Settings, their names and their Front hints (app_settings.cpp), and the words of the
// "Lift files" row. Pure (no Arduino), so the host test test_liftscreen.cpp can draw the list with the stick's own fonts
// and check that every row, the "7/15" counter and the delete question fit.
//

// the Lift app's Ready rows, after "Connect coach". Phone link opens the same screen it had in Lift (app_phonelink.cpp)
// and leaving it comes back to this row. Lift files shows how many recordings are kept ON THE STICK; Front, then Front
// again, deletes them all (the same second press Lift's "Delete all" had). The log and the sheet keep their sets: these
// are only the stick's own copies (the stick also frees a sent one by itself, lift.cpp liftMarkSent).
#pragma once
#include <string>

namespace srow {

enum { BRIGHT, CLOCKLIT, TZ, WIFI, TRAVEL, SETUP, COACH, LINK, FILES, BATT, ABOUT, BUTTONS, SCREEN, UPDATE, RESTART, COUNT };

static const char *const NAME[COUNT] = {"Brightness", "Clock lit",      "Time zone", "Wi-Fi",  "Travel Wi-Fi",
                                        "Wi-Fi setup", "Connect coach", "Phone link (test)", "Lift files", "Battery",
                                        "About",       "Buttons",       "Screen",    "Check for update", "Restart"};
static const char *const HINT[COUNT] = {"Front: brighter", "Front: change",   "Front: details", "Front: details",
                                        "Front: show it",  "Front: start",    "Front: get code", "Front: open",
                                        "Front: delete all", "Front: details", "Front: details", "Front: change",
                                        "Front: change",   "Front: check",    "Front: restart"};

// "Lift files" waiting for its second press: the row says what goes, the hints what each button does and what stays
inline std::string filesAsk(int n) { return "Delete all " + std::to_string(n) + "?"; }
static const char *const FILES_ASK_HINTS[3] = {"Front: yes, delete", "Side: no", "Stick only, log stays"};
// after: the flash's two lines
inline std::string filesDone(int n) { return "Deleted " + std::to_string(n); }
static const char *const FILES_DONE_2 = "from the stick";

}  // namespace srow
