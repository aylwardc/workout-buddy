
// Pure: no Arduino. update_screen.cpp keeps it in the settings store (one name of its own in each program); the host test
// test_sysscreen.cpp checks it against a stand-in store.
//
// Just before the restart into a freshly written program, the slot it was written to is kept ("ota_1"). At the next
// start the program looks: when it runs from that very slot, it is the new program, and its first screen says "Updated
// to <its version>" once; the note is cleared as soon as that has been shown. When it runs from another slot, the new
// program did not start or went back to the one before it (the bootloader's rollback): nothing is said and the note is
// cleared at once. So a program sent twice says "Updated" each time, and one that went back never claims to be new.
#pragma once
#include <string>

namespace upn {

struct Store {
  virtual ~Store() {}
  virtual std::string get() = 0;          // "" = no note
  virtual void put(const std::string &slot) = 0;
  virtual void clear() = 0;
};

// before the restart: the slot the new program was written to (nothing is kept for an empty name)
inline void arm(Store &s, const std::string &slot) {
  if (!slot.empty()) s.put(slot);
}

// at the start, `running`: the slot this program runs from. True: say "Updated to ..." on the first screen (then call
// shown()). False: nothing to say; a note for another slot is cleared here.
inline bool atStart(Store &s, const std::string &running) {
  std::string k = s.get();
  if (k.empty()) return false;
  if (!running.empty() && k == running) return true;
  s.clear();
  return false;
}

// the "Updated to" screen has been drawn: never again for this update
inline void shown(Store &s) { s.clear(); }

}  // namespace upn
